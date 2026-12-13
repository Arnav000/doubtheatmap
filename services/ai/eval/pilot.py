"""Pilot report from the command line: pools the study's lectures into one
estimate and writes report.md and report.json. The analysis itself is in
app/pilot.py, shared with the teacher dashboard.

    python -m eval.pilot --lectures <uuid> [<uuid> ...] [--resamples 10000] [--seed 0]

Writes under eval/results/pilot_<lecture>[_<lecture>...]/.
"""

import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.db import make_engine
from app.pilot import ARMS, RESAMPLES, SEED, analyse, load, rate
from eval.common import RESULTS_DIR, cli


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
    parser.add_argument("--resamples", type=int, default=RESAMPLES)
    parser.add_argument("--seed", type=int, default=SEED)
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
