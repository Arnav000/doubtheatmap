"""The eval report: rates with Wilson intervals, paired McNemar tests, judge agreement.

    python -m eval.report --runs eval/results/run_*.jsonl \\
        [--labels eval/results/labels.csv --key eval/results/labels_key.json] \\
        [--judge eval/results/judge_*.jsonl] [--out eval/results/report]

Outcomes come from the human labels when given (the primary metric), otherwise
from the first judge file (marked as such). A run's failed generations count as
"no" on every outcome. Comparisons follow docs/eval_plan.md: the primary
outcome (correct = yes), exact McNemar on hotspots present in both conditions,
Holm-adjusted within each family (modes for one model, models for one mode).
"""

import csv
import json
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from typing import Any

from app.bundle import CONTEXT_MODES
from eval.common import (
    FAILURE_CATEGORIES,
    LABEL_CORRECT,
    LABEL_YES_NO,
    RESULTS_DIR,
    cli,
    git_info,
    now_iso,
    read_log,
)
from eval.stats import cohen_kappa, holm, mcnemar_exact, percent_agreement, rate, wilson

FIELDS = ("correct", "grounded", "quiz_valid", "failure_category")
FAILED = {"correct": "no", "grounded": "no", "quiz_valid": "no", "failure_category": "generation_failed"}

Outcome = dict[str, str]
ItemRef = tuple[str, str]  # (run file name, item key)


@dataclass
class Run:
    name: str
    header: dict[str, Any]
    records: dict[str, dict[str, Any]]
    outcomes: dict[str, Outcome] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.header['mode']} · {self.header['model']}"


def load_runs(paths: list[Path]) -> list[Run]:
    runs = []
    for path in paths:
        header, records = read_log(path)
        if header.get("kind") != "run":
            raise SystemExit(f"{path} isn't a run file")
        runs.append(Run(path.name, header, {r["key"]: r for r in records}))
    if len({r.header["set_sha256"] for r in runs}) > 1:
        raise SystemExit("These runs were made on different eval sets; they can't be compared.")
    if len({r.name for r in runs}) != len(runs):
        raise SystemExit("The same run is listed twice.")
    order = {m: i for i, m in enumerate(CONTEXT_MODES)}
    return sorted(runs, key=lambda r: (r.header["model"], order.get(r.header["mode"], 99)))


def read_human_labels(labels: Path, key: Path) -> tuple[dict[ItemRef, Outcome], int]:
    """Labels by (run, key), and how many rows are still blank."""
    key_data = json.loads(key.read_text("utf-8"))
    refs = {item_id: (v["run"], v["key"]) for item_id, v in key_data["items"].items()}
    out: dict[ItemRef, Outcome] = {}
    blank = 0
    allowed = {"correct": LABEL_CORRECT, "grounded": LABEL_YES_NO, "quiz_valid": LABEL_YES_NO}
    with labels.open(newline="", encoding="utf-8") as f:
        for line, row in enumerate(csv.DictReader(f), start=2):
            values = {k: (row.get(k) or "").strip().lower() for k in FIELDS}
            if not any(values.values()):
                blank += 1
                continue
            for name, ok in allowed.items():
                if values[name] not in ok:
                    raise SystemExit(f"{labels}:{line}: {name} must be one of {', '.join(ok)}")
            if values["correct"] == "yes":
                values["failure_category"] = "none"
            elif values["failure_category"] not in FAILURE_CATEGORIES:
                raise SystemExit(
                    f"{labels}:{line}: failure_category must be one of {', '.join(FAILURE_CATEGORIES)}"
                )
            if row["item_id"] not in refs:
                raise SystemExit(f"{labels}:{line}: item {row['item_id']} isn't in {key.name}")
            out[refs[row["item_id"]]] = values
    return out, blank


def read_judge(path: Path) -> tuple[dict[str, Any], dict[ItemRef, Outcome]]:
    header, records = read_log(path)
    if header.get("kind") != "judge":
        raise SystemExit(f"{path} isn't a judge file")
    verdicts = {
        (r["run"], r["key"]): {k: r["verdict"][k] for k in FIELDS}
        for r in records
        if r["verdict"] is not None
    }
    return header, verdicts


def attach_outcomes(runs: list[Run], source: dict[ItemRef, Outcome]) -> None:
    for run in runs:
        for key, record in run.records.items():
            if record["status"] != "ok":
                run.outcomes[key] = FAILED
            elif (run.name, key) in source:
                run.outcomes[key] = source[(run.name, key)]


def yes(o: Outcome, name: str = "correct") -> bool:
    return o[name] == "yes"


def condition_row(run: Run, judges: list[tuple[dict[str, Any], dict[ItemRef, Outcome]]]) -> dict[str, Any]:
    outs = list(run.outcomes.values())
    n = len(outs)
    records = list(run.records.values())
    k = {name: sum(yes(o, name) for o in outs) for name in ("correct", "grounded", "quiz_valid")}
    partial = sum(o["correct"] in ("yes", "partial") for o in outs)
    row: dict[str, Any] = {
        "condition": run.label,
        "run": run.name,
        "mode": run.header["mode"],
        "model": run.header["model"],
        "n": n,
        "items_run": len(records),
        "generation_failed": sum(r["status"] != "ok" for r in records),
        "answered_by_other_model": sum(r["answered_model"] != run.header["model"] for r in records),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in records) / len(records)) if records else None,
        "avg_cost_usd": str(sum((Decimal(r["cost_usd"]) for r in records), Decimal(0)) / len(records))
        if records
        else None,
        "correct_or_partial": partial,
        "failure_categories": dict(Counter(o["failure_category"] for o in outs if not yes(o))),
    }
    for name, count in k.items():
        lo, hi = wilson(count, n) if n else (0.0, 1.0)
        row[name] = {"k": count, "n": n, "ci95": [round(lo, 4), round(hi, 4)]}
    row["judge_correct"] = {}
    for header, verdicts in judges:
        mine = [v for (run_name, _), v in verdicts.items() if run_name == run.name]
        failed = row["generation_failed"]
        row["judge_correct"][header["model"]] = {
            "k": sum(yes(v) for v in mine),
            "n": len(mine) + failed,
        }
    return row


def comparisons(runs: list[Run]) -> list[dict[str, Any]]:
    """The pre-registered families: modes for each model, models for each mode."""
    families: list[tuple[str, list[Run]]] = []
    for model in sorted({r.header["model"] for r in runs}):
        group = [r for r in runs if r.header["model"] == model]
        if len(group) > 1:
            families.append((f"context modes ({model})", group))
    for mode in CONTEXT_MODES:
        group = [r for r in runs if r.header["mode"] == mode]
        if len(group) > 1:
            families.append((f"models ({mode})", group))

    out = []
    for family, group in families:
        tests: list[dict[str, Any]] = []
        for a, b in combinations(group, 2):
            keys = sorted(set(a.outcomes) & set(b.outcomes))
            only_a = sum(yes(a.outcomes[k]) and not yes(b.outcomes[k]) for k in keys)
            only_b = sum(yes(b.outcomes[k]) and not yes(a.outcomes[k]) for k in keys)
            tests.append(
                {
                    "family": family,
                    "a": a.label,
                    "b": b.label,
                    "n": len(keys),
                    "a_correct": sum(yes(a.outcomes[k]) for k in keys),
                    "b_correct": sum(yes(b.outcomes[k]) for k in keys),
                    "only_a": only_a,
                    "only_b": only_b,
                    "p": mcnemar_exact(only_a, only_b),
                }
            )
        adjusted_ps = holm([float(t["p"]) for t in tests])
        for test, adjusted in zip(tests, adjusted_ps, strict=True):
            test["p_holm"] = adjusted
            test["claimed"] = adjusted < 0.05
        out += tests
    return out


def agreement(
    human: dict[ItemRef, Outcome], judge_header: dict[str, Any], verdicts: dict[ItemRef, Outcome]
) -> dict[str, Any]:
    both = sorted(set(human) & set(verdicts))
    result: dict[str, Any] = {"judge_model": judge_header["model"], "n": len(both)}
    for name in ("correct", "grounded", "quiz_valid"):
        a = [human[r][name] for r in both]
        b = [verdicts[r][name] for r in both]
        result[name] = {"kappa": cohen_kappa(a, b), "agreement": percent_agreement(a, b)}
    wrong = [r for r in both if not yes(human[r]) and not yes(verdicts[r])]
    a = [human[r]["failure_category"] for r in wrong]
    b = [verdicts[r]["failure_category"] for r in wrong]
    result["failure_category"] = {
        "n": len(wrong),
        "kappa": cohen_kappa(a, b),
        "agreement": percent_agreement(a, b),
    }
    return result


def _num(x: float | None, digits: int = 2) -> str:
    return "–" if x is None else f"{x:.{digits}f}"


def render_markdown(report: dict[str, Any]) -> str:
    rows, tests = report["conditions"], report["comparisons"]
    n = max((r["n"] for r in rows), default=0)
    lines = [
        "# Offline evaluation report",
        "",
        f"Outcomes from **{report['outcome_source']}**. Generated {report['generated_at']} "
        f"at commit `{report['git_sha'][:10]}`{' (uncommitted changes)' if report['git_dirty'] else ''}. "
        f"Eval set `{report['set_sha256'][:8]}`.",
        "",
        f"> n ≈ {n} hotspots per condition, so one item is about {100 / n if n else 0:.1f} points. "
        "Intervals are 95% Wilson; differences inside them are not claimed. A difference is claimed only "
        "when its Holm-adjusted McNemar p < 0.05 (see docs/eval_plan.md).",
        "",
    ]
    if report["unlabelled"]:
        lines += [f"**{report['unlabelled']} items aren't labelled yet**; they're left out below.", ""]
    lines += [
        "| condition | correct | grounded | quiz valid | avg latency | avg cost / item |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        cost = f"${Decimal(r['avg_cost_usd']):.4f}" if r["avg_cost_usd"] else "–"
        latency = f"{r['avg_latency_ms'] / 1000:.1f} s" if r["avg_latency_ms"] is not None else "–"
        lines.append(
            f"| {r['condition']} | {rate(r['correct']['k'], r['n'])} | {rate(r['grounded']['k'], r['n'])} | "
            f"{rate(r['quiz_valid']['k'], r['n'])} | {latency} | {cost} |"
        )
    lines += [
        "",
        "Secondary outcomes:",
        "",
        "| condition | correct or partial | generation failed | judge: correct |",
    ]
    lines.append("|---|---|---|---|")
    for r in rows:
        judged = "; ".join(f"{rate(v['k'], v['n'])} ({m})" for m, v in r["judge_correct"].items()) or "–"
        lines.append(
            f"| {r['condition']} | {rate(r['correct_or_partial'], r['n'])} | "
            f"{r['generation_failed']}/{r['items_run']} | {judged} |"
        )
    mismatched = [r for r in rows if r["answered_by_other_model"]]
    for r in mismatched:
        lines += [
            "",
            f"⚠ {r['answered_by_other_model']} items in {r['condition']} were answered by another model.",
        ]

    lines += ["", "## Comparisons (correct = yes, paired by hotspot)", ""]
    if tests:
        lines += ["| family | A | B | n | A correct | B correct | only A | only B | p | p (Holm) |"]
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for t in tests:
            mark = " **claimed**" if t["claimed"] else ""
            lines.append(
                f"| {t['family']} | {t['a']} | {t['b']} | {t['n']} | {t['a_correct']} | {t['b_correct']} | "
                f"{t['only_a']} | {t['only_b']} | {t['p']:.3f} | {t['p_holm']:.3f}{mark} |"
            )
    else:
        lines.append("No two conditions share a model or a mode, so nothing is compared.")

    lines += ["", "## Error breakdown (items not correct)", ""]
    cats = [*FAILURE_CATEGORIES, "generation_failed"]
    lines += ["| condition | " + " | ".join(cats) + " |", "|---|" + "---|" * len(cats)]
    for r in rows:
        lines.append(
            f"| {r['condition']} | " + " | ".join(str(r["failure_categories"].get(c, 0)) for c in cats) + " |"
        )

    if report["agreement"]:
        lines += ["", "## LLM judge vs human labels", ""]
        lines += ["| judge | field | n | Cohen's κ | agreement |", "|---|---|---|---|---|"]
        for a in report["agreement"]:
            for name in ("correct", "grounded", "quiz_valid", "failure_category"):
                v = a[name]
                count = v.get("n", a["n"])
                pct = "–" if v["agreement"] is None else f"{100 * v['agreement']:.0f}%"
                lines.append(f"| {a['judge_model']} | {name} | {count} | {_num(v['kappa'])} | {pct} |")
        lines += [
            "",
            "failure_category agreement is over items both raters marked not correct. Human labels are "
            "the primary metric; where the judge shares a model family with a compared model, its scores "
            "are secondary.",
        ]
    return "\n".join(lines) + "\n"


def build_report(
    run_paths: list[Path],
    labels: Path | None = None,
    key: Path | None = None,
    judge_paths: list[Path] | None = None,
) -> dict[str, Any]:
    runs = load_runs(run_paths)
    judges = [read_judge(p) for p in judge_paths or []]
    human: dict[ItemRef, Outcome] = {}
    unlabelled = 0
    if labels:
        if not key:
            raise SystemExit("--labels needs --key")
        human, unlabelled = read_human_labels(labels, key)
        attach_outcomes(runs, human)
        source = "human labels (blinded)"
    elif judges:
        attach_outcomes(runs, judges[0][1])
        source = f"the LLM judge {judges[0][0]['model']} (no human labels given)"
    else:
        raise SystemExit("Give human labels (--labels and --key) or a judge file (--judge).")

    return {
        "generated_at": now_iso(),
        **git_info(),
        "set_sha256": runs[0].header["set_sha256"],
        "outcome_source": source,
        "unlabelled": unlabelled,
        "runs": {r.name: r.header for r in runs},
        "conditions": [condition_row(r, judges) for r in runs],
        "comparisons": comparisons(runs),
        "agreement": [agreement(human, h, v) for h, v in judges] if human else [],
    }


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--runs", type=Path, nargs="+", required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--judge", type=Path, nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=RESULTS_DIR / "report", help="path without extension")
    args = parser.parse_args(argv)
    report = build_report(args.runs, args.labels, args.key, args.judge)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    args.out.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(f"Wrote {args.out.with_suffix('.md')} and .json")


if __name__ == "__main__":
    main()
