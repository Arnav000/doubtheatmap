"""Phase 6 pilot analysis: did seeing the explanation help students answer the
teacher's transfer question? Read-only over one or more holdout lectures.

    python -m eval.pilot --lectures <uuid> [<uuid> ...] [--resamples 10000] [--seed 0]

Design (docs/pilot_protocol.md, D-044 to D-048):
- Randomisation is within each student, across regions: for each region the
  arm is sha256(f"{participant}:{hotspot}"), last byte even = treatment.
  `arm_for` recomputes it, and every logged arm is cross-checked.
- Primary outcome: transfer-question accuracy, treatment minus control, over
  all answered transfer questions, with a 95% percentile interval from a
  cluster bootstrap that resamples students (each student's answers move
  together, since they are not independent). Several lectures are pooled into
  one estimate: a participant belongs to one lecture, so students stay the
  clusters.
- Secondary: the same difference for the AI's two questions; descriptive
  rates (Wilson intervals) for "helpful" (treatment only: control never saw
  an explanation) and "still confused" per arm; open and answer counts per
  arm as an attrition check; a per-region breakdown.
- Explanations a teacher withdrew (rejected) after students saw them stay in
  the analysis (as randomised) and are flagged.

Writes report.md and report.json under eval/results/pilot_<lecture>[_<lecture>...]/.
"""

import hashlib
import json
import os
import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db import make_engine
from app.models import Arm
from eval.common import RESULTS_DIR, cli, now_iso
from eval.stats import wilson

ARMS = (Arm.treatment, Arm.control)
Kind = Literal["transfer", "ai"]


def arm_for(participant_id: str, hotspot_id: str) -> Arm:
    """Same rule as apps/web/lib/pilot.ts (the test vectors are pinned in both)."""
    digest = hashlib.sha256(f"{participant_id.lower()}:{hotspot_id.lower()}".encode()).digest()
    return Arm.treatment if digest[-1] % 2 == 0 else Arm.control


@dataclass(frozen=True)
class View:
    participant: str
    explanation: str
    hotspot: str
    arm: Arm


@dataclass(frozen=True)
class Attempt:
    participant: str
    explanation: str
    hotspot: str
    kind: Kind
    arm: Arm
    correct: bool


@dataclass
class PilotData:
    views: list[View]
    attempts: list[Attempt]
    # (participant, explanation) -> helpful
    votes: dict[tuple[str, str], bool] = field(default_factory=dict)
    # (participant, explanation) pairs that said "still confused"
    confused: set[tuple[str, str]] = field(default_factory=set)
    # explanation id -> status now ("approved", or "rejected" when withdrawn)
    status: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Difference:
    treatment: tuple[int, int]  # (correct, answered)
    control: tuple[int, int]
    diff: float | None
    ci: tuple[float, float] | None
    resamples: int
    # Resamples dropped because they drew no student with an answer in one arm.
    skipped: int


def rate(k: int, n: int) -> float | None:
    return k / n if n else None


def difference(attempts: Sequence[Attempt], resamples: int = 10_000, seed: int = 0) -> Difference:
    """Accuracy, treatment minus control, with a cluster (by student) bootstrap percentile interval."""
    per: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])  # t_correct, t_n, c_correct, c_n
    for a in attempts:
        cell = per[a.participant]
        offset = 0 if a.arm == Arm.treatment else 2
        cell[offset] += a.correct
        cell[offset + 1] += 1
    totals = [sum(c[i] for c in per.values()) for i in range(4)]
    t, c = (totals[0], totals[1]), (totals[2], totals[3])
    if not t[1] or not c[1]:
        return Difference(t, c, None, None, 0, 0)
    point = t[0] / t[1] - c[0] / c[1]

    students = list(per.values())
    rng = random.Random(seed)
    diffs: list[float] = []
    skipped = 0
    for _ in range(resamples):
        sample = rng.choices(students, k=len(students))
        tk = sum(s[0] for s in sample)
        tn = sum(s[1] for s in sample)
        ck = sum(s[2] for s in sample)
        cn = sum(s[3] for s in sample)
        if not tn or not cn:
            skipped += 1
            continue
        diffs.append(tk / tn - ck / cn)
    ci = None
    if diffs:
        diffs.sort()
        ci = (diffs[int(0.025 * (len(diffs) - 1))], diffs[int(0.975 * (len(diffs) - 1))])
    return Difference(t, c, point, ci, len(diffs), skipped)


def arm_mismatches(data: PilotData) -> list[dict[str, str]]:
    """Logged arms that don't match the hash: should always be empty."""
    rows: Iterable[View | Attempt] = [*data.views, *data.attempts]
    return [
        {
            "participant": r.participant,
            "hotspot": r.hotspot,
            "logged": r.arm,
            "expected": arm_for(r.participant, r.hotspot),
        }
        for r in rows
        if r.arm in ARMS and r.arm != arm_for(r.participant, r.hotspot)
    ]


def _rate_row(k: int, n: int) -> dict[str, Any]:
    return {"k": k, "n": n, "rate": rate(k, n), "ci": wilson(k, n) if n else None}


def analyse(
    data: PilotData, resamples: int = 10_000, seed: int = 0, lectures: Sequence[str] = ()
) -> dict[str, Any]:
    study_views = [v for v in data.views if v.arm in ARMS]
    study_attempts = [a for a in data.attempts if a.arm in ARMS]
    arm_of_view = {(v.participant, v.explanation): v.arm for v in study_views}

    transfer = [a for a in study_attempts if a.kind == "transfer"]
    ai = [a for a in study_attempts if a.kind == "ai"]

    attrition = {
        arm: {
            "opened": sum(v.arm == arm for v in study_views),
            "answered_transfer": sum(a.arm == arm for a in transfer),
            "students": len({v.participant for v in study_views if v.arm == arm}),
        }
        for arm in ARMS
    }

    helpful = [h for (p, e), h in data.votes.items() if arm_of_view.get((p, e)) == Arm.treatment]
    confused = {
        arm: _rate_row(
            sum(arm_of_view.get(pe) == arm for pe in data.confused),
            attrition[arm]["opened"],
        )
        for arm in ARMS
    }

    regions: dict[str, dict[str, Any]] = {}
    for a in transfer:
        r = regions.setdefault(
            a.explanation,
            {
                "hotspot": a.hotspot,
                "status": data.status.get(a.explanation),
                "treatment": [0, 0],
                "control": [0, 0],
            },
        )
        r[a.arm][0] += a.correct
        r[a.arm][1] += 1

    withdrawn = sorted(e for e, s in data.status.items() if s != "approved")
    return {
        "generated": now_iso(),
        "lectures": list(lectures),
        "resamples": resamples,
        "seed": seed,
        "students": len({v.participant for v in study_views}),
        "open_arm_views": sum(v.arm == Arm.open for v in data.views),
        "arm_mismatches": arm_mismatches(data),
        "primary": asdict(difference(transfer, resamples, seed)),
        "secondary_ai_quiz": asdict(difference(ai, resamples, seed)),
        "helpful_treatment": _rate_row(sum(helpful), len(helpful)),
        "still_confused": confused,
        "attrition": attrition,
        "regions": regions,
        "withdrawn": withdrawn,
    }


def load(conn: Connection, lecture_ids: Sequence[str]) -> PilotData:
    """Everything logged in these lectures, `x` being the logged table."""
    scope = """JOIN "Explanation" e ON e.id = x."explanationId"
               JOIN "Hotspot" h ON h.id = e."hotspotId"
               JOIN "Slide" s ON s.id = h."slideId"
               WHERE s."lectureId" = ANY(CAST(:l AS uuid[]))"""

    def rows(select: str) -> list[Any]:
        return list(conn.execute(text(f"{select} {scope}"), {"l": list(lecture_ids)}))

    views = [
        View(str(r[0]), str(r[1]), str(r[2]), Arm(r[3]))
        for r in rows('SELECT x."participantId", e.id, h.id, x.arm::text FROM "ExplanationView" x')
    ]
    attempts = [
        Attempt(
            str(r[0]),
            str(r[1]),
            str(r[2]),
            "transfer" if r[3] == "teacher_transfer" else "ai",
            Arm(r[4]),
            r[5],
        )
        for r in rows(
            """SELECT a."participantId", e.id, h.id, x.source::text, a.arm::text, a.correct
               FROM "QuizAttempt" a JOIN "QuizItem" x ON x.id = a."quizItemId"
            """
        )
    ]
    votes = {
        (str(r[0]), str(r[1])): bool(r[2])
        for r in rows('SELECT x."participantId", e.id, x.helpful FROM "HelpfulVote" x')
    }
    confused = {(str(r[0]), str(r[1])) for r in rows('SELECT x."participantId", e.id FROM "StillConfused" x')}
    status = {str(r[0]): r[1] for r in rows('SELECT DISTINCT e.id, e.status::text FROM "ExplanationView" x')}
    return PilotData(views, attempts, votes, confused, status)


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _ci(ci: Sequence[float] | None) -> str:
    return "n/a" if ci is None else f"[{ci[0] * 100:+.1f}, {ci[1] * 100:+.1f}] pp"


def render_markdown(r: dict[str, Any]) -> str:
    def diff_lines(title: str, d: dict[str, Any]) -> list[str]:
        (tk, tn), (ck, cn) = d["treatment"], d["control"]
        diff = "n/a" if d["diff"] is None else f"{d['diff'] * 100:+.1f} pp"
        return [
            f"### {title}",
            "",
            "| Arm | Correct | Answered | Accuracy |",
            "|---|---|---|---|",
            f"| Treatment (saw the explanation) | {tk} | {tn} | {_pct(rate(tk, tn))} |",
            f"| Control (questions only) | {ck} | {cn} | {_pct(rate(ck, cn))} |",
            "",
            f"Difference: **{diff}**, 95% cluster-bootstrap CI {_ci(d['ci'])} "
            f"({d['resamples']} resamples kept, {d['skipped']} skipped for a missing arm).",
            "",
        ]

    att = r["attrition"]
    h = r["helpful_treatment"]
    lines = [
        "# Pilot report",
        "",
        "Lectures (pooled): " + ", ".join(r["lectures"]) + ".",
        f"Generated {r['generated']}. Students in the study: {r['students']}. Bootstrap seed: {r['seed']}.",
        "Randomisation is within each student, across regions.",
        "Small samples: read the intervals, not the point estimates.",
        "",
    ]
    if r["arm_mismatches"]:
        lines += [
            f"**{len(r['arm_mismatches'])} logged arms don't match the hash. "
            "Investigate before reading on.**",
            "",
        ]
    else:
        lines += ["Every logged arm matches the hash.", ""]
    if r["open_arm_views"]:
        lines += [f"{r['open_arm_views']} views were outside the study (arm 'open') and are excluded.", ""]
    lines += ["## Primary outcome: transfer question", ""]
    lines += diff_lines("Transfer-question accuracy", r["primary"])
    lines += ["## Secondary outcomes", ""]
    lines += diff_lines("AI quiz accuracy", r["secondary_ai_quiz"])
    lines += [
        "### Descriptive rates",
        "",
        f"- Helpful (treatment only): {h['k']} of {h['n']} ({_pct(h['rate'])}).",
    ]
    for arm in ARMS:
        c = r["still_confused"][arm]
        lines.append(f"- Still confused, {arm}: {c['k']} of {c['n']} opened ({_pct(c['rate'])}).")
    lines += [
        "",
        "### Attrition check",
        "",
        "| Arm | Students | Opened | Answered transfer |",
        "|---|---|---|---|",
        *(
            f"| {arm} | {att[arm]['students']} | {att[arm]['opened']} | {att[arm]['answered_transfer']} |"
            for arm in ARMS
        ),
        "",
        "## Per region (transfer accuracy)",
        "",
        "| Explanation | Status now | Treatment | Control |",
        "|---|---|---|---|",
    ]
    for eid, reg in sorted(r["regions"].items()):
        t, c = reg["treatment"], reg["control"]
        lines.append(f"| {eid[:8]} | {reg['status']} | {t[0]}/{t[1]} | {c[0]}/{c[1]} |")
    if r["withdrawn"]:
        lines += [
            "",
            "Withdrawn after students saw them (kept, as randomised): "
            + ", ".join(w[:8] for w in r["withdrawn"])
            + ".",
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--lectures", nargs="+", required=True, help="lecture ids, pooled into one estimate")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--resamples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.database_url:
        raise SystemExit("Set DATABASE_URL or pass --database-url.")

    with make_engine(args.database_url).connect() as conn:
        data = load(conn, args.lectures)
    result = analyse(data, args.resamples, args.seed, args.lectures)
    name = args.lectures[0] if len(args.lectures) == 1 else "_".join(x[:8] for x in args.lectures)
    out: Path = args.out or RESULTS_DIR / f"pilot_{name}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(render_markdown(result), encoding="utf-8")
    print(f"Wrote {out / 'report.md'}")


if __name__ == "__main__":
    main()
