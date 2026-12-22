"""Cost in the inner objective, as a tie-break (design note 102). Pure.

Success comes first: a child that scores higher on its minibatch than its parent is accepted
whatever it costs. Between equal scores, cost decides, by a margin the improver config sets
(`tie_saving`); without one, acceptance is strict improvement, as every recorded round ran.
Among candidates tied on validation, the round names the cheapest its best, then the earliest.

Cost is the agent's priced spend per episode when every episode compared has a price, else
its tokens: two minibatches are never compared in mixed units.
"""

from collections.abc import Sequence
from typing import Literal

from habitat_core.domain import Value
from pydantic import Field

# Float error must not turn an equal saving into a missed one (0.1 * 0.9 is 0.09000000000000001).
EPSILON = 1e-9

Unit = Literal["usd", "tokens"]


class EpisodeCost(Value):
    """One evaluated episode as acceptance reads it: its score and what the agent spent.
    An evaluation that ran no episode (a refused candidate, a failed job) is unmeasured: it
    can never make a candidate look cheaper."""

    score: float
    usd: float | None = Field(default=None, ge=0)
    tokens: int = Field(default=0, ge=0)
    measured: bool = True


def unit_of(*batches: Sequence[EpisodeCost]) -> Unit:
    """Dollars when every episode of every batch has a price, else tokens."""
    priced = all(e.usd is not None for batch in batches for e in batch)
    return "usd" if priced else "tokens"


def total(batch: Sequence[EpisodeCost], unit: Unit) -> float:
    if unit == "usd":
        return sum(e.usd or 0.0 for e in batch)
    return float(sum(e.tokens for e in batch))


def accepts(
    parent: Sequence[EpisodeCost], child: Sequence[EpisodeCost], tie_saving: float | None
) -> bool:
    """B102.9: a higher score always; an equal score only when the child costs at least
    `tie_saving` (a share) less than the parent on the same minibatch; a lower score never.
    Without a tie saving, only a higher score."""
    before = sum(e.score for e in parent)
    after = sum(e.score for e in child)
    if after > before + EPSILON:
        return True
    if tie_saving is None or after < before - EPSILON:
        return False
    if not all(e.measured for e in (*parent, *child)):
        return False
    unit = unit_of(parent, child)
    old, new = total(parent, unit), total(child, unit)
    return old > 0 and new <= old * (1 - tie_saving) + EPSILON


def mean_cost(costs: Sequence[EpisodeCost], unit: Unit) -> float:
    if not costs or not all(e.measured for e in costs):
        return float("inf")
    return total(costs, unit) / len(costs)


def best_by_cost(scores: Sequence[float], costs: Sequence[Sequence[EpisodeCost]]) -> int:
    """B102.10: the highest validation score; among ties, the lowest mean validation cost;
    among those, the earliest. `costs` holds each candidate's validation episodes; the unit
    is dollars only when every tied candidate's episodes have a price."""
    top = max(scores)
    tied = [i for i, s in enumerate(scores) if s >= top - EPSILON]
    unit = unit_of(*(costs[i] for i in tied))
    return min(tied, key=lambda i: (mean_cost(costs[i], unit), i))
