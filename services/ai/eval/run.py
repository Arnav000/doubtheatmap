"""Run one condition (context mode x model) over the frozen eval set.

    python -m eval.run --set eval/data/hotspots.jsonl --mode crop_full --provider gemini \\
        --model gemini-3.5-flash-lite [--max-cost 5] [--limit N]

It calls the production model step (`generate_explanation`: same prompt,
validation and one repair). Claude's refusal fallbacks are off, so every answer
comes from the model named. Results are appended to
eval/results/run_<set>_<mode>_<model>.jsonl as each item finishes; running the
same command again resumes, skipping finished items.

These calls cost money. The command prints an estimate and stops before
--max-cost is reached.
"""

import time
from collections.abc import Callable
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

from app.bundle import CONTEXT_MODES, build_bundle
from app.generation import generate_explanation
from app.pricing import cost_usd
from app.prompts import DEFAULT_PROMPT_VERSION, GENERATION_PARAMS, PROMPTS_DIR, load_prompt
from app.providers import Provider, ProviderError, make_provider
from eval.common import (
    RESULTS_DIR,
    EvalSet,
    ResultLog,
    cli,
    file_safe,
    git_info,
    load_set,
    now_iso,
    sha256_file,
)

# Rough per-item token use for the up-front estimate (two images, a short
# prompt, a JSON answer with thinking). The real cost is recorded per item.
EST_TOKENS_IN, EST_TOKENS_OUT = 3000, 2500
RETRIES = 4


def run_file(eval_set: EvalSet, mode: str, model: str, out_dir: Path) -> Path:
    return out_dir / f"run_{eval_set.sha256[:8]}_{mode}_{file_safe(model)}.jsonl"


def call_with_retries[T](call: Callable[[], T], sleep: Callable[[float], None]) -> T:
    """Retries rate limits and server errors that weren't billed."""
    for attempt in range(RETRIES):
        try:
            return call()
        except ProviderError as e:
            if not e.retryable or attempt == RETRIES - 1:
                raise
            sleep(5 * 2**attempt)
    raise AssertionError("unreachable")


def run(
    eval_set: EvalSet,
    mode: str,
    provider: Provider,
    out_dir: Path = RESULTS_DIR,
    max_cost: Decimal = Decimal("5"),
    limit: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> Path:
    version = DEFAULT_PROMPT_VERSION
    header: dict[str, Any] = {
        "kind": "run",
        "set_file": eval_set.path.name,
        "set_sha256": eval_set.sha256,
        "mode": mode,
        "provider": provider.name,
        "model": provider.model,
        "prompt_version": version,
        "prompt_sha256": sha256_file(PROMPTS_DIR / f"{version}.md"),
        "params": GENERATION_PARAMS[version],
        "fallbacks": False,
        "started_at": now_iso(),
    } | git_info()
    path = run_file(eval_set, mode, provider.model, out_dir)
    results = ResultLog(path, header, ("set_sha256", "mode", "model", "prompt_version", "prompt_sha256"))

    done = {r["key"] for r in results.records}
    todo = [i for i in eval_set.items if i.key not in done][:limit]
    spent = sum((Decimal(r["cost_usd"]) for r in results.records), Decimal(0))
    estimate = cost_usd(provider.model, EST_TOKENS_IN, EST_TOKENS_OUT) * len(todo)
    log(f"{len(done)} done, {len(todo)} to run. Rough cost ${estimate:.2f}.")
    log(f"Spent so far ${spent:.4f}; cap ${max_cost}.")

    prompt = load_prompt(version)
    unfinished = 0
    for item in todo:
        if spent >= max_cost:
            log(f"Stopped: spent ${spent:.4f}, cap ${max_cost}. Raise --max-cost and run again to resume.")
            break
        bundle = build_bundle(prompt, mode, eval_set.image(item), item.bbox, item.slide)
        try:
            outcome = call_with_retries(
                partial(generate_explanation, provider, bundle, version, provider.model), sleep
            )
        except ProviderError as e:  # nothing billed: left for the next run
            unfinished += 1
            log(f"  {item.key}: not run ({e})")
            continue
        spent += outcome.usage.cost
        results.append(
            {
                "key": item.key,
                "status": "ok" if outcome.parsed else "failed",
                "parsed": outcome.parsed.model_dump() if outcome.parsed else None,
                "raw": outcome.raw,
                "error": outcome.error,
                "answered_model": outcome.usage.model,
                "tokens_in": outcome.usage.tokens_in,
                "tokens_out": outcome.usage.tokens_out,
                "latency_ms": outcome.usage.latency_ms,
                "cost_usd": str(outcome.usage.cost),
            }
        )
    log(f"Wrote {path} ({len(results.records)}/{len(eval_set.items)} items, ${spent:.4f}).")
    if unfinished:
        log(f"{unfinished} items weren't run (API errors). Run the same command again to retry them.")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = cli(__doc__)
    parser.add_argument("--set", type=Path, required=True, dest="set_path")
    parser.add_argument("--mode", required=True, choices=CONTEXT_MODES)
    parser.add_argument("--provider", required=True, choices=("claude", "gemini"))
    parser.add_argument("--model", required=True, help="exact, pinned model id")
    parser.add_argument("--max-cost", type=Decimal, default=Decimal("5"), help="USD for this run (default 5)")
    parser.add_argument("--limit", type=int, help="run at most N items (for a first look)")
    parser.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)
    cost_usd(args.model, 0, 0)  # refuses a model without a price before anything runs
    provider = make_provider(args.provider, args.model, fallbacks=False)
    run(load_set(args.set_path), args.mode, provider, args.out_dir, args.max_cost, args.limit)


if __name__ == "__main__":
    main()
