"""The generation pipeline: queue a job per hotspot, then drain the queue.

Flow: the teacher asks for an explanation -> `request_explanations` freezes
the hotspot and queues a GenerationJob (or reuses a cached one) -> a drain
request from Next.js claims it, builds the context bundle, calls the model, validates the output
(with one repair attempt) and stores an Explanation draft. Nothing here is
shown to students; teachers approve drafts in Phase 4.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Connection, Engine, text

from app.bundle import BBox, Bundle, ImageFetcher, SlideContext, build_bundle, padded
from app.explain_schema import ExplanationOut, OutputInvalid, parse_output
from app.lecture_hotspots import choose, insert_snapshot, load_hotspots
from app.pricing import cost_usd, priced_model
from app.prompts import GENERATION_PARAMS, load_prompt
from app.providers import Provider, ProviderError, RawResult, Repair

log = logging.getLogger(__name__)

ContextModeName = Literal["crop_only", "crop_full", "crop_full_neighbours"]
DEFAULT_CONTEXT_MODE: ContextModeName = "crop_full_neighbours"


class BudgetReached(Exception):
    pass


@dataclass(frozen=True)
class GenerationConfig:
    provider: Provider
    prompt_version: str
    cost_cap_usd: Decimal
    max_attempts: int
    stale_lock_seconds: int
    fetch_image: ImageFetcher


def cache_key(
    lecture_id: str,
    image: bytes,
    bbox: tuple[float, float, float, float],
    mode: str,
    texts: tuple[str | None, str | None, str | None],
    prompt_version: str,
    model: str,
) -> str:
    """sha256 over the inputs that decide what the model is asked: the lecture,
    the slide image's bytes, the region, the context mode, the slide texts that
    mode sends (previous, this, next), the prompt version (which pins the
    generation settings, see app/prompts.py) and the exact model.

    Scoped to the lecture so two lectures sharing a deck never share drafts.
    The student counts in the prompt are left out on purpose: a hotspot that
    went from 5 to 6 students is the same question, not a new one.
    """
    prev, this, nxt = texts
    sent = {
        "crop_only": [],
        "crop_full": [this],
        "crop_full_neighbours": [prev, this, nxt],
    }[mode]
    payload = json.dumps(
        {
            "lecture": lecture_id,
            "image": hashlib.sha256(image).hexdigest(),
            "bbox": [round(v, 6) for v in bbox],
            "mode": mode,
            "texts": sent,
            "prompt": prompt_version,
            "params": GENERATION_PARAMS[prompt_version],
            "model": model,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def lecture_spend(conn: Connection, lecture_id: str) -> Decimal:
    """Every recorded call for the lecture, failed ones and repair attempts included."""
    value = conn.execute(
        text(
            """SELECT COALESCE(SUM(e."costUsd"), 0) FROM "Explanation" e
               JOIN "Hotspot" h ON h.id = e."hotspotId"
               JOIN "Slide" s ON s.id = h."slideId"
               WHERE s."lectureId" = :id"""
        ),
        {"id": lecture_id},
    ).scalar_one()
    return Decimal(value)


def budget_message(cap: Decimal) -> str:
    return f"This lecture has used its ${cap:.2f} AI budget, so no more explanations can be generated."


# --- Requesting explanations (called from the internal API) ---


@dataclass(frozen=True)
class Requested:
    job_id: str
    hotspot_id: str
    status: str
    cached: bool  # an earlier job with identical inputs was reused


def request_explanations(
    engine: Engine,
    cfg: GenerationConfig,
    lecture_id: str,
    teacher_id: str,
    slide_number: int,
    grid_size: int,
    key: str | None,
    mode: str = DEFAULT_CONTEXT_MODE,
) -> list[Requested]:
    model, version = cfg.provider.model, cfg.prompt_version
    with engine.connect() as conn:
        load_hotspots(conn, lecture_id, teacher_id, grid_size)  # ownership check
        if lecture_spend(conn, lecture_id) >= cfg.cost_cap_usd:
            raise BudgetReached(budget_message(cfg.cost_cap_usd))
        slide = conn.execute(
            text(
                """SELECT s.id, s."imageUrl", prev.text, s.text, nxt.text FROM "Slide" s
                   LEFT JOIN "Slide" prev ON prev."lectureId" = s."lectureId"
                     AND prev."slideNumber" = s."slideNumber" - 1
                   LEFT JOIN "Slide" nxt ON nxt."lectureId" = s."lectureId"
                     AND nxt."slideNumber" = s."slideNumber" + 1
                   WHERE s."lectureId" = :id AND s."slideNumber" = :n"""
            ),
            {"id": lecture_id, "n": slide_number},
        ).first()
    if slide is None:
        raise LookupError("slide not found")
    texts = (slide[2], slide[3], slide[4])
    # Outside the transaction: a network call shouldn't hold database locks.
    image = cfg.fetch_image(slide[1])

    out: list[Requested] = []
    with engine.begin() as conn:
        current = load_hotspots(conn, lecture_id, teacher_id, grid_size)
        for h in choose(current, slide_number, key):
            k = cache_key(lecture_id, image, h.bbox, mode, texts, version, model)
            existing = _live_job(conn, k)
            if existing:
                out.append(Requested(existing[0], existing[1], existing[2], cached=True))
                continue
            hotspot_id = insert_snapshot(conn, str(slide[0]), h, current.active_students)
            job_id = conn.execute(
                text(
                    """INSERT INTO "GenerationJob"
                       ("hotspotId", "contextMode", model, "promptVersion", "cacheKey")
                       VALUES (:h, CAST(:mode AS "ContextMode"), :model, :version, :key)
                       ON CONFLICT ("cacheKey") WHERE "status" <> 'failed' DO NOTHING
                       RETURNING id"""
                ),
                {"h": hotspot_id, "mode": mode, "model": model, "version": version, "key": k},
            ).scalar()
            if job_id is None:  # a concurrent request queued the same inputs first
                conn.execute(text('DELETE FROM "Hotspot" WHERE id = :id'), {"id": hotspot_id})
                raced = _live_job(conn, k)
                assert raced is not None
                out.append(Requested(raced[0], raced[1], raced[2], cached=True))
                continue
            out.append(Requested(str(job_id), hotspot_id, "queued", cached=False))
    return out


def _live_job(conn: Connection, key: str) -> tuple[str, str, str] | None:
    row = conn.execute(
        text(
            """SELECT id, "hotspotId", status::text FROM "GenerationJob"
               WHERE "cacheKey" = :k AND status <> 'failed'"""
        ),
        {"k": key},
    ).first()
    return (str(row[0]), str(row[1]), row[2]) if row else None


def owns_lecture(conn: Connection, lecture_id: str, teacher_id: str) -> bool:
    return (
        conn.execute(
            text('SELECT 1 FROM "Lecture" WHERE id = :id AND "teacherId" = :t'),
            {"id": lecture_id, "t": teacher_id},
        ).first()
        is not None
    )


LIST_SQL = text(
    """SELECT j.id AS job_id, j.status::text AS job_status, j.error AS job_error, j.attempts,
              j."createdAt" AS created_at, j."contextMode"::text AS context_mode, j.model AS job_model,
              j."promptVersion" AS prompt_version,
              h.id AS hotspot_id, s."slideNumber" AS slide_number, s."imageUrl" AS image_url,
              h.x, h.y, h.w, h.h, h."uniqueStudents" AS unique_students,
              h."activeStudents" AS active_students, h."markCount" AS mark_count,
              e.id AS explanation_id, e.status::text AS status, e."regionSummary" AS region_summary,
              e."likelyConfusion" AS likely_confusion, e.text AS body, e.confidence::text AS confidence,
              e."needsTeacherAttention" AS attention, e.error, e."tokensIn" AS tokens_in,
              e."tokensOut" AS tokens_out, e."costUsd" AS cost_usd, e."latencyMs" AS latency_ms,
              e.model,
              (SELECT r."editDistance" FROM "ReviewAction" r
                 WHERE r."explanationId" = e.id AND r.action = 'edit_approve'
                 ORDER BY r."createdAt" DESC LIMIT 1) AS edit_distance,
              COALESCE((SELECT json_agg(json_build_object(
                          'id', q.id, 'position', q.position, 'question', q.question, 'options', q.options,
                          'answerIndex', q."answerIndex", 'rationale', q.rationale)
                        ORDER BY q.position)
                        FROM "QuizItem" q WHERE q."explanationId" = e.id AND q.source = 'ai'),
                       '[]'::json) AS quiz,
              (SELECT json_build_object(
                        'id', q.id, 'question', q.question, 'options', q.options,
                        'answerIndex', q."answerIndex", 'rationale', q.rationale,
                        'answers', (SELECT count(*) FROM "QuizAttempt" a WHERE a."quizItemId" = q.id))
                 FROM "QuizItem" q
                 WHERE q."explanationId" = e.id AND q.source = 'teacher_transfer') AS transfer,
              (SELECT count(*) FROM "ExplanationView" v WHERE v."explanationId" = e.id) AS views
       FROM "GenerationJob" j
       JOIN "Hotspot" h ON h.id = j."hotspotId"
       JOIN "Slide" s ON s.id = h."slideId"
       LEFT JOIN "Explanation" e ON e."jobId" = j.id
       WHERE s."lectureId" = :id
       ORDER BY j."createdAt" DESC
       LIMIT :limit"""
)


def list_explanations(conn: Connection, lecture_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """The lecture's jobs, newest first, each with its hotspot and (when the
    job has run) its explanation and quiz items. Teacher-only data."""
    items = []
    for row in conn.execute(LIST_SQL, {"id": lecture_id, "limit": limit}):
        r = row._mapping
        bbox = BBox(r["x"], r["y"], r["w"], r["h"])
        crop = padded(bbox)
        explanation = None
        if r["explanation_id"] is not None:
            explanation = {
                "id": str(r["explanation_id"]),
                "status": r["status"],
                "regionSummary": r["region_summary"],
                "likelyConfusion": r["likely_confusion"],
                "text": r["body"],
                "confidence": r["confidence"],
                "needsTeacherAttention": r["attention"],
                "error": r["error"],
                "tokensIn": r["tokens_in"],
                "tokensOut": r["tokens_out"],
                "costUsd": str(r["cost_usd"]),
                "latencyMs": r["latency_ms"],
                "model": r["model"],
                # Distance of the current text from the model's, if a teacher edited it.
                "editDistance": r["edit_distance"],
                "quiz": r["quiz"],
                # The teacher's transfer question (Phase 6), kept apart from the AI's two.
                "transfer": r["transfer"],
                # Students who have opened it (Phase 6).
                "views": r["views"],
            }
        items.append(
            {
                "job": {
                    "id": str(r["job_id"]),
                    "status": r["job_status"],
                    "error": r["job_error"],
                    "attempts": r["attempts"],
                    "createdAt": r["created_at"].isoformat(),
                    "contextMode": r["context_mode"],
                    "model": r["job_model"],
                    "promptVersion": r["prompt_version"],
                },
                "hotspot": {
                    "id": str(r["hotspot_id"]),
                    "slideNumber": r["slide_number"],
                    "imageUrl": r["image_url"],
                    "bbox": {"x": bbox.x, "y": bbox.y, "w": bbox.w, "h": bbox.h},
                    # The region the model was shown (bbox + padding), for the review panel.
                    "crop": {"x": crop.x, "y": crop.y, "w": crop.w, "h": crop.h},
                    "uniqueStudents": r["unique_students"],
                    "activeStudents": r["active_students"],
                    "markCount": r["mark_count"],
                },
                "explanation": explanation,
            }
        )
    return items


SUMMARY_SQL = text(
    """SELECT
         -- Distinct regions, not snapshots: asking twice for one spot is one hotspot.
         (SELECT count(DISTINCT (h."slideId", h.x, h.y, h.w, h.h)) FROM "GenerationJob" j
            JOIN "Hotspot" h ON h.id = j."hotspotId" JOIN "Slide" s ON s.id = h."slideId"
            WHERE s."lectureId" = :id) AS hotspots,
         count(*) FILTER (WHERE e.status <> 'failed') AS generated,
         count(*) FILTER (WHERE e.status = 'approved') AS approved,
         count(*) FILTER (WHERE e.status = 'rejected') AS rejected,
         count(*) FILTER (WHERE e.status = 'failed') AS failed,
         avg(COALESCE(last_edit.d, 0)) FILTER (WHERE e.status = 'approved') AS mean_edit_distance,
         count(last_edit.d) FILTER (WHERE e.status = 'approved') AS edited
       FROM "Explanation" e
       JOIN "Hotspot" h ON h.id = e."hotspotId"
       JOIN "Slide" s ON s.id = h."slideId"
       LEFT JOIN LATERAL (
         SELECT r."editDistance" AS d FROM "ReviewAction" r
         WHERE r."explanationId" = e.id AND r.action = 'edit_approve'
         ORDER BY r."createdAt" DESC LIMIT 1
       ) last_edit ON true
       WHERE s."lectureId" = :id"""
)


def review_summary(conn: Connection, lecture_id: str) -> dict[str, Any]:
    """The lecture summary card. Counts are of current statuses, so a draft
    approved and later rejected counts once, as rejected.

    - approvalRate: approved / (approved + rejected), null before any review.
    - meanEditDistance: over approved drafts, the distance of the approved text
      from the model's (0 when approved unedited). Computed in TS at edit time.
    """
    r = conn.execute(SUMMARY_SQL, {"id": lecture_id}).one()._mapping
    reviewed = r["approved"] + r["rejected"]
    mean = r["mean_edit_distance"]
    return {
        "hotspots": r["hotspots"],
        "generated": r["generated"],
        "approved": r["approved"],
        "rejected": r["rejected"],
        "failed": r["failed"],
        "approvalRate": r["approved"] / reviewed if reviewed else None,
        "meanEditDistance": float(mean) if mean is not None else None,
        "edited": r["edited"],
        "costUsd": str(lecture_spend(conn, lecture_id)),
    }


class JobBusy(Exception):
    pass


def regenerate(engine: Engine, cfg: GenerationConfig, teacher_id: str, job_id: str) -> Requested:
    """A new job for the same frozen hotspot as a finished one (done or failed).

    The key is derived from the source job, so a double-click reuses the new
    job, and regenerating that one again gets a key of its own. When the source
    has an explanation, the "regenerate" ReviewAction is written in the same
    transaction as the new job. A job that failed before calling the model has
    no explanation: that's a retry, not a review, and logs nothing.
    """
    model, version = cfg.provider.model, cfg.prompt_version
    with engine.begin() as conn:
        src = conn.execute(
            text(
                """SELECT j.id, j."hotspotId", j."contextMode"::text, j."cacheKey", j.status::text,
                          s."lectureId", e.id
                   FROM "GenerationJob" j
                   JOIN "Hotspot" h ON h.id = j."hotspotId"
                   JOIN "Slide" s ON s.id = h."slideId"
                   JOIN "Lecture" l ON l.id = s."lectureId"
                   LEFT JOIN "Explanation" e ON e."jobId" = j.id
                   WHERE j.id = :id AND l."teacherId" = :t"""
            ),
            {"id": job_id, "t": teacher_id},
        ).first()
        if src is None:
            raise LookupError("job not found")
        _, hotspot_id, mode, source_key, status, lecture_id, explanation_id = src
        if status in ("queued", "running"):
            raise JobBusy("This draft is still being generated.")
        if lecture_spend(conn, str(lecture_id)) >= cfg.cost_cap_usd:
            raise BudgetReached(budget_message(cfg.cost_cap_usd))

        key = hashlib.sha256(f"{source_key}:regenerate:{job_id}:{model}:{version}".encode()).hexdigest()
        new_id = conn.execute(
            text(
                """INSERT INTO "GenerationJob"
                   ("hotspotId", "contextMode", model, "promptVersion", "cacheKey")
                   VALUES (:h, CAST(:mode AS "ContextMode"), :model, :version, :key)
                   ON CONFLICT ("cacheKey") WHERE "status" <> 'failed' DO NOTHING
                   RETURNING id"""
            ),
            {"h": hotspot_id, "mode": mode, "model": model, "version": version, "key": key},
        ).scalar()
        if new_id is None:  # asked already (double-click): reuse, log nothing new
            existing = _live_job(conn, key)
            assert existing is not None
            return Requested(existing[0], existing[1], existing[2], cached=True)
        if explanation_id is not None:
            conn.execute(
                text(
                    """INSERT INTO "ReviewAction" ("teacherId", "explanationId", action)
                       VALUES (:t, :e, 'regenerate')"""
                ),
                {"t": teacher_id, "e": explanation_id},
            )
        return Requested(str(new_id), str(hotspot_id), "queued", cached=False)


# --- Running jobs ---


@dataclass(frozen=True)
class ClaimedJob:
    id: str
    hotspot_id: str
    context_mode: str
    model: str
    prompt_version: str
    attempts: int


# Jobs run one at a time across the whole service, as they did with one worker
# thread: the per-lecture cost cap is checked before each call, so it can be
# overshot by at most one job. Every drain takes this transaction lock before
# claiming, and claims nothing while another job is running (D-053).
CLAIM_LOCK_SQL = text("SELECT pg_advisory_xact_lock(4206110)")

# A queued job's "lockedAt" doubles as "not before": a retry after a rate
# limit or outage is requeued with lockedAt in the future (backoff).
# A running job whose lock is stale belonged to a drain that was cut off; it's
# claimed again only while it has attempts left, so a crash can't re-bill forever.
EXPIRE_SQL = text(
    """
    UPDATE "GenerationJob"
    SET status = 'failed', "lockedAt" = NULL, "finishedAt" = now(),
        error = 'Generation was interrupted too many times. Ask for it again.'
    WHERE status = 'running' AND attempts >= :max_attempts
      AND "lockedAt" < now() - make_interval(secs => :stale_seconds)
    """
)

CLAIM_SQL = text(
    """
    UPDATE "GenerationJob"
    SET status = 'running', "lockedAt" = now(), attempts = attempts + 1,
        "startedAt" = COALESCE("startedAt", now())
    WHERE NOT EXISTS (
        SELECT 1 FROM "GenerationJob"
        WHERE status = 'running' AND "lockedAt" >= now() - make_interval(secs => :stale_seconds)
    )
    AND id = (
        SELECT id FROM "GenerationJob"
        WHERE (status = 'queued' AND ("lockedAt" IS NULL OR "lockedAt" <= now()))
           OR (status = 'running' AND attempts < :max_attempts
               AND "lockedAt" < now() - make_interval(secs => :stale_seconds))
        ORDER BY "createdAt"
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, "hotspotId", "contextMode"::text, model, "promptVersion", attempts
    """
)


# Whether a drain started now would find work: the same rules as EXPIRE_SQL and
# CLAIM_SQL. A stale running job counts whatever its attempts, since only a
# drain marks it failed.
CLAIMABLE_SQL = text(
    """
    SELECT NOT EXISTS (
        SELECT 1 FROM "GenerationJob"
        WHERE status = 'running' AND "lockedAt" >= now() - make_interval(secs => :stale_seconds)
    )
    AND EXISTS (
        SELECT 1 FROM "GenerationJob"
        WHERE (status = 'queued' AND ("lockedAt" IS NULL OR "lockedAt" <= now()))
           OR (status = 'running' AND "lockedAt" < now() - make_interval(secs => :stale_seconds))
    )
    """
)


def claimable(conn: Connection, stale_seconds: int) -> bool:
    return bool(conn.execute(CLAIMABLE_SQL, {"stale_seconds": stale_seconds}).scalar_one())


def claim_next(engine: Engine, stale_seconds: int, max_attempts: int) -> ClaimedJob | None:
    params = {"stale_seconds": stale_seconds, "max_attempts": max_attempts}
    with engine.begin() as conn:
        conn.execute(CLAIM_LOCK_SQL)
        conn.execute(EXPIRE_SQL, params)
        row = conn.execute(CLAIM_SQL, params).first()
    if row is None:
        return None
    return ClaimedJob(str(row[0]), str(row[1]), row[2], row[3], row[4], row[5])


@dataclass(frozen=True)
class JobContext:
    lecture_id: str
    image_url: str
    bbox: BBox
    slide: SlideContext


def _load_context(conn: Connection, hotspot_id: str) -> JobContext:
    row = conn.execute(
        text(
            """SELECT l.id, l.name, l.topic, l."pageCount", s."slideNumber", s."imageUrl", s.text,
                      h.x, h.y, h.w, h.h, h."uniqueStudents", h."activeStudents",
                      prev.text, nxt.text
               FROM "Hotspot" h
               JOIN "Slide" s ON s.id = h."slideId"
               JOIN "Lecture" l ON l.id = s."lectureId"
               LEFT JOIN "Slide" prev ON prev."lectureId" = l.id AND prev."slideNumber" = s."slideNumber" - 1
               LEFT JOIN "Slide" nxt ON nxt."lectureId" = l.id AND nxt."slideNumber" = s."slideNumber" + 1
               WHERE h.id = :id"""
        ),
        {"id": hotspot_id},
    ).one()
    return JobContext(
        lecture_id=str(row[0]),
        image_url=row[5],
        bbox=BBox(row[7], row[8], row[9], row[10]),
        slide=SlideContext(
            lecture_name=row[1],
            lecture_topic=row[2],
            slide_number=row[4],
            slide_count=row[3],
            slide_text=row[6],
            previous_text=row[13],
            next_text=row[14],
            unique_students=row[11],
            active_students=row[12],
        ),
    )


def _finish_job(conn: Connection, job_id: str, status: str, error: str | None) -> None:
    conn.execute(
        text(
            """UPDATE "GenerationJob"
               SET status = CAST(:status AS "JobStatus"), error = :error, "lockedAt" = NULL,
                   "finishedAt" = CASE WHEN :status IN ('done', 'failed') THEN now() END
               WHERE id = :id"""
        ),
        {"id": job_id, "status": status, "error": error},
    )


def _fail(engine: Engine, job: ClaimedJob, message: str) -> None:
    log.warning("generation failed", extra={"job_id": job.id, "hotspot_id": job.hotspot_id, "error": message})
    with engine.begin() as conn:
        _finish_job(conn, job.id, "failed", message)


RETRY_BASE_SECONDS = 15


def _requeue(engine: Engine, job: ClaimedJob, message: str) -> None:
    """Back in the queue after 15 s, 30 s, 60 s... so a rate limit isn't
    retried straight into the same limit."""
    delay = RETRY_BASE_SECONDS * 2 ** (job.attempts - 1)
    log.warning(
        "generation requeued",
        extra={"job_id": job.id, "hotspot_id": job.hotspot_id, "error": message, "delay_s": delay},
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                """UPDATE "GenerationJob"
                   SET status = 'queued', error = :error,
                       "lockedAt" = now() + make_interval(secs => :delay)
                   WHERE id = :id"""
            ),
            {"id": job.id, "error": message, "delay": delay},
        )


@dataclass
class Usage:
    """Running totals over the calls made for one job (first try + repair)."""

    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    cost: Decimal = Decimal(0)
    model: str = ""

    def add(self, r: RawResult, requested_model: str) -> None:
        # Price the call at the model that answered (a fallback can differ).
        priced = priced_model(r.model or requested_model)
        if priced != (r.model or requested_model):
            log.warning("no price for answering model; using the dearest", extra={"model": r.model})
        self.tokens_in += r.tokens_in
        self.tokens_out += r.tokens_out
        self.latency_ms += r.latency_ms
        self.cost += cost_usd(priced, r.tokens_in, r.tokens_out)
        self.model = r.model


@dataclass
class Outcome:
    """A finished attempt at one explanation: something was spent. `parsed` is
    None when the model refused, was cut off, or broke the rules after repair."""

    usage: Usage
    raw: str
    parsed: ExplanationOut | None
    error: str | None


def generate_explanation(provider: Provider, bundle: Bundle, prompt_version: str, model: str) -> Outcome:
    """The model step of the pipeline: one call, validation, one repair attempt.
    Shared by the drain and the offline eval, so the eval measures exactly
    what production does. Raises ProviderError only when nothing was billed."""
    usage = Usage()
    try:
        first = provider.generate(bundle, prompt_version)
    except ProviderError as e:
        if e.usage is None:
            raise
        usage.add(e.usage, model)  # billed (refusal, cut off at max tokens): record it
        return Outcome(usage, e.usage.text, None, str(e))

    # Tokens are spent from here on: every path below records them.
    usage.add(first, model)
    try:
        return Outcome(usage, first.text, parse_output(first.text), None)
    except OutputInvalid as problem:
        first_problem = str(problem)

    # One repair attempt, showing the model its output and what was wrong.
    try:
        second = provider.generate(bundle, prompt_version, Repair(first.text, first_problem))
    except ProviderError as e:
        if e.usage is not None:
            usage.add(e.usage, model)
        return Outcome(usage, first.text, None, f"{first_problem} Repair attempt failed: {e}")
    usage.add(second, model)
    raw = f"{first.text}\n\n--- repair attempt ---\n\n{second.text}"
    try:
        return Outcome(usage, raw, parse_output(second.text), None)
    except OutputInvalid as problem:
        return Outcome(usage, raw, None, f"{first_problem} After repair: {problem}")


def _save_explanation(
    engine: Engine,
    job: ClaimedJob,
    usage: Usage,
    raw: str,
    parsed: ExplanationOut | None,
    error: str | None,
) -> None:
    """One transaction: the Explanation (draft or failed), its quiz items and the job's final state."""
    with engine.begin() as conn:
        values: dict[str, Any] = {
            "hotspot": job.hotspot_id,
            "job": job.id,
            "mode": job.context_mode,
            "model": usage.model or job.model,
            "version": job.prompt_version,
            "status": "draft" if parsed else "failed",
            "summary": parsed.region_summary if parsed else None,
            "confusion": parsed.likely_confusion if parsed else None,
            "text": parsed.explanation if parsed else None,
            "confidence": parsed.confidence if parsed else None,
            "attention": parsed.needs_teacher_attention if parsed else False,
            "raw": raw,
            "error": error,
            "tin": usage.tokens_in,
            "tout": usage.tokens_out,
            "cost": usage.cost,
            "latency": usage.latency_ms,
        }
        explanation_id = conn.execute(
            text(
                """INSERT INTO "Explanation"
                   ("hotspotId", "jobId", "contextMode", model, "promptVersion", status,
                    "regionSummary", "likelyConfusion", text, confidence, "needsTeacherAttention",
                    "rawOutput", error, "tokensIn", "tokensOut", "costUsd", "latencyMs")
                   VALUES (:hotspot, :job, CAST(:mode AS "ContextMode"), :model, :version,
                    CAST(:status AS "ContentStatus"), :summary, :confusion, :text,
                    CAST(:confidence AS "Confidence"), :attention, :raw, :error, :tin, :tout, :cost, :latency)
                   RETURNING id"""
            ),
            values,
        ).scalar_one()
        for position, q in enumerate(parsed.quiz if parsed else []):
            conn.execute(
                text(
                    """INSERT INTO "QuizItem"
                       ("explanationId", position, question, options, "answerIndex", rationale)
                       VALUES (:e, :p, :q, CAST(:o AS jsonb), :a, :r)"""
                ),
                {
                    "e": explanation_id,
                    "p": position,
                    "q": q.question,
                    "o": json.dumps(q.options),
                    "a": q.answer_index,
                    "r": q.rationale,
                },
            )
        _finish_job(conn, job.id, "done" if parsed else "failed", error)
    log.info(
        "generated" if parsed else "generation invalid",
        extra={
            "job_id": job.id,
            "hotspot_id": job.hotspot_id,
            "explanation_id": str(explanation_id),
            "model": values["model"],
            "tokens_in": usage.tokens_in,
            "tokens_out": usage.tokens_out,
            "cost_usd": str(usage.cost),
            "latency_ms": usage.latency_ms,
            "error": error,
        },
    )


def process_one(engine: Engine, cfg: GenerationConfig) -> bool:
    """Claims and runs one job. Returns False when the queue is empty.

    Whatever happens, a claimed job ends done, failed or requeued, never
    left running. Requeueing happens only before any tokens were spent: once
    a model call has returned, every outcome is final and recorded, so a
    retry can't spend money the per-lecture cap never sees.
    """
    job = claim_next(engine, cfg.stale_lock_seconds, cfg.max_attempts)
    if job is None:
        return False
    log.info(
        "generating",
        extra={"job_id": job.id, "hotspot_id": job.hotspot_id, "attempt": job.attempts, "model": job.model},
    )
    try:
        _run(engine, cfg, job)
    except Exception:
        log.exception(
            "generation failed unexpectedly", extra={"job_id": job.id, "hotspot_id": job.hotspot_id}
        )
        try:
            _fail(engine, job, "Something went wrong while generating this. Ask for it again.")
        except Exception:
            # The database is unreachable. The stale lock expires and the job
            # is retried while it has attempts left (EXPIRE_SQL / CLAIM_SQL).
            log.exception("couldn't mark job failed", extra={"job_id": job.id, "hotspot_id": job.hotspot_id})
    return True


def _run(engine: Engine, cfg: GenerationConfig, job: ClaimedJob) -> None:
    provider = cfg.provider
    if job.model != provider.model or job.prompt_version not in GENERATION_PARAMS:
        _fail(engine, job, "The AI model changed since this was requested. Ask for it again.")
        return

    with engine.connect() as conn:
        ctx = _load_context(conn, job.hotspot_id)
        # Checked before every call. Jobs run one at a time (CLAIM_LOCK_SQL),
        # so spend can overshoot the cap by at most one job's calls.
        over_budget = lecture_spend(conn, ctx.lecture_id) >= cfg.cost_cap_usd
    if over_budget:
        _fail(engine, job, budget_message(cfg.cost_cap_usd))
        return

    # Nothing has been spent yet, so failures here can be retried.
    try:
        image = cfg.fetch_image(ctx.image_url)
        bundle = build_bundle(load_prompt(job.prompt_version), job.context_mode, image, ctx.bbox, ctx.slide)
    except Exception as e:
        log.exception("couldn't prepare the slide", extra={"job_id": job.id, "hotspot_id": job.hotspot_id})
        if job.attempts < cfg.max_attempts:
            _requeue(engine, job, f"Couldn't prepare the slide image ({type(e).__name__}).")
        else:
            _fail(engine, job, "Couldn't prepare the slide image for the model.")
        return

    try:
        outcome = generate_explanation(provider, bundle, job.prompt_version, job.model)
    except ProviderError as e:  # nothing was spent, so it can be retried
        if e.retryable and job.attempts < cfg.max_attempts:
            _requeue(engine, job, str(e))
        else:
            _fail(engine, job, str(e))
        return
    _save_explanation(engine, job, outcome.usage, outcome.raw, outcome.parsed, outcome.error)


# A drain claims jobs for this long, then lets its request end. A job claimed
# at the last moment still ends well inside Vercel's 300 s limit: a few seconds
# of cold start, this window, 30 s for the image, then two model calls (one
# repair) of at most 60 s each, with no SDK retries: about 165 s. A job cut off
# after a paid call would be retried by the stale-lock reclaim and paid twice,
# so this margin matters.
DRAIN_CLAIM_SECONDS = 10.0


def drain(
    engine: Engine,
    cfg: GenerationConfig,
    claim_seconds: float = DRAIN_CLAIM_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Runs queued jobs until none is left or the claim window closes.
    Returns how many it ran. Next.js calls this after a teacher queues jobs
    and while their page shows jobs still waiting (D-053)."""
    start = clock()
    ran = 0
    while clock() - start < claim_seconds and process_one(engine, cfg):
        ran += 1
    return ran
