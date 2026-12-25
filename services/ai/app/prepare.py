"""Slide preparation, during the upload request (D-053).

Next.js has saved the lecture with its PDF's Blob URL and no slides. This
renders every page to a JPEG in Blob, reads each page's text, and writes the
slides, so the lecture is complete when the upload request returns. Running
it again overwrites the same images and rows, so a retry is harmless.
"""

import io
import logging
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf
from PIL import Image
from sqlalchemy import Engine, text

from app.blob import BlobStore
from app.text_extraction import clean

log = logging.getLogger(__name__)

SLIDE_WIDTH = 1600  # pixels; what students see, and what generation crops from
JPEG_QUALITY = 80


class PrepareRejected(Exception):
    """The file can't become a lecture. The message is shown to the teacher."""


class LectureNotFound(Exception):
    pass


@dataclass(frozen=True)
class PreparedPage:
    number: int
    jpeg: bytes
    text: str


def _jpeg(pix: pymupdf.Pixmap) -> bytes:
    """Encoded by Pillow, several times faster than PyMuPDF's own encoder. Full
    colour resolution, as PyMuPDF writes, so coloured text stays sharp."""
    out = io.BytesIO()
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    image.save(out, "JPEG", quality=JPEG_QUALITY, subsampling=0, optimize=True)
    return out.getvalue()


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
                        jpeg=_jpeg(pix),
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
        for page in pages:
            urls.append(store.put(f"slides/{lecture_id}/{page.number}.jpg", page.jpeg, "image/jpeg"))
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
