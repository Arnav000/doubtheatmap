import threading

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.prepare import SLIDE_WIDTH, prepare_lecture
from tests.fakes import FakeBlobStore, FakeDownloads
from tests.pdfs import make_pdf
from tests.test_hotspots_api import headers, seed

PDF_URL = "https://blob.test/PRE234.pdf"


def setup(client: TestClient, engine: Engine, pdf: bytes) -> tuple[str, str]:
    s = seed(engine, code="PRE234", slides=0)
    client.app.state.download[PDF_URL] = pdf  # type: ignore[attr-defined]
    return s.teacher_id, s.lecture_id


def slides(engine: Engine, lecture_id: str) -> list[tuple[int, str, str | None]]:
    with engine.connect() as conn:
        return [
            (r[0], r[1], r[2])
            for r in conn.execute(
                text(
                    """SELECT "slideNumber", "imageUrl", text FROM "Slide"
                       WHERE "lectureId" = :l ORDER BY "slideNumber\""""
                ),
                {"l": lecture_id},
            )
        ]


def lecture(engine: Engine, lecture_id: str) -> tuple[int, str]:
    with engine.connect() as conn:
        row = conn.execute(
            text("""SELECT "pageCount", "textStatus"::text FROM "Lecture" WHERE id = :l"""), {"l": lecture_id}
        ).one()
    return row[0], row[1]


def prepare(client: TestClient, teacher: str, lecture_id: str, max_pages: int = 150) -> tuple[int, object]:
    r = client.post(
        f"/internal/lectures/{lecture_id}/prepare", json={"maxPages": max_pages}, headers=headers(teacher)
    )
    return r.status_code, r.json()


def test_prepares_every_slide(client: TestClient, clean_db: Engine) -> None:
    teacher, lecture_id = setup(client, clean_db, make_pdf(["Entropy", "", "Second law"]))

    assert prepare(client, teacher, lecture_id) == (200, {"pageCount": 3})

    rows = slides(clean_db, lecture_id)
    assert [(n, t) for n, _, t in rows] == [(1, "Entropy"), (2, ""), (3, "Second law")]
    assert lecture(clean_db, lecture_id) == (3, "done")
    store: FakeBlobStore = client.app.state.settings.blob  # type: ignore[attr-defined]
    image, content_type = store.files[rows[0][1]]
    assert rows[0][1].endswith(f"slides/{lecture_id}/1.jpg") and content_type == "image/jpeg"
    assert pymupdf.Pixmap(image).width == SLIDE_WIDTH


def test_slides_upload_at_the_same_time_and_keep_their_order(clean_db: Engine) -> None:
    both_uploading = threading.Barrier(2, timeout=10)

    class MeetingStore(FakeBlobStore):
        def put(self, pathname: str, data: bytes, content_type: str) -> str:
            both_uploading.wait()  # raises unless a second upload is running too
            return super().put(pathname, data, content_type)

    s = seed(clean_db, code="PRE234", slides=0)
    downloads = FakeDownloads({PDF_URL: make_pdf(["A", "B", "C", "D"])})

    assert prepare_lecture(clean_db, MeetingStore(), downloads, s.lecture_id, s.teacher_id, 150) == 4
    rows = slides(clean_db, s.lecture_id)
    assert [(n, url.rsplit("/", 1)[1], t) for n, url, t in rows] == [
        (1, "1.jpg", "A"),
        (2, "2.jpg", "B"),
        (3, "3.jpg", "C"),
        (4, "4.jpg", "D"),
    ]


def test_running_it_again_changes_nothing(client: TestClient, clean_db: Engine) -> None:
    teacher, lecture_id = setup(client, clean_db, make_pdf(["A", "B"]))
    prepare(client, teacher, lecture_id)
    first = slides(clean_db, lecture_id)

    assert prepare(client, teacher, lecture_id) == (200, {"pageCount": 2})
    assert slides(clean_db, lecture_id) == first


@pytest.mark.parametrize(
    ("pdf", "max_pages", "reason"),
    [
        (make_pdf(["A", "B", "C"]), 2, "The PDF has more than 2 pages."),
        (b"%PDF-1.7 not really", 150, "We couldn't read this PDF."),
        (b"\x89PNG\r\n\x1a\n" + b"0" * 64, 150, "The file must be a PDF."),
    ],
)
def test_rejects_unusable_files(
    client: TestClient, clean_db: Engine, pdf: bytes, max_pages: int, reason: str
) -> None:
    teacher, lecture_id = setup(client, clean_db, pdf)

    assert prepare(client, teacher, lecture_id, max_pages) == (422, {"detail": reason})
    assert slides(clean_db, lecture_id) == []
    assert lecture(clean_db, lecture_id) == (0, "pending")


def test_another_teachers_lecture_is_not_found(client: TestClient, clean_db: Engine) -> None:
    _, lecture_id = setup(client, clean_db, make_pdf(["A"]))
    other = seed(clean_db, email="other@example.com", code="OTH234", slides=0).teacher_id

    assert prepare(client, other, lecture_id)[0] == 404


def test_a_storage_failure_removes_what_was_uploaded(clean_db: Engine) -> None:
    s = seed(clean_db, code="PRE234", slides=0)
    store = FakeBlobStore(fail_after=1)
    downloads = FakeDownloads({PDF_URL: make_pdf(["A", "B"])})

    with pytest.raises(RuntimeError):
        prepare_lecture(clean_db, store, downloads, s.lecture_id, s.teacher_id, 150)
    assert store.files == {}
    assert slides(clean_db, s.lecture_id) == []
