"""The pilot analysis: the arm hash (pinned against the web app), the cluster
bootstrap, the analysis rules and loading from the database."""

import json
import random
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from app.models import Arm
from app.pilot import Attempt, Kind, PilotData, View, analyse, arm_for, difference, load
from eval import pilot
from tests.test_hotspots_api import seed

HOTSPOT = "00000000-0000-4000-8000-0000000000a1"
HOTSPOT2 = "00000000-0000-4000-8000-0000000000a2"


def participant(n: int) -> str:
    return f"00000000-0000-4000-8000-00000000000{n}"


# The same vectors as apps/web/tests/pilot.test.ts.
@pytest.mark.parametrize(
    ("n", "arm"),
    [(1, Arm.treatment), (2, Arm.treatment), (3, Arm.control), (4, Arm.treatment), (5, Arm.control)],
)
def test_arm_matches_the_web_app(n: int, arm: str) -> None:
    assert arm_for(participant(n), HOTSPOT) == arm
    assert arm_for(participant(n).upper(), HOTSPOT.upper()) == arm


def attempts(spec: list[tuple[str, Arm, list[bool]]], kind: Kind = "transfer") -> list[Attempt]:
    """(participant, arm, answers) rows -> attempts, one region per answer."""
    return [
        Attempt(p, f"e{i}", f"h{i}", kind, arm, ok)
        for p, arm, answers in spec
        for i, ok in enumerate(answers)
    ]


def test_difference_point_estimate_and_interval() -> None:
    data = attempts(
        [(f"s{i}", Arm.treatment, [True, True, i % 2 == 0]) for i in range(20)]
        + [(f"s{i}", Arm.control, [True, False, False]) for i in range(20)]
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
    one_heavy = attempts([("heavy", Arm.treatment, [True] * 30)]) + attempts(
        [(f"c{i}", Arm.control, [False]) for i in range(3)]
        + [(f"t{i}", Arm.treatment, [False]) for i in range(3)]
    )
    d = difference(one_heavy, resamples=2000, seed=0)
    assert d.ci is not None and d.ci[0] <= 0.0
    assert d.skipped > 0  # some resamples draw no control student


def test_difference_is_unchanged_for_uneven_students() -> None:
    # Published intervals must not move: values recorded from the original
    # implementation, which summed each count separately.
    rng = random.Random(7)
    data = [
        Attempt(f"s{s}", f"e{i}", f"h{i}", "ai", rng.choice([Arm.treatment, Arm.control]), rng.random() < 0.6)
        for s, answers in enumerate([1, 40, 3, 1, 9])
        for i in range(answers)
    ]
    d = difference(data, resamples=2000, seed=0)
    assert (d.treatment, d.control) == ((15, 23), (19, 31))
    assert (d.diff, d.ci) == (0.03927068723702665, (-0.4666666666666667, 0.6))
    assert (d.resamples, d.skipped) == (1989, 11)


def test_difference_needs_both_arms() -> None:
    d = difference(attempts([("a", Arm.treatment, [True])]))
    assert (d.diff, d.ci, d.resamples) == (None, None, 0)


def test_analyse_rules() -> None:
    p_t, p_c = participant(1), participant(3)  # treatment and control for HOTSPOT
    views = [
        View(p_t, "e1", HOTSPOT, Arm.treatment),
        View(p_c, "e1", HOTSPOT, Arm.control),
        View("x", "e9", "h9", Arm.open),
    ]
    data = PilotData(
        views=views,
        attempts=[
            Attempt(p_t, "e1", HOTSPOT, "transfer", Arm.treatment, True),
            Attempt(p_c, "e1", HOTSPOT, "transfer", Arm.control, False),
            Attempt(p_c, "e1", HOTSPOT, "ai", Arm.control, True),
            Attempt("x", "e9", "h9", "transfer", Arm.open, True),
        ],
        votes={(p_t, "e1"): True, (p_c, "e1"): False},  # a control vote can't exist; ignored if it did
        confused={(p_c, "e1")},
        status={"e1": "rejected"},
    )
    r = analyse(data, resamples=200)
    assert r["arm_mismatches"] == []
    assert (r["students"], r["open_arm_views"]) == (2, 1)
    assert r["primary"][Arm.treatment] == (1, 1) and r["primary"][Arm.control] == (0, 1)
    assert r["secondary_ai_quiz"]["diff"] is None
    assert (r["helpful_treatment"]["k"], r["helpful_treatment"]["n"]) == (1, 1)
    assert r["still_confused"][Arm.control]["k"] == 1 and r["still_confused"][Arm.treatment]["k"] == 0
    assert r["attrition"][Arm.control] == {"opened": 1, "answered_transfer": 1, "students": 1}
    assert r["regions"]["e1"]["status"] == "rejected"
    assert r["withdrawn"] == ["e1"]
    md = pilot.render_markdown(r)
    assert "Every logged arm matches the hash." in md and "Withdrawn after students saw them" in md


def test_analyse_flags_wrong_arms() -> None:
    wrong = View(participant(1), "e1", HOTSPOT, Arm.control)  # the hash says treatment
    r = analyse(PilotData(views=[wrong], attempts=[]), resamples=10)
    assert r["arm_mismatches"] == [
        {"participant": participant(1), "hotspot": HOTSPOT, "logged": Arm.control, "expected": Arm.treatment}
    ]
    assert "don't match the hash" in pilot.render_markdown(r)


def add_region(engine: Engine, lecture_id: str, slide_id: str, hotspot: str, answers: dict[str, bool]) -> str:
    """One holdout region: a published explanation, and each student's view and
    transfer answer, logged under the arm the hash gives."""
    with engine.begin() as conn:

        def run(sql: str, **params: object) -> object:
            result = conn.execute(text(sql), params)
            return result.scalar() if result.returns_rows else None

        run('UPDATE "Lecture" SET holdout = true WHERE id = :l', l=lecture_id)
        run(
            """INSERT INTO "Hotspot" (id, "slideId", x, y, w, h, "markCount", "uniqueStudents",
                 "activeStudents", "gridSize") VALUES (:h, :s, 0.1, 0.1, 0.2, 0.2, 3, 3, 10, 8)""",
            h=hotspot,
            s=slide_id,
        )
        job = run(
            """INSERT INTO "GenerationJob" ("hotspotId", "contextMode", model, "promptVersion",
                 "cacheKey", status)
               VALUES (:h, 'crop_full', 'm', 'explain_v1', :k, 'done') RETURNING id""",
            k=f"key-{hotspot}",
            h=hotspot,
        )
        e = str(
            run(
                """INSERT INTO "Explanation" ("hotspotId", "jobId", "contextMode", model, "promptVersion",
                     status, "regionSummary", "likelyConfusion", confidence, text, "rawOutput",
                     "tokensIn", "tokensOut", "costUsd", "latencyMs")
                   VALUES (:h, :j, 'crop_full', 'm', 'explain_v1', 'approved', 'R', 'C', 'high', 'T', '{}',
                           1, 1, 0, 1)
                   RETURNING id""",
                h=hotspot,
                j=job,
            )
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
        for p, ok in answers.items():
            arm = arm_for(p, hotspot)
            run('INSERT INTO "Participant" (id, "lectureId") VALUES (:p, :l)', p=p, l=lecture_id)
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
            if arm == Arm.treatment:
                run(
                    """INSERT INTO "HelpfulVote" ("participantId", "explanationId", helpful)
                       VALUES (:p, :e, true)""",
                    p=p,
                    e=e,
                )
            else:
                run(
                    """INSERT INTO "StillConfused" ("participantId", "explanationId", arm)
                       VALUES (:p, :e, 'control')""",
                    p=p,
                    e=e,
                )
    return e


def test_load_pools_lectures_and_main(
    clean_db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = seed(clean_db, code="PIL234")
    second = seed(clean_db, email="t2@example.com", code="PIL567")
    # A participant belongs to one lecture: treatment for HOTSPOT, control for HOTSPOT2.
    p_t, p_c = participant(1), participant(4)
    e1 = add_region(clean_db, first.lecture_id, first.slide_ids[0], HOTSPOT, {p_t: True})
    e2 = add_region(clean_db, second.lecture_id, second.slide_ids[0], HOTSPOT2, {p_c: False})

    with clean_db.connect() as conn:
        only_first = load(conn, [first.lecture_id])
        data = load(conn, [first.lecture_id, second.lecture_id])
    assert {v.participant for v in only_first.views} == {p_t}
    assert {(v.participant, v.arm) for v in data.views} == {(p_t, Arm.treatment), (p_c, Arm.control)}
    assert {(a.kind, a.correct) for a in data.attempts} == {("transfer", True), ("transfer", False)}
    assert data.votes == {(p_t, e1): True} and data.confused == {(p_c, e2)}
    r = analyse(data, resamples=100)
    assert r["arm_mismatches"] == [] and r["primary"]["diff"] == 1.0 and r["students"] == 2

    monkeypatch.setattr(pilot, "make_engine", lambda url: clean_db)
    out = tmp_path / "report"
    pilot.main(
        ["--lectures", first.lecture_id, second.lecture_id]
        + ["--database-url", "unused", "--resamples", "50", "--out", str(out)]
    )
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["primary"][Arm.treatment] == [1, 1] and report["primary"][Arm.control] == [0, 1]
    assert report["lectures"] == [first.lecture_id, second.lecture_id]
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "Primary outcome" in md and second.lecture_id in md
