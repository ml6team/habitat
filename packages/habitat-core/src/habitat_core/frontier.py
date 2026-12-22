"""The model frontier: which of a role's options are worth playing, and which to drop (design
note 106). Pure.

The arms of one role, its declared options and the baseline's own route, play the same
selection tasks a batch at a time. After each batch:

- **Frontier probability (B106.5).** Each arm has a Beta(1 + successes, 1 + failures)
  posterior on its success rate and a normal posterior on the mean log cost per episode. One
  draw from every arm's posteriors is a sample; an arm lies on the frontier in a sample when no
  other arm is at least as successful and at most as costly, one of them strictly. Its
  probability is its share of the samples, the same for the same seed.
- **E-processes (B106.6).** Betting e-processes on the paired tasks, anytime-valid, so a search
  may stop after any batch: one on success (discordant pairs), one on cost (the clipped log
  cost ratio). An arm dominates another with confidence when both reach 1/alpha = 20.
- **Elimination (B106.7)** drops an arm below 0.05 frontier probability or dominated with
  confidence; **the stop rule (B106.8)** ends the role's search once no survivor is uncertain
  after a batch that dropped nothing.

Statistical choices:

- **Log cost posterior.** Normal, centred on the mean of the log costs, with standard error
  their sample standard deviation over sqrt(n). One task has no spread, so its standard error
  is log 4, a factor of four either way. With a handful of tasks a Student t would have wider
  tails; the frontier probability screens arms rather than testing them, and the e-processes
  carry the error control, so the normal of note 106 stays.
- **Costs at or below `COST_FLOOR`** read as `COST_FLOOR`, so every log is finite.
- **Betting.** Each e-process averages the wealth of a fixed grid of bets lambda in
  {0.05, ..., 0.5}; each bet's wealth is the product over tasks of (1 + lambda x), x in
  [-1, 1] the task's score for arm a. Under the null E[x] <= 0 every factor has mean at most
  1, so each wealth, and their average, is a nonnegative supermartingale, and by Ville's
  inequality it ever reaches 20 with probability at most 5%. With tasks drawn at random the
  null is on the mean over tasks.
- **Success score:** +1 when only a resolves the task, -1 when only b does, 0 for a concordant
  pair (its factor is 1). E[x] = p_a - p_b, so the null is "a is not more successful than b".
- **Cost score:** log(cost_b / cost_a), clipped to [-log 4, log 4] and divided by log 4: a
  ratio beyond four counts as four, which bounds the bet and an outlier's weight. The null is
  "a is not cheaper than b" on the mean clipped log ratio.
- **The e-value read** is the process's value after the last task. It is valid at any batch's
  end, depends only on the outcomes, not their order, and cannot make two arms dominate each
  other (domination needs strictly more successes).
"""

import math
import random
import statistics
from collections.abc import Iterable, Sequence
from itertools import accumulate, islice
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from .domain import Value

SAMPLES: Final = 4000
REJECT: Final = 20.0  # 1 / alpha, alpha = 5%
DROP_BELOW: Final = 0.05
UNCERTAIN: Final = (0.1, 0.9)  # inclusive: an arm in here plays the next batch
BETS: Final = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50)
COST_CLIP: Final = math.log(4)
ONE_TASK_LOG_SE: Final = math.log(4)
COST_FLOOR: Final = 1e-6

DropReason = Literal["probability", "dominated"]
Point = tuple[float, float]  # (success, cost)
_Posterior = tuple[float, float, float, float]  # (alpha, beta, mean log cost, standard error)


class TaskOutcome(Value):
    """One arm's episode on one selection task: whether it resolved the task, and its model
    cost (the agent's roles' spend on the meter)."""

    task: str = Field(min_length=1)
    passed: bool
    cost: float = Field(ge=0, allow_inf_nan=False)


class ArmRecord(Value):
    """One arm's outcomes on the role's selection tasks so far, in the order they were
    played. The arms of one search are played on the same tasks in the same order."""

    arm: str = Field(min_length=1)
    outcomes: tuple[TaskOutcome, ...]

    @property
    def successes(self) -> int:
        return sum(outcome.passed for outcome in self.outcomes)


class Domination(Value):
    """The evidence that arm `by` dominates another: its e-values on success and on cost."""

    by: str
    success: float = Field(ge=0)
    cost: float = Field(ge=0)

    @property
    def holds(self) -> bool:
        return self.success >= REJECT and self.cost >= REJECT


class Drop(Value):
    """An arm dropped after a batch, with every reason that applies (B106.7): its frontier
    probability, below `DROP_BELOW`, and the arm that dominates it with confidence."""

    arm: str
    reasons: tuple[DropReason, ...] = Field(min_length=1)
    probability: float = Field(ge=0, le=1)
    dominated_by: Domination | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError("a reason is given once")
        if ("dominated" in self.reasons) != (self.dominated_by is not None):
            raise ValueError("a drop as dominated names the dominating arm, and only then")
        return self


class Elimination(Value):
    """After a batch: every arm's frontier probability, the arms that play on and the arms
    dropped (B106.7)."""

    probabilities: dict[str, float]
    survivors: tuple[str, ...]
    drops: tuple[Drop, ...]


def _check(records: Sequence[ArmRecord]) -> None:
    names = [record.arm for record in records]
    if len(set(names)) != len(names):
        raise ValueError("arms must have distinct names")
    if len({tuple(o.task for o in record.outcomes) for record in records}) > 1:
        raise ValueError("arms must be played on the same tasks in the same order")


def _log_cost(cost: float) -> float:
    return math.log(max(cost, COST_FLOOR))


def _posterior(record: ArmRecord) -> _Posterior:
    logs = [_log_cost(outcome.cost) for outcome in record.outcomes]
    if not logs:
        raise ValueError(f"arm {record.arm!r} has played no task")
    spread = statistics.stdev(logs) / math.sqrt(len(logs)) if len(logs) > 1 else ONE_TASK_LOG_SE
    successes = record.successes
    return 1 + successes, 1 + len(logs) - successes, statistics.fmean(logs), spread


def _draw(rng: random.Random, posterior: _Posterior) -> Point:
    alpha, beta, mean, spread = posterior
    return rng.betavariate(alpha, beta), rng.normalvariate(mean, spread)


def _better(q: Point, p: Point) -> bool:
    return q[0] >= p[0] and q[1] <= p[1] and q != p


def on_frontier(points: Sequence[Point]) -> tuple[bool, ...]:
    """For (success, cost) points, whether each lies on the frontier: no other point is at
    least as successful and at most as costly, one of them strictly (design note 106)."""
    return tuple(not any(_better(q, p) for q in points) for p in points)


def frontier_probability(
    records: Sequence[ArmRecord], *, seed: int, samples: int = SAMPLES
) -> dict[str, float]:
    """Each arm's probability of lying on the success and cost frontier: its share of
    `samples` joint draws from the arms' posteriors, seeded (B106.5)."""
    if samples < 1:
        raise ValueError("at least one sample")
    _check(records)
    if not records:
        return {}
    posteriors = [_posterior(record) for record in records]
    rng = random.Random(seed)
    flags = (on_frontier([_draw(rng, p) for p in posteriors]) for _ in range(samples))
    totals = [sum(column) for column in zip(*flags, strict=True)]
    return {record.arm: total / samples for record, total in zip(records, totals, strict=True)}


def _wager(wealth: tuple[float, ...], score: float) -> tuple[float, ...]:
    if score == 0:
        return wealth
    return tuple(v * (1 + bet * score) for v, bet in zip(wealth, BETS, strict=True))


def _eprocess(scores: Iterable[float]) -> tuple[float, ...]:
    wealths = accumulate(scores, _wager, initial=tuple(1.0 for _ in BETS))
    return tuple(sum(wealth) / len(BETS) for wealth in islice(wealths, 1, None))


def success_eprocess(pairs: Iterable[tuple[bool, bool]]) -> tuple[float, ...]:
    """The e-process against "arm a is not more successful than arm b" after each paired
    task, from (a resolved, b resolved) pairs: discordant pairs bet, concordant ones do not
    (B106.6)."""
    return _eprocess(int(a) - int(b) for a, b in pairs)


def _cost_score(cost_a: float, cost_b: float) -> float:
    ratio = _log_cost(cost_b) - _log_cost(cost_a)
    return max(-1.0, min(1.0, ratio / COST_CLIP))


def cost_eprocess(pairs: Iterable[tuple[float, float]]) -> tuple[float, ...]:
    """The e-process against "arm a is not cheaper than arm b" after each paired task, from
    (a's cost, b's cost) pairs, betting on the log cost ratio clipped to a factor of four."""
    return _eprocess(_cost_score(a, b) for a, b in pairs)


def _now(path: tuple[float, ...]) -> float:
    return path[-1] if path else 1.0


def evidence(a: ArmRecord, b: ArmRecord) -> Domination:
    """The e-values, after the last paired task, that `a` dominates `b`."""
    _check((a, b))
    pairs = tuple(zip(a.outcomes, b.outcomes, strict=True))
    return Domination(
        by=a.arm,
        success=_now(success_eprocess((x.passed, y.passed) for x, y in pairs)),
        cost=_now(cost_eprocess((x.cost, y.cost) for x, y in pairs)),
    )


def dominates(a: ArmRecord, b: ArmRecord) -> bool:
    """Whether `a` dominates `b` with confidence: both e-values at least 20 (alpha = 5%)."""
    return evidence(a, b).holds


def _strongest_first(found: Domination) -> tuple[float, str]:
    return -min(found.success, found.cost), found.by


def _drop(record: ArmRecord, records: Sequence[ArmRecord], probability: float) -> Drop | None:
    found = [evidence(other, record) for other in records if other.arm != record.arm]
    holding = sorted((e for e in found if e.holds), key=_strongest_first)
    reasons: tuple[DropReason, ...] = (
        *(("probability",) if probability < DROP_BELOW else ()),
        *(("dominated",) if holding else ()),
    )
    if not reasons:
        return None
    return Drop(
        arm=record.arm,
        reasons=reasons,
        probability=probability,
        dominated_by=holding[0] if holding else None,
    )


def eliminate(records: Sequence[ArmRecord], *, seed: int, samples: int = SAMPLES) -> Elimination:
    """After a batch, drop each arm whose frontier probability is below 0.05 or which another
    arm dominates with confidence, recording every reason that applies; when several arms
    dominate it, the one with the strongest evidence (the larger of the smaller e-values),
    then the name (B106.7)."""
    probabilities = frontier_probability(records, seed=seed, samples=samples)
    drops = tuple(
        drop
        for record in records
        if (drop := _drop(record, records, probabilities[record.arm])) is not None
    )
    dropped = {drop.arm for drop in drops}
    return Elimination(
        probabilities=probabilities,
        survivors=tuple(record.arm for record in records if record.arm not in dropped),
        drops=drops,
    )


def should_stop(probabilities: Iterable[float], *, dropped_last_batch: bool) -> bool:
    """Whether a role's search stops: no surviving arm's frontier probability lies between
    0.1 and 0.9, after a batch that dropped nothing (B106.8). The caller also stops when the
    selection tasks run out or the meter cannot admit another batch."""
    low, high = UNCERTAIN
    return not dropped_last_batch and not any(low <= p <= high for p in probabilities)
