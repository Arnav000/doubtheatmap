"""Slide preparation, during the upload request (D-053).

Next.js has saved the lecture with its PDF's Blob URL and no slides. This
renders every page to a JPEG in Blob, reads each page's text, and writes the
slides, so the lecture is complete when the upload request returns. Running
it again overwrites the same images and rows, so a retry is harmless.
"""

import logging
from collections.abc import Callable
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass

import pymupdf
from sqlalchemy import Engine, text

from app.blob import BlobStore
from app.text_extraction import clean

log = logging.getLogger(__name__)

SLIDE_WIDTH = 1600  # pixels; what students see, and what generation crops from
JPEG_QUALITY = 80
# Slides sent to Blob at once. A 150-page deck (the largest allowed) is 150
# uploads, well under the store's per-minute limit.
UPLOAD_WORKERS = 8


class PrepareRejected(Exception):
    """The file can't become a lecture. The message is shown to the teacher."""


class LectureNotFound(Exception):
    pass


@dataclass(frozen=True)
class PreparedPage:
    number: int
    jpeg: bytes
    text: str


def read_pdf(pdf: bytes, max_pages: int) -> list[PreparedPage]:
    """Renders and reads every page, or raises PrepareRejected."""
    try:
        doc = pymupdf.open(stream=pdf, filetype="pdf")
    except Exception as e:
        raise PrepareRejected("We couldn't read this PDF.") from e
    with doc:
        if not doc.is_pdf:
            raise PrepareRejected("The file must be a PDF.")
        if doc.page_count < 1:
            raise PrepareRejected("The PDF has no pages.")
        if doc.page_count > max_pages:
            raise PrepareRejected(f"The PDF has more than {max_pages} pages.")
        pages = []
        try:
            for i in range(doc.page_count):
                page = doc[i]
                zoom = SLIDE_WIDTH / page.rect.width
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                pages.append(
                    PreparedPage(
                        number=i + 1,
                        jpeg=bytes(pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY)),
                        text=clean(page.get_text("text")),
                    )
                )
        except Exception as e:
            raise PrepareRejected("We couldn't read this PDF.") from e
        return pages


def _pdf_url(engine: Engine, lecture_id: str, teacher_id: str) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text('SELECT "pdfUrl" FROM "Lecture" WHERE id = :id AND "teacherId" = :t'),
            {"id": lecture_id, "t": teacher_id},
        ).first()
    if row is None:
        raise LectureNotFound
    url: str = row[0]
    return url


SAVE_SLIDE_SQL = text(
    """INSERT INTO "Slide" ("lectureId", "slideNumber", "imageUrl", text)
       VALUES (:lecture_id, :n, :url, :text)
       ON CONFLICT ("lectureId", "slideNumber")
       DO UPDATE SET "imageUrl" = EXCLUDED."imageUrl", text = EXCLUDED.text"""
)


def prepare_lecture(
    engine: Engine,
    store: BlobStore,
    download: Callable[[str], bytes],
    lecture_id: str,
    teacher_id: str,
    max_pages: int,
) -> int:
    """Returns the page count. Raises PrepareRejected for a file that isn't a
    usable PDF, LectureNotFound, or anything else for a transient failure."""
    pages = read_pdf(download(_pdf_url(engine, lecture_id, teacher_id)), max_pages)
    urls: list[str] = []
    try:
        with ThreadPoolExecutor(UPLOAD_WORKERS) as pool:
            puts = [
                # The copied context keeps the request id on the worker threads' log lines.
                pool.submit(
                    copy_context().run,
                    store.put,
                    f"slides/{lecture_id}/{p.number}.jpg",
                    p.jpeg,
                    "image/jpeg",
                )
                for p in pages
            ]
            wait(puts, return_when=FIRST_EXCEPTION)
            pool.shutdown(cancel_futures=True)  # after a failure, start no more
        # Every started upload has ended, so `urls` names each file to remove if one failed.
        urls = [put.result() for put in puts if not put.cancelled() and put.exception() is None]
        for put in puts:
            if not put.cancelled():
                put.result()  # raises the failure
        with engine.begin() as conn:
            conn.execute(
                SAVE_SLIDE_SQL,
                [
                    {"lecture_id": lecture_id, "n": p.number, "url": url, "text": p.text}
                    for p, url in zip(pages, urls, strict=True)
                ],
            )
            conn.execute(
                text(
                    """UPDATE "Lecture" SET "pageCount" = :n, "textStatus" = 'done', "textError" = NULL
                       WHERE id = :id"""
                ),
                {"n": len(pages), "id": lecture_id},
            )
    except Exception:
        log.exception("couldn't save the slides", extra={"lecture_id": lecture_id, "uploaded": len(urls)})
        try:
            store.delete(urls)
        except Exception:
            log.exception("couldn't remove the slide images", extra={"lecture_id": lecture_id})
        raise
    log.info("slides prepared", extra={"lecture_id": lecture_id, "pages": len(pages)})
    return len(pages)
