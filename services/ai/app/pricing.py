"""Model prices, for the cost recorded on every explanation and the per-lecture cap.

PRICES_CHECKED is when these were last looked up. Re-check before the pilot.
- Claude: Anthropic's published first-party rates (claude-api reference table,
  cached 2026-11-03).
- Gemini: Google's pricing page couldn't be reached on 2026-12-13; the figures
  are the standard paid tier as reported by third-party price trackers that
  agreed with each other. Verify at https://ai.google.dev/gemini-api/docs/pricing.

Batch and cache discounts aren't modelled: every call is priced at the
standard rate, so recorded costs are an upper bound.
"""

from decimal import Decimal

PRICES_CHECKED = "2026-12-13"

# USD per 1M tokens: (input, output). Output includes thinking tokens.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-opus-5": (Decimal("5.00"), Decimal("25.00")),  # a refusal fallback for Opus 5.5
    "claude-opus-4-8": (Decimal("5.00"), Decimal("25.00")),
    "claude-sonnet-5": (Decimal("2.00"), Decimal("10.00")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
}

_MILLION = Decimal(1_000_000)


class UnknownModelPrice(KeyError):
    pass


def check_priced(model: str) -> None:
    """Refuses a model we can't cost: the per-lecture cap would be meaningless."""
    if model not in PRICES:
        raise UnknownModelPrice(f"No price for model {model!r}; add it to app/pricing.py")


def priced_model(answered: str) -> str:
    """The model to price a call at. A fallback can answer with a model missing
    from the table: price it at the dearest model listed, so the cap errs high."""
    if answered in PRICES:
        return answered
    return max(PRICES, key=lambda m: PRICES[m][1])


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> Decimal:
    check_priced(model)
    price_in, price_out = PRICES[model]
    return ((tokens_in * price_in + tokens_out * price_out) / _MILLION).quantize(Decimal("0.000001"))
