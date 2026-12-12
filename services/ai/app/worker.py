"""Text-extraction worker.

The `Lecture` row is the job: Next.js inserts it with textStatus='pending',
and this loop claims one at a time with FOR UPDATE SKIP LOCKED, so several
workers never take the same lecture. A worker that dies leaves its lecture
`running`; once the lock is stale another worker claims it again. Every step is
idempotent (it overwrites Slide.text), so a re-run is harmless.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine, text

from app.config import Settings
from app.text_extraction import extract_page_texts

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClaimedLecture:
    id: str
    pdf_public_id: str
    attempts: int


CLAIM_SQL = text(
    """
    UPDATE "Lecture"
    SET "textStatus" = 'running', "textLockedAt" = now(), "textAttempts" = "textAttempts" + 1
    WHERE id = (
        SELECT id FROM "Lecture"
        WHERE "textStatus" = 'pending'
           OR ("textStatus" = 'running' AND "textLockedAt" < now() - make_interval(secs => :stale_seconds))
        ORDER BY "createdAt"
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, "pdfPublicId", "textAttempts"
    """
)


def claim_next(engine: Engine, stale_seconds: int) -> ClaimedLecture | None:
    with engine.begin() as conn:
        row = conn.execute(CLAIM_SQL, {"stale_seconds": stale_seconds}).first()
    if row is None:
        return None
    return ClaimedLecture(id=str(row[0]), pdf_public_id=row[1], attempts=row[2])


def save_texts(engine: Engine, lecture_id: str, texts: list[str]) -> None:
    """Write each page's text to its slide and mark the lecture done, atomically.
    Postgres arrays are 1-indexed like slideNumber; an out-of-range index is
    NULL, so a slide with no matching page (shouldn't happen) gets ''."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """UPDATE "Slide" SET text = COALESCE((CAST(:texts AS text[]))["slideNumber"], '')
                   WHERE "lectureId" = :lecture_id"""
            ),
            {"texts": texts, "lecture_id": lecture_id},
        )
        conn.execute(
            text(
                """UPDATE "Lecture" SET "textStatus" = 'done', "textLockedAt" = NULL, "textError" = NULL
                   WHERE id = :lecture_id"""
            ),
            {"lecture_id": lecture_id},
        )


def record_failure(engine: Engine, job: ClaimedLecture, max_attempts: int, message: str) -> None:
    """Retry later, or give up after `max_attempts` with a message the teacher sees."""
    final = job.attempts >= max_attempts
    with engine.begin() as conn:
        conn.execute(
            text(
                """UPDATE "Lecture"
                   SET "textStatus" = CAST(:status AS "TextStatus"),
                       "textLockedAt" = NULL,
                       "textError" = :error
                   WHERE id = :lecture_id"""
            ),
            {"status": "failed" if final else "pending", "error": message, "lecture_id": job.id},
        )


def process_one(engine: Engine, settings: Settings, download: Callable[[str], bytes]) -> bool:
    """Claims and processes one lecture. Returns False when the queue is empty."""
    job = claim_next(engine, settings.text_stale_lock_seconds)
    if job is None:
        return False
    log.info("extracting text", extra={"lecture_id": job.id, "attempt": job.attempts})
    try:
        texts = extract_page_texts(download(job.pdf_public_id))
    except Exception:
        log.exception("text extraction failed", extra={"lecture_id": job.id})
        record_failure(engine, job, settings.text_max_attempts, "We couldn't read the text in this PDF.")
        return True
    save_texts(engine, job.id, texts)
    return True


def run_forever(
    engine: Engine, settings: Settings, download: Callable[[str], bytes], stop: threading.Event
) -> None:
    while not stop.is_set():
        try:
            worked = process_one(engine, settings, download)
        except Exception:
            # e.g. the database is briefly unreachable; never let the loop die.
            log.exception("worker iteration failed")
            worked = False
        if not worked:
            stop.wait(settings.worker_poll_seconds)
