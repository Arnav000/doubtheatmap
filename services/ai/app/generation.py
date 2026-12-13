"""The generation pipeline: queue a job per hotspot, run jobs in a worker.

Flow: the teacher asks for an explanation -> `request_explanations` freezes
the hotspot and queues a GenerationJob (or reuses a cached one) -> the worker
claims it, builds the context bundle, calls the model, validates the output
(with one repair attempt) and stores an Explanation draft. Nothing here is
shown to students; teachers approve drafts in Phase 4.
"""

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Connection, Engine, text

from app.bundle import BBox, ImageFetcher, SlideContext, build_bundle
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


def list_explanations(conn: Connection, lecture_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """The lecture's jobs, newest first, each with its hotspot and (when the
    job has run) its explanation and quiz items. Teacher-only data."""
    rows = conn.execute(
        text(
            """SELECT j.id, j.status::text, j.error, j.attempts, j."createdAt", j."contextMode"::text,
                      j.model, j."promptVersion",
                      h.id, s."slideNumber", h.x, h.y, h.w, h.h, h."uniqueStudents", h."activeStudents",
                      h."markCount",
                      e.id, e.status::text, e."regionSummary", e."likelyConfusion", e.text,
                      e.confidence::text, e."needsTeacherAttention", e.error, e."tokensIn", e."tokensOut",
                      e."costUsd", e."latencyMs", e.model,
                      COALESCE((SELECT json_agg(json_build_object(
                                  'position', q.position, 'question', q.question, 'options', q.options,
                                  'answerIndex', q."answerIndex", 'rationale', q.rationale)
                                ORDER BY q.position)
                                FROM "QuizItem" q WHERE q."explanationId" = e.id), '[]'::json)
               FROM "GenerationJob" j
               JOIN "Hotspot" h ON h.id = j."hotspotId"
               JOIN "Slide" s ON s.id = h."slideId"
               LEFT JOIN "Explanation" e ON e."jobId" = j.id
               WHERE s."lectureId" = :id
               ORDER BY j."createdAt" DESC
               LIMIT :limit"""
        ),
        {"id": lecture_id, "limit": limit},
    ).all()
    items = []
    for r in rows:
        explanation = None
        if r[17] is not None:
            explanation = {
                "id": str(r[17]),
                "status": r[18],
                "regionSummary": r[19],
                "likelyConfusion": r[20],
                "text": r[21],
                "confidence": r[22],
                "needsTeacherAttention": r[23],
                "error": r[24],
                "tokensIn": r[25],
                "tokensOut": r[26],
                "costUsd": str(r[27]),
                "latencyMs": r[28],
                "model": r[29],
                "quiz": r[30],
            }
        items.append(
            {
                "job": {
                    "id": str(r[0]),
                    "status": r[1],
                    "error": r[2],
                    "attempts": r[3],
                    "createdAt": r[4].isoformat(),
                    "contextMode": r[5],
                    "model": r[6],
                    "promptVersion": r[7],
                },
                "hotspot": {
                    "id": str(r[8]),
                    "slideNumber": r[9],
                    "bbox": {"x": r[10], "y": r[11], "w": r[12], "h": r[13]},
                    "uniqueStudents": r[14],
                    "activeStudents": r[15],
                    "markCount": r[16],
                },
                "explanation": explanation,
            }
        )
    return items


# --- The worker ---


@dataclass(frozen=True)
class ClaimedJob:
    id: str
    hotspot_id: str
    context_mode: str
    model: str
    prompt_version: str
    attempts: int


# A queued job's "lockedAt" doubles as "not before": a retry after a rate
# limit or outage is requeued with lockedAt in the future (backoff).
# A running job whose lock is stale belonged to a worker that died; it's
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
    WHERE id = (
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


def claim_next(engine: Engine, stale_seconds: int, max_attempts: int) -> ClaimedJob | None:
    params = {"stale_seconds": stale_seconds, "max_attempts": max_attempts}
    with engine.begin() as conn:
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
    with engine.begin() as conn:
        _finish_job(conn, job.id, "failed", message)


RETRY_BASE_SECONDS = 15


def _requeue(engine: Engine, job: ClaimedJob, message: str) -> None:
    """Back in the queue after 15 s, 30 s, 60 s... so a rate limit isn't
    retried straight into the same limit."""
    delay = RETRY_BASE_SECONDS * 2 ** (job.attempts - 1)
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
    log.info("generating", extra={"job_id": job.id, "attempt": job.attempts, "model": job.model})
    try:
        _run(engine, cfg, job)
    except Exception:
        log.exception("generation failed unexpectedly", extra={"job_id": job.id})
        try:
            _fail(engine, job, "Something went wrong while generating this. Ask for it again.")
        except Exception:
            # The database is unreachable. The stale lock expires and the job
            # is retried while it has attempts left (EXPIRE_SQL / CLAIM_SQL).
            log.exception("couldn't mark job failed", extra={"job_id": job.id})
    return True


def _run(engine: Engine, cfg: GenerationConfig, job: ClaimedJob) -> None:
    provider = cfg.provider
    if job.model != provider.model or job.prompt_version not in GENERATION_PARAMS:
        _fail(engine, job, "The AI model changed since this was requested. Ask for it again.")
        return

    with engine.connect() as conn:
        ctx = _load_context(conn, job.hotspot_id)
        # Checked before every call. The worker is one thread, so jobs run one
        # at a time and spend can overshoot the cap by at most one job's calls.
        over_budget = lecture_spend(conn, ctx.lecture_id) >= cfg.cost_cap_usd
    if over_budget:
        _fail(engine, job, budget_message(cfg.cost_cap_usd))
        return

    # Nothing has been spent yet, so failures here can be retried.
    try:
        image = cfg.fetch_image(ctx.image_url)
        bundle = build_bundle(load_prompt(job.prompt_version), job.context_mode, image, ctx.bbox, ctx.slide)
    except Exception as e:
        log.exception("couldn't prepare the slide", extra={"job_id": job.id})
        if job.attempts < cfg.max_attempts:
            _requeue(engine, job, f"Couldn't prepare the slide image ({type(e).__name__}).")
        else:
            _fail(engine, job, "Couldn't prepare the slide image for the model.")
        return

    usage = Usage()
    try:
        first = provider.generate(bundle, job.prompt_version)
    except ProviderError as e:
        if e.usage is not None:  # billed (refusal, cut off at max tokens): record it
            usage.add(e.usage, job.model)
            _save_explanation(engine, job, usage, e.usage.text, None, str(e))
        elif e.retryable and job.attempts < cfg.max_attempts:
            _requeue(engine, job, str(e))
        else:
            _fail(engine, job, str(e))
        return

    # Tokens are spent from here on: every path below records them.
    usage.add(first, job.model)
    try:
        parsed = parse_output(first.text)
        _save_explanation(engine, job, usage, first.text, parsed, None)
        return
    except OutputInvalid as problem:
        first_problem = str(problem)

    # One repair attempt, showing the model its output and what was wrong.
    try:
        second = provider.generate(bundle, job.prompt_version, Repair(first.text, first_problem))
    except ProviderError as e:
        if e.usage is not None:
            usage.add(e.usage, job.model)
        _save_explanation(engine, job, usage, first.text, None, f"{first_problem} Repair attempt failed: {e}")
        return
    usage.add(second, job.model)
    raw = f"{first.text}\n\n--- repair attempt ---\n\n{second.text}"
    try:
        parsed = parse_output(second.text)
        _save_explanation(engine, job, usage, raw, parsed, None)
    except OutputInvalid as problem:
        _save_explanation(engine, job, usage, raw, None, f"{first_problem} After repair: {problem}")


def run_forever(engine: Engine, cfg: GenerationConfig, stop: threading.Event, poll_seconds: float) -> None:
    while not stop.is_set():
        try:
            worked = process_one(engine, cfg)
        except Exception:
            log.exception("generation worker iteration failed")
            worked = False
        if not worked:
            stop.wait(poll_seconds)
