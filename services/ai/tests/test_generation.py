"""The generation queue and worker, end to end against the database, with a fake model."""

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import generation
from app.api import router
from app.generation import (
    BudgetReached,
    GenerationConfig,
    claimable,
    drain,
    process_one,
    request_explanations,
)
from app.providers import ProviderError, RawResult
from tests.conftest import SECRET
from tests.fakes import MODEL, FakeProvider, config, good_output
from tests.test_hotspots_api import add_students, headers, mark, seed
from tests.test_providers import gemini_that_times_out_on_repair


def hot_lecture(engine: Engine, code: str = "GEN234", email: str = "t@example.com") -> tuple[str, str]:
    """A lecture whose slide 1 has one hotspot in 8×8 cell (7, 7). Returns (teacher, lecture)."""
    s = seed(engine, email=email, code=code, slides=3)
    with engine.begin() as conn:
        for n, body in ((1, "Before"), (2, "P(A|B) = P(A and B) / P(B)"), (3, "After")):
            conn.execute(
                text('UPDATE "Slide" SET text = :t WHERE "lectureId" = :l AND "slideNumber" = :n'),
                {"t": body, "l": s.lecture_id, "n": n},
            )
    students = add_students(engine, s.lecture_id, 10)
    mark(engine, s.slide_ids[1], students[:4], 0.9, 0.9)
    return s.teacher_id, s.lecture_id


def request(engine: Engine, cfg: GenerationConfig, teacher: str, lecture: str, **kw: Any) -> list[Any]:
    return request_explanations(engine, cfg, lecture, teacher, 2, 8, kw.pop("key", "7.7.1.1"), **kw)


def job_row(engine: Engine, job_id: str) -> dict[str, Any]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """SELECT status::text, attempts, error, "lockedAt" > now() AS backed_off
                   FROM "GenerationJob" WHERE id = :id"""
            ),
            {"id": job_id},
        ).one()
    return dict(row._mapping)


def explanation(engine: Engine, job_id: str) -> dict[str, Any]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """SELECT status::text, text, confidence::text, "rawOutput", error,
                          "tokensIn", "tokensOut", "costUsd", model,
                          (SELECT count(*) FROM "QuizItem" q WHERE q."explanationId" = e.id) AS quiz
                   FROM "Explanation" e WHERE "jobId" = :id"""
            ),
            {"id": job_id},
        ).one()
    return dict(row._mapping)


def test_end_to_end_draft(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    provider = FakeProvider()
    cfg = config(provider)
    [req] = request(clean_db, cfg, teacher, lecture)

    assert process_one(clean_db, cfg) is True
    assert process_one(clean_db, cfg) is False  # queue empty

    assert job_row(clean_db, req.job_id)["status"] == "done"
    e = explanation(clean_db, req.job_id)
    assert (e["status"], e["confidence"], e["quiz"], e["error"]) == ("draft", "high", 2, None)
    assert (e["tokensIn"], e["tokensOut"], e["model"]) == (1000, 200, MODEL)
    # 1000 × $0.30/M + 200 × $2.50/M
    assert e["costUsd"] == Decimal("0.000800")

    # The model saw the region, the whole slide, and the slide texts as data.
    [(bundle, version, repair)] = provider.calls
    assert (version, repair) == ("explain_v1", None)
    assert [label for label, _ in bundle.images] == ["marked region", "whole slide"]
    assert "<slide_text>\nP(A|B) = P(A and B) / P(B)\n</slide_text>" in bundle.user_text
    assert "<previous_slide_text>\nBefore\n</previous_slide_text>" in bundle.user_text
    assert "4 of 10 students" in bundle.user_text


def test_repair_attempt_fixes_bad_output(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    too_long = json.dumps(good_output(explanation="word " * 121))
    provider = FakeProvider(script=[too_long, json.dumps(good_output())])
    cfg = config(provider)
    [req] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)

    repair = provider.calls[1][2]
    assert repair is not None and "121 words" in repair.problem and repair.previous_output == too_long
    e = explanation(clean_db, req.job_id)
    assert e["status"] == "draft"
    assert (e["tokensIn"], e["tokensOut"]) == (2000, 400)  # both calls counted
    assert "--- repair attempt ---" in e["rawOutput"]


def test_a_timed_out_gemini_repair_still_records_the_first_call(clean_db: Engine) -> None:
    provider = gemini_that_times_out_on_repair()
    teacher, lecture = hot_lecture(clean_db)
    cfg = replace(config(), provider=provider)
    [req] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)

    assert job_row(clean_db, req.job_id)["status"] == "failed"
    e = explanation(clean_db, req.job_id)
    assert "Repair attempt failed" in e["error"]
    assert (e["tokensIn"], e["tokensOut"]) == (300, 100)
    assert e["costUsd"] > 0  # the paid first call counts against the cap


def test_unrepairable_output_fails_and_keeps_raw_output(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    provider = FakeProvider(script=["not json", json.dumps(good_output(quiz=[]))])
    cfg = config(provider)
    [req] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)

    assert job_row(clean_db, req.job_id)["status"] == "failed"
    e = explanation(clean_db, req.job_id)
    assert (e["status"], e["text"], e["quiz"]) == ("failed", None, 0)
    assert "not valid JSON" in e["error"] and "exactly 2 quiz items" in e["error"]
    assert e["rawOutput"].startswith("not json")
    assert e["costUsd"] > 0  # failed calls still count against the cap


def test_refusal_is_final_and_billed(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    billed = RawResult("", 900, 50, 10, MODEL)
    provider = FakeProvider(script=[ProviderError("declined", retryable=False, usage=billed)])
    cfg = config(provider)
    [req] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)

    assert len(provider.calls) == 1  # no repair attempt
    e = explanation(clean_db, req.job_id)
    assert (e["status"], e["error"], e["tokensIn"]) == ("failed", "declined", 900)


def test_retryable_error_requeues_with_backoff_then_gives_up(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    outage = ProviderError("503", retryable=True)
    provider = FakeProvider(script=[outage, outage])
    cfg = config(provider, max_attempts=2)
    [req] = request(clean_db, cfg, teacher, lecture)

    process_one(clean_db, cfg)
    row = job_row(clean_db, req.job_id)
    assert (row["status"], row["attempts"], row["backed_off"]) == ("queued", 1, True)
    assert process_one(clean_db, cfg) is False  # not claimable until the backoff ends

    with clean_db.begin() as conn:
        conn.execute(text('UPDATE "GenerationJob" SET "lockedAt" = now() - interval \'1 second\''))
    process_one(clean_db, cfg)
    row = job_row(clean_db, req.job_id)
    assert (row["status"], row["attempts"], row["error"]) == ("failed", 2, "503")
    assert len(provider.calls) == 2


def test_a_crash_after_a_paid_call_fails_the_job_without_another_call(
    clean_db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    teacher, lecture = hot_lecture(clean_db)
    provider = FakeProvider()
    cfg = config(provider)
    [req] = request(clean_db, cfg, teacher, lecture)

    def broken_save(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(generation, "_save_explanation", broken_save)
    process_one(clean_db, cfg)
    assert process_one(clean_db, cfg) is False

    assert len(provider.calls) == 1
    assert job_row(clean_db, req.job_id)["status"] == "failed"


def test_stale_running_job_is_reclaimed_only_while_attempts_remain(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config(max_attempts=2)
    [req] = request(clean_db, cfg, teacher, lecture)
    stale = """UPDATE "GenerationJob" SET status = 'running', attempts = :a,
               "lockedAt" = now() - interval '1 hour'"""

    with clean_db.begin() as conn:  # a worker died mid-call with an attempt left
        conn.execute(text(stale), {"a": 1})
    process_one(clean_db, cfg)
    assert job_row(clean_db, req.job_id)["status"] == "done"

    [req2] = request(clean_db, cfg, teacher, lecture, key="7.7.1.1", mode="crop_only")
    with clean_db.begin() as conn:  # ...and with none left
        conn.execute(text(stale + " WHERE id = :id"), {"a": 2, "id": req2.job_id})
    assert process_one(clean_db, cfg) is False
    row = job_row(clean_db, req2.job_id)
    assert row["status"] == "failed" and "interrupted" in row["error"]


def test_cache_reuses_live_jobs_but_not_failed_ones_or_other_lectures(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    provider = FakeProvider(script=[ProviderError("no", retryable=False)])
    cfg = config(provider)
    [first] = request(clean_db, cfg, teacher, lecture)
    [again] = request(clean_db, cfg, teacher, lecture)
    assert (again.job_id, again.cached) == (first.job_id, True)

    # Another context mode is a different question.
    [other_mode] = request(clean_db, cfg, teacher, lecture, mode="crop_only")
    assert other_mode.cached is False

    # A failed job doesn't block asking again.
    process_one(clean_db, cfg)
    assert job_row(clean_db, first.job_id)["status"] == "failed"
    [retry] = request(clean_db, cfg, teacher, lecture)
    assert retry.cached is False and retry.job_id != first.job_id

    # The same deck taught in another lecture never shares a draft.
    teacher2, lecture2 = hot_lecture(clean_db, code="SEC234", email="s@example.com")
    [theirs] = request(clean_db, cfg, teacher2, lecture2)
    assert theirs.cached is False

    # Slide text arriving later changes what the text modes send.
    with clean_db.begin() as conn:
        conn.execute(text('UPDATE "Slide" SET text = \'edited\' WHERE "lectureId" = :l'), {"l": lecture})
    [after_text] = request(clean_db, cfg, teacher, lecture)
    assert after_text.cached is False


def test_cost_cap_blocks_new_requests_and_queued_jobs(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config(cap="0.0010")  # room for one call at $0.0008
    [a] = request(clean_db, cfg, teacher, lecture)
    [b] = request(clean_db, cfg, teacher, lecture, mode="crop_only")
    process_one(clean_db, cfg)
    # Under the cap when b was claimed, so it runs: spend can overshoot by
    # at most the job in flight (documented in docs/decisions.md).
    process_one(clean_db, cfg)
    assert explanation(clean_db, b.job_id)["status"] == "draft"

    [c] = request(clean_db, config(cap="0.0020"), teacher, lecture, mode="crop_full")
    with pytest.raises(BudgetReached):
        request(clean_db, cfg, teacher, lecture, mode="crop_full")

    process_one(clean_db, config(cap="0.0016"))  # spend $0.0016: at the cap when claimed
    row = job_row(clean_db, c.job_id)
    assert row["status"] == "failed" and "budget" in row["error"]
    assert a.job_id != b.job_id


def test_an_unpriced_fallback_model_is_priced_high(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    answered_by = RawResult(json.dumps(good_output()), 1000, 200, 10, "claude-unlisted-fallback")
    cfg = config(FakeProvider(script=[lambda: answered_by]))
    [req] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)
    e = explanation(clean_db, req.job_id)
    assert e["model"] == "claude-unlisted-fallback"
    assert e["costUsd"] > Decimal("0.000800")  # more than the requested model's price


def test_model_change_fails_old_jobs(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    [req] = request(clean_db, config(), teacher, lecture)
    other = config(FakeProvider(model="claude-haiku-5-5"))
    process_one(clean_db, other)
    assert "model changed" in job_row(clean_db, req.job_id)["error"]
    assert other.provider.calls == []  # type: ignore[attr-defined]


def test_explanations_api(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    app = FastAPI()
    app.include_router(router)
    app.state.engine = clean_db
    app.state.settings = type("S", (), {"internal_secret": SECRET})()
    cfg = config()
    app.state.generation = cfg
    client = TestClient(app)
    url = f"/internal/lectures/{lecture}/explanations"

    res = client.post(url, json={"slideNumber": 2, "grid": 8}, headers=headers(teacher))
    assert res.status_code == 201
    assert client.get(url, headers=headers(teacher)).json()["claimable"] is True
    process_one(clean_db, cfg)

    body = client.get(url, headers=headers(teacher)).json()
    assert body["claimable"] is False
    assert (body["model"], body["spentUsd"], body["capUsd"]) == (MODEL, "0.000800", "2.00")
    [item] = body["items"]
    assert item["job"]["status"] == "done"
    assert item["hotspot"]["slideNumber"] == 2
    assert item["explanation"]["status"] == "draft"
    assert [q["position"] for q in item["explanation"]["quiz"]] == [0, 1]
    assert len(item["explanation"]["quiz"][0]["options"]) == 4
    assert (item["explanation"]["transfer"], item["explanation"]["views"]) == (None, 0)

    # Phase 6: the teacher's transfer question is listed apart from the AI's two, with its answer count.
    explanation_id = item["explanation"]["id"]
    with clean_db.begin() as conn:
        conn.execute(
            text(
                """INSERT INTO "QuizItem" ("explanationId", position, question, options, "answerIndex",
                     rationale, source, status)
                   VALUES (:e, 2, 'Transfer?', '["a","b","c","d"]', 1, 'Why.',
                           'teacher_transfer', 'approved')"""
            ),
            {"e": explanation_id},
        )
        participant = conn.execute(
            text('INSERT INTO "Participant" ("lectureId") VALUES (:l) RETURNING id'), {"l": lecture}
        ).scalar_one()
        conn.execute(
            text(
                """INSERT INTO "ExplanationView" ("participantId", "explanationId", arm)
                   VALUES (:p, :e, 'treatment')"""
            ),
            {"p": participant, "e": explanation_id},
        )
        conn.execute(
            text(
                """INSERT INTO "QuizAttempt" ("participantId", "quizItemId", "chosenIndex", correct, arm)
                   SELECT :p, id, 1, true, 'treatment' FROM "QuizItem" WHERE source = 'teacher_transfer'"""
            ),
            {"p": participant},
        )
    explanation = client.get(url, headers=headers(teacher)).json()["items"][0]["explanation"]
    assert [q["position"] for q in explanation["quiz"]] == [0, 1]
    assert explanation["transfer"]["question"] == "Transfer?"
    assert (explanation["transfer"]["answers"], explanation["views"]) == (1, 1)

    other_teacher, _ = hot_lecture(clean_db, code="OTH234", email="o@example.com")
    assert client.get(url, headers=headers(other_teacher)).status_code == 404
    bad_mode = {"slideNumber": 2, "grid": 8, "contextMode": "everything"}
    assert client.post(url, json=bad_mode, headers=headers(teacher)).status_code == 422

    app.state.generation = None
    assert client.get(url, headers=headers(teacher)).status_code == 503


def review_rows(engine: Engine) -> list[tuple[str, str | None]]:
    with engine.connect() as conn:
        return [
            (r[0], str(r[1]) if r[1] else None)
            for r in conn.execute(text('SELECT action::text, "explanationId" FROM "ReviewAction"'))
        ]


def test_regenerate_reuses_the_frozen_hotspot_and_logs_once(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [first] = request(clean_db, cfg, teacher, lecture)

    with pytest.raises(generation.JobBusy):  # still queued
        generation.regenerate(clean_db, cfg, teacher, first.job_id)
    process_one(clean_db, cfg)

    again = generation.regenerate(clean_db, cfg, teacher, first.job_id)
    assert (again.cached, again.hotspot_id) == (False, first.hotspot_id)
    double_click = generation.regenerate(clean_db, cfg, teacher, first.job_id)
    assert (double_click.job_id, double_click.cached) == (again.job_id, True)

    with clean_db.connect() as conn:
        snapshots = conn.execute(text('SELECT count(*) FROM "Hotspot"')).scalar_one()
        explanation_id = conn.execute(
            text('SELECT id FROM "Explanation" WHERE "jobId" = :j'), {"j": first.job_id}
        ).scalar_one()
    assert snapshots == 1
    assert review_rows(clean_db) == [("regenerate", str(explanation_id))]

    # Regenerating the regenerated draft gets a key of its own.
    process_one(clean_db, cfg)
    third = generation.regenerate(clean_db, cfg, teacher, again.job_id)
    assert third.cached is False and third.job_id not in (first.job_id, again.job_id)

    other_teacher, _ = hot_lecture(clean_db, code="OTH234", email="o@example.com")
    with pytest.raises(LookupError):
        generation.regenerate(clean_db, cfg, other_teacher, first.job_id)


def test_regenerate_retries_a_job_that_failed_before_the_model(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config(FakeProvider(script=[ProviderError("down", retryable=False)]))
    [first] = request(clean_db, cfg, teacher, lecture)
    process_one(clean_db, cfg)  # failed, no Explanation row

    retry = generation.regenerate(clean_db, cfg, teacher, first.job_id)
    assert retry.cached is False
    process_one(clean_db, cfg)
    assert explanation(clean_db, retry.job_id)["status"] == "draft"
    assert review_rows(clean_db) == []  # a retry, not a review


def test_regenerate_respects_the_cost_cap(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    [first] = request(clean_db, config(), teacher, lecture)
    process_one(clean_db, config())
    with pytest.raises(BudgetReached):
        generation.regenerate(clean_db, config(cap="0.0008"), teacher, first.job_id)


def test_review_summary(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [a] = request(clean_db, cfg, teacher, lecture)
    [b] = request(clean_db, cfg, teacher, lecture, mode="crop_only")
    process_one(clean_db, cfg)
    process_one(clean_db, cfg)
    with clean_db.connect() as conn:
        empty = generation.review_summary(conn, lecture)
    assert (empty["generated"], empty["approvalRate"], empty["meanEditDistance"]) == (2, None, None)

    with clean_db.begin() as conn:
        ea = conn.execute(
            text('SELECT id FROM "Explanation" WHERE "jobId" = :j'), {"j": a.job_id}
        ).scalar_one()
        eb = conn.execute(
            text('SELECT id FROM "Explanation" WHERE "jobId" = :j'), {"j": b.job_id}
        ).scalar_one()
        conn.execute(text("""UPDATE "Explanation" SET status = 'approved' WHERE id = :e"""), {"e": ea})
        conn.execute(text("""UPDATE "Explanation" SET status = 'rejected' WHERE id = :e"""), {"e": eb})
        conn.execute(
            text(
                """INSERT INTO "ReviewAction" ("teacherId", "explanationId", action, "beforeText",
                     "afterText", "editDistance") VALUES (:t, :e, 'edit_approve', 'a', 'b', 0.25)"""
            ),
            {"t": teacher, "e": ea},
        )
        summary = generation.review_summary(conn, lecture)
    assert summary["hotspots"] == 1
    assert (summary["approved"], summary["rejected"], summary["approvalRate"]) == (1, 1, 0.5)
    assert (summary["meanEditDistance"], summary["edited"]) == (0.25, 1)
    assert summary["costUsd"] == "0.001600"


def test_drain_runs_every_queued_job(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [a] = request(clean_db, cfg, teacher, lecture)
    [b] = request(clean_db, cfg, teacher, lecture, key="7.7.1.1", mode="crop_only")

    assert drain(clean_db, cfg) == 2
    assert {job_row(clean_db, j)["status"] for j in (a.job_id, b.job_id)} == {"done"}


def test_drain_stops_claiming_when_its_window_closes(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [a] = request(clean_db, cfg, teacher, lecture)
    [b] = request(clean_db, cfg, teacher, lecture, key="7.7.1.1", mode="crop_only")
    ticks = iter([0.0, 0.0, 11.0])

    assert drain(clean_db, cfg, claim_seconds=10, clock=lambda: next(ticks)) == 1
    assert sorted(job_row(clean_db, j)["status"] for j in (a.job_id, b.job_id)) == ["done", "queued"]


def test_jobs_run_one_at_a_time_across_drains(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [a] = request(clean_db, cfg, teacher, lecture)
    [b] = request(clean_db, cfg, teacher, lecture, key="7.7.1.1", mode="crop_only")
    with clean_db.begin() as conn:  # another drain is running job a right now
        conn.execute(
            text(
                """UPDATE "GenerationJob" SET status = 'running', attempts = 1, "lockedAt" = now()
                   WHERE id = :id"""
            ),
            {"id": a.job_id},
        )

    assert drain(clean_db, cfg) == 0
    assert job_row(clean_db, b.job_id)["status"] == "queued"


@pytest.mark.parametrize(
    ("status", "attempts", "locked", "expected"),
    [
        ("queued", 0, None, True),
        ("queued", 1, "30 seconds", False),  # backing off after a retryable error
        ("queued", 1, "-1 second", True),
        ("running", 1, "0 seconds", False),  # another drain is on it
        ("running", 1, "-1 hour", True),
        ("running", 3, "-1 hour", True),  # out of attempts: a drain still has to mark it failed
        ("done", 1, None, False),
    ],
)
def test_claimable_says_whether_a_drain_would_find_work(
    clean_db: Engine, status: str, attempts: int, locked: str | None, expected: bool
) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    [req] = request(clean_db, cfg, teacher, lecture)
    with clean_db.begin() as conn:
        conn.execute(
            text(
                """UPDATE "GenerationJob" SET status = CAST(:s AS "JobStatus"), attempts = :a,
                   "lockedAt" = now() + CAST(:l AS interval)"""
            ),
            {"s": status, "a": attempts, "l": locked},
        )
    before = job_row(clean_db, req.job_id)

    with clean_db.connect() as conn:
        assert claimable(conn, cfg.stale_lock_seconds) is expected
    drain(clean_db, cfg)
    assert (job_row(clean_db, req.job_id)["status"] != before["status"]) is expected


def test_nothing_is_claimable_while_any_lectures_job_runs(clean_db: Engine) -> None:
    cfg = config()
    teacher, lecture = hot_lecture(clean_db)
    request(clean_db, cfg, teacher, lecture)
    other_teacher, other_lecture = hot_lecture(clean_db, code="OTH234", email="o@example.com")
    [running] = request(clean_db, cfg, other_teacher, other_lecture)
    with clean_db.begin() as conn:
        conn.execute(
            text("""UPDATE "GenerationJob" SET status = 'running', "lockedAt" = now() WHERE id = :id"""),
            {"id": running.job_id},
        )
    with clean_db.connect() as conn:
        assert claimable(conn, cfg.stale_lock_seconds) is False


def test_drain_endpoint(clean_db: Engine) -> None:
    teacher, lecture = hot_lecture(clean_db)
    cfg = config()
    request(clean_db, cfg, teacher, lecture)
    app = FastAPI()
    app.include_router(router)
    app.state.engine = clean_db
    app.state.settings = type("S", (), {"internal_secret": SECRET})()
    app.state.generation = cfg
    client = TestClient(app)

    assert client.post("/internal/generation/drain", json={}).status_code == 401
    response = client.post("/internal/generation/drain", json={}, headers={"X-Internal-Secret": SECRET})
    assert response.status_code == 200 and response.json() == {"processed": 1}
