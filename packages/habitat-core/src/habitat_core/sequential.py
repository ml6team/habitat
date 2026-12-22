"""The look at a candidate's panel while it plays (design note 138 §2). Pure.

At every finished item, once each panel task has one, the look asks what the full panel would
decide under the step rule: a grid posterior on the candidate's shift on the logit scale
(prior N(0, 1)), each task's difficulty taken from the incumbent's outcomes on it, and, for
every shift, the exact distribution of the wins still possible (unfinished items the
incumbent failed) and the losses (unfinished items it passed). The panel stops for futility
when neither route could adopt the candidate with a chance of 5%, and for efficacy when the
quality route would with 95% and already does on the finished items.

B138.17 holds these numbers to an independent computation with numpy.
"""

import math
from collections.abc import Mapping, Sequence
from statistics import NormalDist

from .domain import Value
from .draws import uniform
from .lab import LabPolicy, pair, quality_route, saving_ratio, tie_breaker
from .lab_types import EarlyStop, PanelItem, PanelRun

_NORMAL = NormalDist()
GRID: tuple[float, ...] = tuple(round(-4.0 + 0.1 * i, 10) for i in range(81))
FUTILITY = 0.05
EFFICACY = 0.95


class Look(Value):
    """What the full panel would decide, from the items finished so far."""

    finished: int
    of: int
    p_quality: float
    # None while the candidate is not faster: the efficiency route is closed.
    p_efficiency: float | None


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))


def _task(item: PanelItem) -> tuple[str, str]:
    return (item.department, item.task_id)


def stratified_order(
    items: Sequence[PanelItem],
    seed: int,
    seconds: Mapping[tuple[str, str, int], float] | None = None,
) -> tuple[int, ...]:
    """Design note 138 §2: the panel's indices with every task's lowest seed first, then the
    next, so each look sees every task; within a seed, the items the incumbent took longest on
    first (`seconds`, by department, task and seed), then a seeded order. Amended 25 Oct 2026:
    loop 1's first option waited 17 minutes for one 32-minute episode started last."""
    took = seconds or {}
    return tuple(
        sorted(
            range(len(items)),
            key=lambda i: (
                items[i].seed,
                -took.get((items[i].department, items[i].task_id, items[i].seed), 0.0),
                uniform(seed, "stratified", items[i].department, items[i].task_id),
                i,
            ),
        )
    )


def difficulties(incumbent: Sequence[PanelRun]) -> dict[tuple[str, str], float]:
    """Each task's logit from the incumbent's graded outcomes on it, (passes + 0.5) / (n + 1)."""
    counts: dict[tuple[str, str], list[int]] = {}
    for run in incumbent:
        if run.graded:
            found = counts.setdefault(_task(run.item), [0, 0])
            found[0] += int(run.passed)
            found[1] += 1
    logits: dict[tuple[str, str], float] = {}
    for task, (passes, n) in counts.items():
        p = (passes + 0.5) / (n + 1)
        logits[task] = math.log(p / (1 - p))
    return logits


def _se(wins: int, losses: int, n: int) -> tuple[float, float]:
    """`habitat_core.lab.pair`'s gain and standard error, from counts on n paired items."""
    gain = (wins - losses) / n
    var = max(((wins + losses) - n * gain * gain) / (n - 1), 0.0) if n > 1 else 1.0
    spread = math.sqrt(var) / math.sqrt(n) if n > 1 else 1.0
    return gain, max(spread, 0.5 / math.sqrt(n))


def quality_counts(wins: int, losses: int, n: int, policy: LabPolicy) -> bool:
    gain, se = _se(wins, losses, n)
    return gain >= policy.min_gain and _NORMAL.cdf(gain / se) >= policy.promote_probability


def efficiency_counts(
    wins: int, losses: int, n: int, policy: LabPolicy, layer: str | None = None
) -> bool:
    """The efficiency route's "as good" on counts (note 098, or design note 138 §2a); for the
    tie-breaker's layers, a tie (B139.21)."""
    gain, se = _se(wins, losses, n)
    margin = policy.efficiency.margin
    if policy.efficiency.confidence is None or tie_breaker(policy, layer):
        return gain >= -margin
    return _NORMAL.cdf((gain + margin) / se) >= policy.efficiency.confidence


def _poisson_binomial(probs: Sequence[float]) -> list[float]:
    dist = [1.0]
    for p in probs:
        nxt = [0.0] * (len(dist) + 1)
        for k, mass in enumerate(dist):
            nxt[k] += mass * (1 - p)
            nxt[k + 1] += mass * p
        dist = nxt
    return dist


def _weights(logits: Mapping[tuple[str, str], float], finished: Sequence[PanelRun]) -> list[float]:
    """The posterior on the grid from the candidate's graded finished items."""
    seen = [
        (logits[_task(r.item)], r.passed) for r in finished if r.graded and _task(r.item) in logits
    ]
    logs: list[float] = []
    for delta in GRID:
        total = -0.5 * delta * delta
        for logit, passed in seen:
            p = _sigmoid(logit + delta)
            total += math.log(p) if passed else math.log(1 - p)
        logs.append(total)
    top = max(logs)
    raw = [math.exp(v - top) for v in logs]
    norm = sum(raw)
    return [v / norm for v in raw]


def faster(
    finished: Sequence[PanelRun],
    incumbent: Sequence[PanelRun],
    policy: LabPolicy,
    layer: str | None = None,
) -> bool:
    """Whether the candidate is cheaper on its finished items by the saving the efficiency
    route needs: per episode (seconds on an unpriced run, dollars on a priced one), or, for a
    `layer` read on time to successful resolution, its seconds over its passed episodes
    (design note 139 §2a)."""
    paired = pair(finished, incumbent)
    if paired.n == 0:
        return False
    saving, _ = saving_ratio(paired, policy, layer)
    return saving is not None and saving <= 1 - policy.efficiency.min_saving


def look(
    incumbent: Sequence[PanelRun],
    finished: Sequence[PanelRun],
    policy: LabPolicy,
    layer: str | None = None,
) -> Look | None:
    """B138.5, B138.16: the predictive probabilities; none until every task of the
    incumbent's panel has a finished item. `P_efficiency` is counted only while the candidate
    is faster on the cost its layer is read on (B139.17)."""
    graded = [r for r in incumbent if r.graded]
    tasks = {_task(r.item) for r in graded}
    done = {r.item: r for r in finished}
    if not graded or not tasks <= {_task(i) for i in done}:
        return None
    logits = difficulties(incumbent)
    weights = _weights(logits, finished)
    n = len(graded)
    wins = losses = 0
    open_failed: list[float] = []
    open_passed: list[float] = []
    for run in graded:
        mine = done.get(run.item)
        if mine is not None and mine.graded:
            wins += int(mine.passed and not run.passed)
            losses += int(run.passed and not mine.passed)
        elif mine is None:
            (open_passed if run.passed else open_failed).append(logits[_task(run.item)])
    quick = faster(finished, incumbent, policy, layer)
    quality = [
        [quality_counts(wins + a, losses + b, n, policy) for b in range(len(open_passed) + 1)]
        for a in range(len(open_failed) + 1)
    ]
    efficient = [
        [
            efficiency_counts(wins + a, losses + b, n, policy, layer)
            for b in range(len(open_passed) + 1)
        ]
        for a in range(len(open_failed) + 1)
    ]
    p_quality = p_efficiency = 0.0
    for weight, delta in zip(weights, GRID, strict=True):
        if weight < 1e-15:
            continue
        pw = _poisson_binomial([_sigmoid(x + delta) for x in open_failed])
        pl = _poisson_binomial([1 - _sigmoid(x + delta) for x in open_passed])
        for a, wa in enumerate(pw):
            if wa == 0.0:
                continue
            row_q, row_e = quality[a], efficient[a]
            for b, lb in enumerate(pl):
                mass = weight * wa * lb
                if row_q[b]:
                    p_quality += mass
                if row_e[b]:
                    p_efficiency += mass
    return Look(
        finished=len(done),
        of=n,
        p_quality=min(1.0, p_quality),
        p_efficiency=min(1.0, p_efficiency) if quick else None,
    )


def early_stop(
    found: Look, finished: Sequence[PanelRun], incumbent: Sequence[PanelRun], policy: LabPolicy
) -> EarlyStop | None:
    """B138.16: futility when neither route could adopt the candidate with 5%; efficacy when
    the quality route would with 95% and the finished items alone pass it; else none."""
    closed = found.p_efficiency is None or found.p_efficiency < FUTILITY
    if found.p_quality < FUTILITY and closed:
        return EarlyStop(
            rule="futility",
            finished=found.finished,
            of=found.of,
            p_quality=round(found.p_quality, 6),
            p_efficiency=None if found.p_efficiency is None else round(found.p_efficiency, 6),
        )
    if found.p_quality >= EFFICACY and quality_route(pair(finished, incumbent), policy):
        return EarlyStop(
            rule="efficacy",
            finished=found.finished,
            of=found.of,
            p_quality=round(found.p_quality, 6),
            p_efficiency=None if found.p_efficiency is None else round(found.p_efficiency, 6),
        )
    return None


def p_gain_at_least(
    incumbent: Sequence[PanelRun], finished: Sequence[PanelRun], gain: float
) -> float:
    """B138.20: P(the candidate's gain on the panel is at least `gain`) from its posterior."""
    graded = [r for r in incumbent if r.graded]
    if not graded:
        return 1.0
    logits = difficulties(incumbent)
    weights = _weights(logits, finished)
    items = [logits[_task(r.item)] for r in graded]
    base = sum(_sigmoid(x) for x in items) / len(items)
    total = 0.0
    for weight, delta in zip(weights, GRID, strict=True):
        shifted = sum(_sigmoid(x + delta) for x in items) / len(items)
        if shifted - base >= gain:
            total += weight
    return min(1.0, total)


def stop_text(found: EarlyStop) -> str:
    """The step's reason for a stopped panel, in words."""
    efficiency = (
        "the efficiency route closed (not faster)"
        if found.p_efficiency is None
        else f"P(as good and cheaper on the full panel) {found.p_efficiency:.2f}"
    )
    aborted = f"; {found.aborted} episodes in flight aborted" if found.aborted else ""
    if found.rule == "futility":
        return (
            f"stopped for futility after {found.finished} of {found.of} items: P(adopted on "
            f"quality on the full panel) {found.p_quality:.2f}, {efficiency}{aborted}"
        )
    return (
        f"stopped for efficacy after {found.finished} of {found.of} items: P(adopted on "
        f"quality on the full panel) {found.p_quality:.2f}{aborted}"
    )
