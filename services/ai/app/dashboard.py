"""The teacher's pilot dashboard and its CSV export, for one lecture.

Read-only. Student rows carry no ids: the export numbers students S001, S002...
afresh each time (D-050). The pilot numbers come from app/pilot.py with the
CLI's seed and resamples, so a one-lecture report shows the same interval.
"""

import csv
import io
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.generation import review_summary
from app.lecture_hotspots import load_hotspots
from app.pilot import analyse, load

# Every query is scoped to one lecture through the explanation's hotspot.
LECTURE_SCOPE = """JOIN "Hotspot" h ON h.id = e."hotspotId"
                   JOIN "Slide" s ON s.id = h."slideId"
                   WHERE s."lectureId" = :id"""

GENERATION_SQL = text(
    """SELECT count(*) FILTER (WHERE j.status = 'done') AS done,
              count(*) FILTER (WHERE j.status = 'failed') AS failed,
              count(*) FILTER (WHERE j.status IN ('queued', 'running')) AS pending
       FROM "GenerationJob" j
       JOIN "Hotspot" h ON h.id = j."hotspotId"
       JOIN "Slide" s ON s.id = h."slideId"
       WHERE s."lectureId" = :id"""
)

# One row per model call that returned (a repair retry is part of its call),
# invalid outputs included: that is the wait a teacher actually had.
LATENCY_SQL = text(
    f"""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY e."latencyMs") AS p50,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY e."latencyMs") AS p95,
               count(*) AS n
        FROM "Explanation" e {LECTURE_SCOPE}"""
)

# The reason for each explanation that is rejected now (its latest rejection).
REJECTIONS_SQL = text(
    f"""SELECT reason, count(*) AS n FROM (
          SELECT DISTINCT ON (e.id) r."rejectReason"::text AS reason
          FROM "Explanation" e
          JOIN "ReviewAction" r ON r."explanationId" = e.id AND r.action = 'reject'
          {LECTURE_SCOPE} AND e.status = 'rejected'
          ORDER BY e.id, r."createdAt" DESC
        ) latest
        GROUP BY reason ORDER BY n DESC, reason"""
)

EXPLANATIONS_SQL = text(
    f"""SELECT e.id, s."slideNumber" AS slide, e.status::text AS status,
          (SELECT count(*) FROM "ExplanationView" v WHERE v."explanationId" = e.id) AS views,
          (SELECT count(*) FROM "HelpfulVote" v WHERE v."explanationId" = e.id) AS votes,
          (SELECT count(*) FROM "HelpfulVote" v WHERE v."explanationId" = e.id AND v.helpful) AS helpful,
          (SELECT count(*) FROM "StillConfused" c WHERE c."explanationId" = e.id) AS confused
        FROM "Explanation" e {LECTURE_SCOPE}
          AND (e.status = 'approved'
               OR EXISTS (SELECT 1 FROM "ExplanationView" v WHERE v."explanationId" = e.id))
        ORDER BY s."slideNumber", e."createdAt", e.id"""
)


# Detected hotspots are counted on the heatmap's default grid.
HOTSPOT_GRID = 12


def _rate(k: int, n: int) -> dict[str, Any]:
    return {"k": k, "n": n, "rate": k / n if n else None}


def dashboard(conn: Connection, lecture_id: str, teacher_id: str, holdout: bool) -> dict[str, Any]:
    params = {"id": lecture_id}
    detected = load_hotspots(conn, lecture_id, teacher_id, HOTSPOT_GRID)
    review = review_summary(conn, lecture_id)
    g = conn.execute(GENERATION_SQL, params).one()._mapping
    finished = g["done"] + g["failed"]
    lat = conn.execute(LATENCY_SQL, params).one()._mapping
    explanations = [
        {
            "id": str(r["id"]),
            "slideNumber": r["slide"],
            "status": r["status"],
            "views": r["views"],
            "helpful": _rate(r["helpful"], r["votes"]),
            "stillConfused": _rate(r["confused"], r["views"]),
        }
        for r in (row._mapping for row in conn.execute(EXPLANATIONS_SQL, params))
    ]
    views = sum(e["views"] for e in explanations)
    pilot = None
    if holdout:
        result = analyse(load(conn, [lecture_id]), lectures=[lecture_id])
        pilot = {
            k: result[k] for k in ("students", "primary", "secondary_ai_quiz", "still_confused", "attrition")
        }
        pilot["armMismatches"] = len(result["arm_mismatches"])
        pilot["openArmViews"] = result["open_arm_views"]
    return {
        "holdout": holdout,
        "hotspots": {
            "detected": sum(len(hs) for hs in detected.by_slide.values()),
            "slides": sum(1 for hs in detected.by_slide.values() if hs),
            "explained": review["hotspots"],
            "grid": HOTSPOT_GRID,
            "activeStudents": detected.active_students,
        },
        "generation": {
            "done": g["done"],
            "failed": g["failed"],
            "pending": g["pending"],
            "successRate": g["done"] / finished if finished else None,
            "latencyMs": {
                "p50": float(lat["p50"]) if lat["p50"] is not None else None,
                "p95": float(lat["p95"]) if lat["p95"] is not None else None,
                "calls": lat["n"],
            },
        },
        "review": review,
        "rejectionReasons": [{"reason": r[0], "count": r[1]} for r in conn.execute(REJECTIONS_SQL, params)],
        "explanations": explanations,
        "totals": {
            "views": views,
            "helpful": _rate(
                sum(e["helpful"]["k"] for e in explanations), sum(e["helpful"]["n"] for e in explanations)
            ),
            "stillConfused": _rate(sum(e["stillConfused"]["k"] for e in explanations), views),
        },
        "pilot": pilot,
    }


EXPORT_SQL = text(
    f"""SELECT dense_rank() OVER (ORDER BY v."participantId") AS student,
               s."slideNumber" AS slide, e.id AS explanation, v.arm::text AS arm,
               t.correct AS transfer_correct, ai.n AS ai_answered, ai.k AS ai_correct,
               hv.helpful, sc.id IS NOT NULL AS still_confused
        FROM "ExplanationView" v
        JOIN "Explanation" e ON e.id = v."explanationId"
        LEFT JOIN LATERAL (
          SELECT a.correct FROM "QuizAttempt" a JOIN "QuizItem" q ON q.id = a."quizItemId"
          WHERE q."explanationId" = e.id AND q.source = 'teacher_transfer'
            AND a."participantId" = v."participantId"
        ) t ON true
        LEFT JOIN LATERAL (
          SELECT count(*) AS n, count(*) FILTER (WHERE a.correct) AS k
          FROM "QuizAttempt" a JOIN "QuizItem" q ON q.id = a."quizItemId"
          WHERE q."explanationId" = e.id AND q.source = 'ai' AND a."participantId" = v."participantId"
        ) ai ON true
        LEFT JOIN "HelpfulVote" hv ON hv."participantId" = v."participantId" AND hv."explanationId" = e.id
        LEFT JOIN "StillConfused" sc ON sc."participantId" = v."participantId" AND sc."explanationId" = e.id
        {LECTURE_SCOPE}
        ORDER BY student, slide, e.id"""
)

EXPORT_COLUMNS = (
    "student",
    "slide",
    "explanation",
    "arm",
    "transfer_answered",
    "transfer_correct",
    "ai_answered",
    "ai_correct",
    "helpful",
    "still_confused",
)


def _cell(value: object) -> str:
    """CSV cell text. A leading = + - @ would run as a formula in a spreadsheet."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    s = str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def export_csv(conn: Connection, lecture_id: str) -> str:
    """One row per student per explanation opened. No participant ids, names or times."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(EXPORT_COLUMNS)
    for r in conn.execute(EXPORT_SQL, {"id": lecture_id}):
        m = r._mapping
        answered = m["transfer_correct"] is not None
        row = (
            f"S{m['student']:03d}",
            m["slide"],
            m["explanation"],
            m["arm"],
            answered,
            m["transfer_correct"] if answered else None,
            m["ai_answered"],
            m["ai_correct"],
            m["helpful"],
            m["still_confused"],
        )
        writer.writerow([_cell(v) for v in row])
    return out.getvalue()
