"""Small-sample statistics for the eval report. Standard library only.

- `wilson`: 95% Wilson score interval for a rate (sound at k=0 and k=n,
  unlike the normal approximation).
- `mcnemar_exact`: two-sided exact McNemar test for paired yes/no outcomes.
- `holm`: Holm step-down adjustment within one family of tests.
- `cohen_kappa` / `percent_agreement`: agreement between two raters.
"""

import math
from collections import Counter
from collections.abc import Hashable, Sequence

Z_95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z_95) -> tuple[float, float]:
    if not 0 <= k <= n:
        raise ValueError(f"need 0 <= k <= n, got k={k}, n={n}")
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _binom_cdf(k: int, n: int) -> float:
    """P(X <= k) for X ~ Binomial(n, 1/2), exact."""
    return float(sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


def mcnemar_exact(b: int, c: int) -> float:
    """b = pairs where only the first condition succeeded, c = only the second.
    p = min(1, 2 * P(X <= min(b, c))), X ~ Binomial(b + c, 1/2)."""
    if b < 0 or c < 0:
        raise ValueError("counts can't be negative")
    if b + c == 0:
        return 1.0
    return min(1.0, 2 * _binom_cdf(min(b, c), b + c))


def holm(p_values: Sequence[float]) -> list[float]:
    """Holm-adjusted p-values, in the input order (monotone, capped at 1)."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def percent_agreement(a: Sequence[Hashable], b: Sequence[Hashable]) -> float | None:
    if len(a) != len(b):
        raise ValueError("raters must label the same items")
    if not a:
        return None
    return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)


def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> float | None:
    """None when undefined: no items, or chance agreement is 1 (both raters
    gave every item the same single label)."""
    observed = percent_agreement(a, b)
    if observed is None:
        return None
    n = len(a)
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[label] * cb[label] for label in ca) / (n * n)
    if expected >= 1.0:
        return None
    return (observed - expected) / (1 - expected)


def rate(k: int, n: int) -> str:
    """`k/n (p%) [lo–hi%]`, the form every rate in the report uses."""
    if n == 0:
        return "0/0 (–)"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%) [{100 * lo:.0f}–{100 * hi:.0f}%]"
