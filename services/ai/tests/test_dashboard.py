"""The teacher's pilot dashboard and the anonymous CSV export."""

import csv
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.dashboard import _cell
from tests.test_hotspots_api import add_students, headers, mark, seed
from tests.test_pilot import HOTSPOT, add_region, participant

REJECTED = "00000000-0000-4000-8000-0000000000b1"


def add_rejected_and_failed(engine: Engine, teacher_id: str, slide_id: str) -> None:
    """A rejected draft (reason "wrong") and a job that failed before any output."""
    with engine.begin() as conn:

        def run(sql: str, **params: object) -> object:
            result = conn.execute(text(sql), params)
            return result.scalar() if result.returns_rows else None

        run(
            """INSERT INTO "Hotspot" (id, "slideId", x, y, w, h, "markCount", "uniqueStudents",
                 "activeStudents", "gridSize") VALUES (:h, :s, 0.6, 0.6, 0.2, 0.2, 3, 3, 10, 8)""",
            h=REJECTED,
            s=slide_id,
        )
        for key, status in (("rej", "done"), ("fail", "failed")):
            job = run(
                """INSERT INTO "GenerationJob" ("hotspotId", "contextMode", model, "promptVersion",
                     "cacheKey", status)
                   VALUES (:h, 'crop_full', 'm', 'explain_v1', :k, CAST(:st AS "JobStatus")) RETURNING id""",
                h=REJECTED,
                k=key,
                st=status,
            )
            if status == "failed":
                continue
            e = run(
                """INSERT INTO "Explanation" ("hotspotId", "jobId", "contextMode", model, "promptVersion",
                     status, "regionSummary", "likelyConfusion", confidence, text, "rawOutput",
                     "tokensIn", "tokensOut", "costUsd", "latencyMs")
                   VALUES (:h, :j, 'crop_full', 'm', 'explain_v1', 'rejected', 'R', 'C', 'high', 'T', '{}',
                           1, 1, 0.25, 3000)
                   RETURNING id""",
                h=REJECTED,
                j=job,
            )
            run(
                """INSERT INTO "ReviewAction" ("teacherId", "explanationId", action, "rejectReason")
                   VALUES (:t, :e, 'reject', 'wrong')""",
                t=teacher_id,
                e=e,
            )


@pytest.fixture
def lecture(clean_db: Engine) -> tuple[str, str]:
    s = seed(clean_db, code="DSH234")
    # Treatment for HOTSPOT: participants 1 and 2; control: 3 and 5.
    answers = {participant(1): True, participant(2): False, participant(3): False, participant(5): True}
    add_region(clean_db, s.lecture_id, s.slide_ids[0], HOTSPOT, answers)
    add_rejected_and_failed(clean_db, s.teacher_id, s.slide_ids[1])
    return s.teacher_id, s.lecture_id


def test_dashboard(client: TestClient, lecture: tuple[str, str]) -> None:
    teacher_id, lecture_id = lecture
    res = client.get(f"/internal/lectures/{lecture_id}/dashboard", headers=headers(teacher_id))
    assert res.status_code == 200
    d = res.json()
    assert d["holdout"] is True
    g = d["generation"]
    assert (g["done"], g["failed"], g["pending"]) == (2, 1, 0)
    assert g["successRate"] == pytest.approx(2 / 3)
    assert g["latencyMs"]["calls"] == 2 and g["latencyMs"]["p50"] == pytest.approx(1500.5)
    assert (d["review"]["approved"], d["review"]["rejected"], d["review"]["approvalRate"]) == (1, 1, 0.5)
    assert d["rejectionReasons"] == [{"reason": "wrong", "count": 1}]
    [e] = d["explanations"]  # the rejected draft was never shown, so it isn't listed
    assert e["views"] == 4
    assert (e["helpful"]["k"], e["helpful"]["n"]) == (2, 2)  # treatment students voted
    assert (e["stillConfused"]["k"], e["stillConfused"]["n"]) == (2, 4)
    assert d["totals"]["views"] == 4
    p = d["pilot"]
    assert p["students"] == 4 and p["armMismatches"] == 0
    assert p["primary"]["treatment"] == [1, 2] and p["primary"]["control"] == [1, 2]
    assert p["primary"]["diff"] == 0.0 and p["primary"]["resamples"] > 0


def test_dashboard_counts_detected_hotspots(client: TestClient, clean_db: Engine) -> None:
    s = seed(clean_db, code="HSD234")
    students = add_students(clean_db, s.lecture_id, 3)
    mark(clean_db, s.slide_ids[1], students, 0.3, 0.4)  # three students, one spot: one hotspot
    res = client.get(f"/internal/lectures/{s.lecture_id}/dashboard", headers=headers(s.teacher_id))
    assert res.status_code == 200
    h = res.json()["hotspots"]
    assert (h["detected"], h["slides"], h["explained"], h["activeStudents"]) == (1, 1, 0, 3)


def test_dashboard_and_export_check_ownership(
    client: TestClient, lecture: tuple[str, str], clean_db: Engine
) -> None:
    _, lecture_id = lecture
    other = seed(clean_db, email="o@example.com", code="OTH234").teacher_id
    for path in ("dashboard", "export.csv"):
        assert (
            client.get(f"/internal/lectures/{lecture_id}/{path}", headers=headers(other)).status_code == 404
        )


def test_export_is_anonymous(client: TestClient, lecture: tuple[str, str]) -> None:
    teacher_id, lecture_id = lecture
    res = client.get(f"/internal/lectures/{lecture_id}/export.csv", headers=headers(teacher_id))
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert res.headers["cache-control"] == "private, no-store"
    assert "attachment" in res.headers["content-disposition"]
    assert all(participant(n) not in res.text for n in (1, 2, 3, 5))
    rows = list(csv.DictReader(io.StringIO(res.text)))
    assert [r["student"] for r in rows] == ["S001", "S002", "S003", "S004"]
    by_arm = {(r["arm"], r["transfer_correct"]) for r in rows}
    assert by_arm == {("treatment", "1"), ("treatment", "0"), ("control", "0"), ("control", "1")}
    assert {r["transfer_answered"] for r in rows} == {"1"}
    assert {(r["arm"], r["helpful"], r["still_confused"]) for r in rows} == {
        ("treatment", "1", "0"),
        ("control", "", "1"),
    }


@pytest.mark.parametrize(
    ("value", "cell"),
    [
        (None, ""),
        (True, "1"),
        (False, "0"),
        (3, "3"),
        ("=1+1", "'=1+1"),
        ("@x", "'@x"),
        ("-2", "'-2"),
        ("a", "a"),
    ],
)
def test_cells_never_run_as_formulas(value: object, cell: str) -> None:
    assert _cell(value) == cell
