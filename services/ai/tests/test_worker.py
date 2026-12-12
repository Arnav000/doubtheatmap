import os

import pytest
from sqlalchemy import Engine, text

from app.config import CloudinaryCredentials, Settings
from app.worker import claim_next, process_one
from tests.pdfs import make_pdf

SETTINGS = Settings(
    database_url="unused",
    internal_secret="unused",
    cloudinary=CloudinaryCredentials("c", "k", "s"),
    worker_enabled=False,
    worker_poll_seconds=0,
    text_max_attempts=2,
    text_stale_lock_seconds=600,
)


def add_lecture(engine: Engine, code: str, slides: int) -> str:
    with engine.begin() as conn:
        teacher_id = conn.execute(
            text(
                """INSERT INTO "Teacher" (name, email, "passwordHash")
                   VALUES ('T', :email, 'x')
                   ON CONFLICT (email) DO UPDATE SET name = 'T' RETURNING id"""
            ),
            {"email": "t@example.com"},
        ).scalar_one()
        lecture_id = conn.execute(
            text(
                """INSERT INTO "Lecture" ("teacherId", name, topic, "joinCode", "pdfPublicId", "pageCount")
                   VALUES (:t, 'L', 'Topic', :code, :pid, :n) RETURNING id"""
            ),
            {"t": teacher_id, "code": code, "pid": f"pdf/{code}", "n": slides},
        ).scalar_one()
        for n in range(1, slides + 1):
            conn.execute(
                text("""INSERT INTO "Slide" ("lectureId", "slideNumber", "imageUrl") VALUES (:l, :n, 'u')"""),
                {"l": lecture_id, "n": n},
            )
    return str(lecture_id)


def lecture_state(engine: Engine, lecture_id: str) -> tuple[str, int, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            text("""SELECT "textStatus"::text, "textAttempts", "textError" FROM "Lecture" WHERE id = :id"""),
            {"id": lecture_id},
        ).one()
    return row[0], row[1], row[2]


def slide_texts(engine: Engine, lecture_id: str) -> list[str | None]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("""SELECT text FROM "Slide" WHERE "lectureId" = :id ORDER BY "slideNumber" """),
            {"id": lecture_id},
        ).all()
    return [r[0] for r in rows]


def test_extracts_text_into_slides(clean_db: Engine) -> None:
    lecture_id = add_lecture(clean_db, "AAAAAA", slides=3)
    pdf = make_pdf(["First", "", "Third"])

    assert process_one(clean_db, SETTINGS, lambda _pid: pdf) is True

    assert lecture_state(clean_db, lecture_id) == ("done", 1, None)
    assert slide_texts(clean_db, lecture_id) == ["First", "", "Third"]
    assert process_one(clean_db, SETTINGS, lambda _pid: pdf) is False  # queue now empty


def test_retries_then_gives_up(clean_db: Engine) -> None:
    lecture_id = add_lecture(clean_db, "BBBBBB", slides=1)

    def broken(_pid: str) -> bytes:
        raise RuntimeError("download failed")

    process_one(clean_db, SETTINGS, broken)
    assert lecture_state(clean_db, lecture_id)[:2] == ("pending", 1)

    process_one(clean_db, SETTINGS, broken)
    status, attempts, error = lecture_state(clean_db, lecture_id)
    assert (status, attempts) == ("failed", 2)
    assert error is not None and "couldn't read" in error


# Needs a server that runs connections concurrently. `prisma dev` (PGlite)
# serialises them, so this would hang there; CI sets the flag for real Postgres.
@pytest.mark.skipif(
    os.environ.get("TEST_DB_CONCURRENT") != "1", reason="needs a Postgres that runs connections concurrently"
)
def test_skip_locked_gives_concurrent_workers_different_lectures(clean_db: Engine) -> None:
    first = add_lecture(clean_db, "CCCCCC", slides=1)
    second = add_lecture(clean_db, "DDDDDD", slides=1)

    with clean_db.connect() as other_worker:
        tx = other_worker.begin()
        other_worker.execute(text("""SELECT id FROM "Lecture" WHERE id = :id FOR UPDATE"""), {"id": first})
        claimed = claim_next(clean_db, SETTINGS.text_stale_lock_seconds)
        tx.rollback()

    assert claimed is not None and claimed.id == second


@pytest.mark.parametrize(("stale_seconds", "reclaimed"), [(0, True), (600, False)])
def test_reclaims_only_stale_running_jobs(clean_db: Engine, stale_seconds: int, reclaimed: bool) -> None:
    lecture_id = add_lecture(clean_db, "EEEEEE", slides=1)
    assert claim_next(clean_db, 600) is not None  # now `running`, lock just taken

    again = claim_next(clean_db, stale_seconds)

    assert (again is not None and again.id == lecture_id) is reclaimed
