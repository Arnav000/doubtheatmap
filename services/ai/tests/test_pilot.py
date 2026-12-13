"""The pilot analysis: the arm hash (pinned against the web app), the cluster
bootstrap, the analysis rules and loading from the database."""

import json
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from eval import pilot
from eval.pilot import Attempt, PilotData, View, analyse, arm_for, difference
from tests.test_hotspots_api import seed

HOTSPOT = "00000000-0000-4000-8000-0000000000a1"


def participant(n: int) -> str:
    return f"00000000-0000-4000-8000-00000000000{n}"


# The same vectors as apps/web/tests/pilot.test.ts.
@pytest.mark.parametrize(
    ("n", "arm"), [(1, "treatment"), (2, "treatment"), (3, "control"), (4, "treatment"), (5, "control")]
)
def test_arm_matches_the_web_app(n: int, arm: str) -> None:
    assert arm_for(participant(n), HOTSPOT) == arm
    assert arm_for(participant(n).upper(), HOTSPOT.upper()) == arm


def attempts(spec: list[tuple[str, str, list[bool]]], kind: str = "transfer") -> list[Attempt]:
    """(participant, arm, answers) rows -> attempts, one region per answer."""
    return [
        Attempt(p, f"e{i}", f"h{i}", kind, arm, ok)
        for p, arm, answers in spec
        for i, ok in enumerate(answers)
    ]


def test_difference_point_estimate_and_interval() -> None:
    data = attempts(
        [(f"s{i}", "treatment", [True, True, i % 2 == 0]) for i in range(20)]
        + [(f"s{i}", "control", [True, False, False]) for i in range(20)]
    )
    d = difference(data, resamples=2000, seed=1)
    assert d.treatment == (50, 60) and d.control == (20, 60)
    assert d.diff == pytest.approx(50 / 60 - 20 / 60)
    assert d.ci is not None and d.diff is not None and d.ci[0] < d.diff < d.ci[1]
    assert d.ci[0] > 0  # a clear effect stays clear
    assert (d.resamples, d.skipped) == (2000, 0)
    assert difference(data, resamples=2000, seed=1) == d  # seeded: reproducible


def test_difference_resamples_students_not_answers() -> None:
    # One student answers 30 questions in treatment, all correct; the cluster
    # bootstrap must treat them as one unit, so the interval is wide.
    one_heavy = attempts([("heavy", "treatment", [True] * 30)]) + attempts(
        [(f"c{i}", "control", [False]) for i in range(3)]
        + [(f"t{i}", "treatment", [False]) for i in range(3)]
    )
    d = difference(one_heavy, resamples=2000, seed=0)
    assert d.ci is not None and d.ci[0] <= 0.0
    assert d.skipped > 0  # some resamples draw no control student


def test_difference_needs_both_arms() -> None:
    d = difference(attempts([("a", "treatment", [True])]))
    assert (d.diff, d.ci, d.resamples) == (None, None, 0)


def test_analyse_rules() -> None:
    p_t, p_c = participant(1), participant(3)  # treatment and control for HOTSPOT
    views = [
        View(p_t, "e1", HOTSPOT, "treatment"),
        View(p_c, "e1", HOTSPOT, "control"),
        View("x", "e9", "h9", "open"),
    ]
    data = PilotData(
        views=views,
        attempts=[
            Attempt(p_t, "e1", HOTSPOT, "transfer", "treatment", True),
            Attempt(p_c, "e1", HOTSPOT, "transfer", "control", False),
            Attempt(p_c, "e1", HOTSPOT, "ai", "control", True),
            Attempt("x", "e9", "h9", "transfer", "open", True),
        ],
        votes={(p_t, "e1"): True, (p_c, "e1"): False},  # a control vote can't exist; ignored if it did
        confused={(p_c, "e1")},
        status={"e1": "rejected"},
    )
    r = analyse(data, resamples=200)
    assert r["arm_mismatches"] == []
    assert (r["students"], r["open_arm_views"]) == (2, 1)
    assert r["primary"]["treatment"] == (1, 1) and r["primary"]["control"] == (0, 1)
    assert r["secondary_ai_quiz"]["diff"] is None
    assert (r["helpful_treatment"]["k"], r["helpful_treatment"]["n"]) == (1, 1)
    assert r["still_confused"]["control"]["k"] == 1 and r["still_confused"]["treatment"]["k"] == 0
    assert r["attrition"]["control"] == {"opened": 1, "answered_transfer": 1, "students": 1}
    assert r["regions"]["e1"]["status"] == "rejected"
    assert r["withdrawn"] == ["e1"]
    md = pilot.render_markdown("L", r)
    assert "Every logged arm matches the hash." in md and "Withdrawn after students saw them" in md


def test_analyse_flags_wrong_arms() -> None:
    wrong = View(participant(1), "e1", HOTSPOT, "control")  # the hash says treatment
    r = analyse(PilotData(views=[wrong], attempts=[]), resamples=10)
    assert r["arm_mismatches"] == [
        {"participant": participant(1), "hotspot": HOTSPOT, "logged": "control", "expected": "treatment"}
    ]
    assert "don't match the hash" in pilot.render_markdown("L", r)


def test_load_and_main(clean_db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = seed(clean_db, code="PIL234")
    p_t, p_c = participant(1), participant(3)
    with clean_db.begin() as conn:

        def run(sql: str, **params: object) -> object:
            result = conn.execute(text(sql), params)
            return result.scalar() if result.returns_rows else None

        run('UPDATE "Lecture" SET holdout = true WHERE id = :l', l=s.lecture_id)
        run(
            """INSERT INTO "Hotspot" (id, "slideId", x, y, w, h, "markCount", "uniqueStudents",
                 "activeStudents", "gridSize") VALUES (:h, :s, 0.1, 0.1, 0.2, 0.2, 3, 3, 10, 8)""",
            h=HOTSPOT,
            s=s.slide_ids[0],
        )
        job = run(
            """INSERT INTO "GenerationJob" ("hotspotId", "contextMode", model, "promptVersion",
                 "cacheKey", status)
               VALUES (:h, 'crop_full', 'm', 'explain_v1', 'k', 'done') RETURNING id""",
            h=HOTSPOT,
        )
        e = run(
            """INSERT INTO "Explanation" ("hotspotId", "jobId", "contextMode", model, "promptVersion", status,
                 "regionSummary", "likelyConfusion", confidence, text, "rawOutput",
                 "tokensIn", "tokensOut", "costUsd", "latencyMs")
               VALUES (:h, :j, 'crop_full', 'm', 'explain_v1', 'approved', 'R', 'C', 'high', 'T', '{}',
                       1, 1, 0, 1)
               RETURNING id""",
            h=HOTSPOT,
            j=job,
        )
        items = {}
        for position, source in ((0, "ai"), (2, "teacher_transfer")):
            items[source] = run(
                """INSERT INTO "QuizItem" ("explanationId", position, question, options, "answerIndex",
                     rationale, source, status)
                   VALUES (:e, :p, 'Q', '["a","b","c","d"]', 0, 'R', CAST(:src AS "QuizSource"), 'approved')
                   RETURNING id""",
                e=e,
                p=position,
                src=source,
            )
        for p, arm, ok in ((p_t, "treatment", True), (p_c, "control", False)):
            run('INSERT INTO "Participant" (id, "lectureId") VALUES (:p, :l)', p=p, l=s.lecture_id)
            run(
                """INSERT INTO "ExplanationView" ("participantId", "explanationId", arm)
                   VALUES (:p, :e, CAST(:a AS "Arm"))""",
                p=p,
                e=e,
                a=arm,
            )
            run(
                """INSERT INTO "QuizAttempt" ("participantId", "quizItemId", "chosenIndex", correct, arm)
                   VALUES (:p, :q, 0, :ok, CAST(:a AS "Arm"))""",
                p=p,
                q=items["teacher_transfer"],
                ok=ok,
                a=arm,
            )
        run(
            'INSERT INTO "HelpfulVote" ("participantId", "explanationId", helpful) VALUES (:p, :e, true)',
            p=p_t,
            e=e,
        )
        run(
            """INSERT INTO "StillConfused" ("participantId", "explanationId", arm)
               VALUES (:p, :e, 'control')""",
            p=p_c,
            e=e,
        )

    with clean_db.connect() as conn:
        data = pilot.load(conn, s.lecture_id)
    assert {(v.participant, v.arm) for v in data.views} == {(p_t, "treatment"), (p_c, "control")}
    assert {(a.kind, a.correct) for a in data.attempts} == {("transfer", True), ("transfer", False)}
    assert data.votes == {(p_t, str(e)): True} and data.confused == {(p_c, str(e))}
    r = analyse(data, resamples=100)
    assert r["arm_mismatches"] == [] and r["primary"]["diff"] == 1.0

    monkeypatch.setattr(pilot, "make_engine", lambda url: clean_db)
    out = tmp_path / "report"
    pilot.main(
        ["--lecture", s.lecture_id, "--database-url", "unused", "--resamples", "50", "--out", str(out)]
    )
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["primary"]["treatment"] == [1, 1]
    assert "Primary outcome" in (out / "report.md").read_text(encoding="utf-8")
