"""Design note 167, part 10: the error rates of a look schedule, computed before it is used.

A held-out reading is tested by the one-sided exact sign test over its untied tasks. Looking
at it more than once, or testing more than one candidate, raises the chance that a change of
no effect crosses the threshold somewhere. These functions give that chance exactly, by
following every path of fair signs through the looks, and the chance that a real effect is
found. A design that cannot meet its targets within its cap is reported as such; the
threshold is never relaxed to fit a budget (B167.29). Pure.
"""

from collections.abc import Sequence
from math import comb
from typing import Final

from pydantic import Field

from .domain import Value

# The proposals of plan section 3: a family-wise false-claim limit and a detection target.
FALSE_CLAIM_LIMIT: Final = 0.05
DETECTION_TARGET: Final = 0.80


def sign_p(wins: int, losses: int) -> float:
    """The one-sided exact sign test: the chance of at least `wins` of `wins + losses` fair
    signs."""
    n = wins + losses
    if n == 0:
        return 1.0
    return sum(comb(n, k) for k in range(wins, n + 1)) / 2**n


def crossing(looks: Sequence[int], alpha: float, win: float = 0.5) -> float:
    """The chance that a sequence of independent untied tasks, each won with chance `win`,
    reads `sign_p <= alpha` at one of `looks` (numbers of untied tasks, rising). With
    `win` one half this is the false-claim rate of the schedule for one candidate."""
    ordered = sorted(set(looks))
    if not ordered or ordered[0] < 1:
        return 0.0
    # The chance of each number of wins among the paths that have not crossed yet.
    alive: dict[int, float] = {0: 1.0}
    crossed = 0.0
    at = 0
    for look in ordered:
        for _ in range(look - at):
            step: dict[int, float] = {}
            for wins, chance in alive.items():
                step[wins + 1] = step.get(wins + 1, 0.0) + chance * win
                step[wins] = step.get(wins, 0.0) + chance * (1 - win)
            alive = step
        at = look
        for wins in [w for w in alive if sign_p(w, look - w) <= alpha]:
            crossed += alive.pop(wins)
    return crossed


def family_rate(rate: float, candidates: int) -> float:
    """The chance that at least one of `candidates` independent candidates of no effect
    crosses, each with the schedule's `rate`."""
    return 1 - (1 - rate) ** max(candidates, 0)


def thresholds(cap: int) -> tuple[float, ...]:
    """Every value the sign test can take on up to `cap` untied tasks, rising: the only
    thresholds that differ."""
    return tuple(sorted({sign_p(w, n - w) for n in range(1, cap + 1) for w in range(n + 1)}))


class Design(Value):
    """A look schedule judged against its targets: the largest per-look threshold whose
    family-wise false-claim rate is within the limit, the rate at it, the chance of finding
    the material effect, and whether that meets the detection target."""

    looks: tuple[int, ...]
    candidates: int = Field(ge=1)
    limit: float
    effect_win: float
    alpha: float | None
    false_claim: float
    detection: float
    target: float

    @property
    def sufficient(self) -> bool:
        return self.alpha is not None and self.detection >= self.target

    @property
    def text(self) -> str:
        looks = ", ".join(map(str, self.looks))
        if self.alpha is None:
            return (
                f"looks at {looks} untied tasks, {self.candidates} candidates: no threshold "
                f"keeps the false-claim rate within {self.limit:.0%}: insufficient evidence"
            )
        said = (
            f"looks at {looks} untied tasks, {self.candidates} candidates: threshold "
            f"{self.alpha:.4f} a look, false-claim rate {self.false_claim:.2%}, detection "
            f"{self.detection:.0%} of a change that wins {self.effect_win:.0%} of untied tasks"
        )
        if self.sufficient:
            return said
        return (
            f"{said}: below the {self.target:.0%} target, so a reading within this cap may "
            "end as insufficient evidence; the threshold is not relaxed"
        )


def design(
    looks: Sequence[int],
    *,
    effect_win: float,
    candidates: int = 1,
    limit: float = FALSE_CLAIM_LIMIT,
    target: float = DETECTION_TARGET,
) -> Design:
    """B167.28, B167.29: the schedule's calibrated threshold and what it can detect."""
    ordered = tuple(sorted(set(looks)))
    best: float | None = None
    for alpha in thresholds(ordered[-1] if ordered else 0):
        if family_rate(crossing(ordered, alpha), candidates) <= limit:
            best = alpha
        else:
            break
    if best is None:
        return Design(
            looks=ordered, candidates=candidates, limit=limit, effect_win=effect_win,
            alpha=None, false_claim=0.0, detection=0.0, target=target,
        )  # fmt: skip
    return Design(
        looks=ordered, candidates=candidates, limit=limit, effect_win=effect_win, alpha=best,
        false_claim=family_rate(crossing(ordered, best), candidates),
        detection=crossing(ordered, best, effect_win), target=target,
    )  # fmt: skip
