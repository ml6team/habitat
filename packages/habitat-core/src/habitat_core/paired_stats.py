"""Exact paired statistics shared by the layer comparison (design note 105) and the registered
confirmation (design note 170): the exact one-sided McNemar test, Holm's step-down adjustment,
and Tango's (1998) score bound for paired proportions. Moved out of `comparison` so that a
record of a confirmation can hold its reading without importing the comparison's events.
Pure.
"""

import math
from collections.abc import Mapping
from statistics import NormalDist

from .domain import Value


def mcnemar_exact(wins: int, losses: int) -> float:
    """The exact one-sided McNemar p-value: P(X >= wins) for X ~ Binomial(wins + losses, 1/2)."""
    if wins < 0 or losses < 0:
        raise ValueError("wins and losses are counts")
    n = wins + losses
    return sum(math.comb(n, k) for k in range(wins, n + 1)) / 2**n


class Holm(Value):
    alpha: float
    adjusted: dict[str, float]
    # The claims whose adjusted p-value is at most alpha, in the family's order.
    standing: tuple[str, ...]


def holm(pvalues: Mapping[str, float], alpha: float) -> Holm:
    """Holm's step-down adjustment: the i-th smallest p-value times (m - i + 1), capped at 1
    and never below an earlier one, so it is monotone and never below the raw p-value."""
    ranked = sorted(pvalues, key=lambda name: pvalues[name])
    adjusted: dict[str, float] = {}
    running = 0.0
    for rank, name in enumerate(ranked):
        running = max(running, min(1.0, (len(ranked) - rank) * pvalues[name]))
        adjusted[name] = running
    return Holm(
        alpha=alpha,
        adjusted={name: adjusted[name] for name in pvalues},
        standing=tuple(name for name in pvalues if adjusted[name] <= alpha),
    )


def tango_score(wins: int, losses: int, tasks: int, delta: float) -> float:
    """Tango's score statistic for H0: p_candidate - p_baseline = delta on paired tasks
    (Tango 1998, Statistics in Medicine 17:891-908): (b - c - n delta) over
    sqrt(n (2 q + delta (1 - delta))), where q is the maximum-likelihood probability of a loss
    under H0, the positive root of 2n q^2 + (-b - c + (2n - b + c) delta) q
    - c delta (1 - delta) = 0."""
    n, b, c = tasks, wins, losses
    linear = -b - c + (2 * n - b + c) * delta
    constant = -c * delta * (1 - delta)
    root = math.sqrt(max(linear * linear - 8 * n * constant, 0.0))
    q = (root - linear) / (4 * n)
    variance = n * (2 * q + delta * (1 - delta))
    numerator = b - c - n * delta
    if variance <= 0:
        return math.copysign(math.inf, numerator) if numerator else 0.0
    return numerator / math.sqrt(variance)


def tango_lower(wins: int, losses: int, tasks: int, alpha: float) -> float:
    """The one-sided (1 - alpha) lower confidence bound on the paired difference in success,
    candidate minus baseline: the delta at which Tango's score equals the normal quantile,
    found by bisection between -1 and the estimate (the score falls as delta rises)."""
    if tasks < 1 or wins + losses > tasks:
        raise ValueError("Tango's bound needs at least one paired task")
    z = NormalDist().inv_cdf(1 - alpha)
    low, high = -1.0, (wins - losses) / tasks
    if tango_score(wins, losses, tasks, low) <= z:
        return -1.0
    for _ in range(200):
        middle = (low + high) / 2
        if middle in (low, high):
            break
        if tango_score(wins, losses, tasks, middle) > z:
            low = middle
        else:
            high = middle
    return low
