"""Grade run outputs with an LLM judge, using the human labeller's rubric.

    python -m eval.judge --set eval/data/hotspots.jsonl --runs eval/results/run_*.jsonl \\
        --provider claude --model claude-opus-5-5 [--max-cost 5]

The judge sees exactly what the human labeller sees (the outlined slide, the
close-up, the slide text and the explanation), never the mode or the model.
Prompt: prompts/judge_v1.md (pinned). Fallbacks are off. Verdicts are appended
to eval/results/judge_<set>_<model>.jsonl and a re-run resumes. Human labels stay
the primary metric; see docs/eval_plan.md.
"""

import json
import time
from collections.abc import Callable
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.bundle import Bundle
from app.generation import Usage
from app.pricing import cost_usd
from app.prompts import JUDGE_PARAMS, PROMPTS_DIR, as_data, load_prompt
from app.providers import Provider, ProviderError, Repair, make_provider
from eval.common import (
    RESULTS_DIR,
    EvalItem,
    EvalSet,
    ResultLog,
    cli,
    file_safe,
    format_output,
    git_info,
    load_set,
    now_iso,
    outlined_slide_jpeg,
    region_jpeg,
    sha256_file,
)
from eval.label import load_runs
from eval.run import EST_TOKENS_IN, EST_TOKENS_OUT, call_with_retries

JUDGE_VERSION = "judge_v1"


class JudgeOut(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    correct: Literal["yes", "partial", "no"]
    grounded: Literal["yes", "no"]
    quiz_valid: Literal["yes", "no"]
    failure_category: Literal["none", "misread_diagram", "off_region", "generic", "wrong_math", "other"]
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def category_matches_correct(self) -> "JudgeOut":
        if (self.correct == "yes") != (self.failure_category == "none"):
            raise ValueError("failure_category must be 'none' exactly when correct is 'yes'")
        return self


JUDGE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "correct": {"type": "string", "enum": ["yes", "partial", "no"]},
        "grounded": {"type": "string", "enum": ["yes", "no"]},
        "quiz_valid": {"type": "string", "enum": ["yes", "no"]},
        "failure_category": {
            "type": "string",
            "enum": ["none", "misread_diagram", "off_region", "generic", "wrong_math", "other"],
        },
        "reason": {"type": "string"},
    },
    "required": ["correct", "grounded", "quiz_valid", "failure_category", "reason"],
    "additionalProperties": False,
}


def judge_bundle(eval_set: EvalSet, item: EvalItem, parsed: dict[str, Any]) -> Bundle:
    prompt = load_prompt(JUDGE_VERSION)
    image = eval_set.image(item)
    s = item.slide
    user = prompt.render_user(
        {
            "lecture_topic": s.lecture_topic,
            "slide_number": str(s.slide_number),
            "slide_count": str(s.slide_count),
            "slide_text_section": as_data("slide_text", s.slide_text or "(no text on this slide)"),
            "explanation_section": as_data("explanation_to_grade", format_output(parsed)),
        }
    )
    return Bundle(
        system=prompt.system,
        images=[
            ("whole slide, region outlined in red", outlined_slide_jpeg(image, item.bbox)),
            ("close-up of the region", region_jpeg(image, item.bbox)),
        ],
        user_text=user,
        schema=JUDGE_JSON_SCHEMA,
    )


def parse_verdict(raw: str) -> JudgeOut:
    try:
        return JudgeOut.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ValueError(f"The output broke the rules: {e}") from None


def grade(provider: Provider, bundle: Bundle) -> tuple[JudgeOut | None, Usage, str | None]:
    """One call and one repair attempt. Raises ProviderError only if nothing was billed."""
    usage = Usage()
    try:
        first = provider.generate(bundle, JUDGE_VERSION)
    except ProviderError as e:
        if e.usage is None:
            raise
        usage.add(e.usage, provider.model)
        return None, usage, str(e)
    usage.add(first, provider.model)
    try:
        return parse_verdict(first.text), usage, None
    except ValueError as problem:
        try:
            second = provider.generate(bundle, JUDGE_VERSION, Repair(first.text, str(problem)))
        except ProviderError as e:
            if e.usage is not None:
                usage.add(e.usage, provider.model)
            return None, usage, f"{problem} Repair failed: {e}"
        usage.add(second, provider.model)
        try:
            return parse_verdict(second.text), usage, None
        except ValueError as again:
            return None, usage, f"{problem} After repair: {again}"


def judge(
    eval_set: EvalSet,
    run_paths: list[Path],
    provider: Provider,
    out_dir: Path = RESULTS_DIR,
    max_cost: Decimal = Decimal("5"),
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> Path:
    header: dict[str, Any] = {
        "kind": "judge",
        "set_sha256": eval_set.sha256,
        "provider": provider.name,
        "model": provider.model,
        "prompt_version": JUDGE_VERSION,
        "prompt_sha256": sha256_file(PROMPTS_DIR / f"{JUDGE_VERSION}.md"),
        "params": JUDGE_PARAMS[JUDGE_VERSION],
        "fallbacks": False,
        "started_at": now_iso(),
    } | git_info()
    path = out_dir / f"judge_{eval_set.sha256[:8]}_{file_safe(provider.model)}.jsonl"
    results = ResultLog(path, header, ("set_sha256", "model", "prompt_version", "prompt_sha256"))
    done = {(r["run"], r["key"]) for r in results.records}
    items = {i.key: i for i in eval_set.items}
    spent = sum((Decimal(r["cost_usd"]) for r in results.records), Decimal(0))

    todo: list[tuple[str, dict[str, Any]]] = []
    for run_name, run_header, records in load_runs(eval_set, run_paths):
        if run_header["model"] == provider.model:
            log(f"Warning: {run_name} was made by the judge's own model ({provider.model}).")
        elif run_header["provider"] == provider.name:
            log(f"Note: {run_name} is from the judge's own model family ({provider.name}).")
        todo += [(run_name, r) for r in records if r["status"] == "ok" and (run_name, r["key"]) not in done]
    estimate = cost_usd(provider.model, EST_TOKENS_IN, EST_TOKENS_OUT) * len(todo)
    log(f"{len(done)} judged, {len(todo)} to judge. Rough cost ${estimate:.2f}.")
    log(f"Spent so far ${spent:.4f}; cap ${max_cost}.")

    for run_name, r in todo:
        if spent >= max_cost:
            log(f"Stopped: spent ${spent:.4f}, cap ${max_cost}. Raise --max-cost to resume.")
            return path
        bundle = judge_bundle(eval_set, items[r["key"]], r["parsed"])
        try:
            verdict, usage, error = call_with_retries(partial(grade, provider, bundle), sleep)
        except ProviderError as e:
            log(f"  {run_name} {r['key']}: not judged ({e})")
            continue
        spent += usage.cost
        results.append(
            {
                "run": run_name,
                "key": r["key"],
                "verdict": verdict.model_dump() if verdict else None,
                "error": error,
                "answered_model": usage.model,
                "tokens_in": usage.tokens_in,
                "tokens_out": usage.tokens_out,
                "latency_ms": usage.latency_ms,
                "cost_usd": str(usage.cost),
            }
        )
    log(f"Wrote {path} ({len(results.records)} verdicts, ${spent:.4f}).")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--set", type=Path, required=True, dest="set_path")
    parser.add_argument("--runs", type=Path, nargs="+", required=True)
    parser.add_argument("--provider", required=True, choices=("claude", "gemini"))
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-cost", type=Decimal, default=Decimal("5"))
    parser.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)
    cost_usd(args.model, 0, 0)  # refuses a model without a price before anything runs
    provider = make_provider(args.provider, args.model, fallbacks=False)
    judge(load_set(args.set_path), args.runs, provider, args.out_dir, args.max_cost)


if __name__ == "__main__":
    main()
