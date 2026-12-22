"""An environment round as events, from control's own ledger (design note 027). Pure.

The search reports what it proposed, its curricula and its designer calls; everything it
spent on episodes and checks comes from the jobs control ran and recorded.
"""

from collections.abc import Iterable, Sequence
from typing import Literal

from habitat_core.domain import Value
from habitat_core.environment import (
    ENVIRONMENT_KIND,
    EnvVariant,
    PoolItem,
    variant_id,
)
from habitat_core.environment import (
    learnability as learnability_of,
)
from habitat_core.environment_view import active_curriculum, scored_variants
from habitat_core.events import (
    ArtefactRegistered,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeGraded,
    EpisodeStarted,
    Log,
)
from habitat_core.learning import SearchResult

from habitat_control.core.registry import registered

Verdict = Literal["replay", "wrapped"]


class JobEntry(Value):
    """One episode a learner asked for, as control saw it."""

    tag: str
    variant: str | None
    task_id: str
    outcome: str
    wrapped_pass: bool = False
    touched: bool = False
    errored: bool = False
    # Design note 082: the judges' scores on the episode, when they scored it.
    completion: float | None = None
    quality: float | None = None


class CheckEntry(Value):
    tag: str
    variant: str
    solvable: bool
    reasons: tuple[str, ...] = ()


def variant_registration(
    log: Log, variant: EnvVariant, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering this variant, or None when the log already holds it."""
    found = variant_id(variant)
    if found in registered(log):
        return None
    return ArtefactRegistered(artefact_id=found, kind=ENVIRONMENT_KIND, level=0, parents=parents)


def passed(entry: JobEntry, verdict: Verdict) -> bool:
    return entry.wrapped_pass if verdict == "wrapped" else entry.outcome == "pass"


def gradable(entry: JobEntry, verdict: Verdict) -> bool:
    if verdict == "wrapped":
        return entry.outcome != "ungradable"
    return entry.outcome in ("pass", "fail")


def scored(
    *,
    department: str,
    round_id: str,
    tag: str,
    variant: EnvVariant,
    jobs: Sequence[JobEntry],
    checks: Sequence[CheckEntry],
    verdict: Verdict,
) -> EnvironmentScored:
    """One variant's evaluation by one arm. Solvability may come from any check of the
    variant in the round: the bandit reuses the other arms' checks."""
    found = variant_id(variant)
    mine = [j for j in jobs if j.tag == tag and j.variant == found]
    verdicts = [c for c in checks if c.variant == found]
    own = [c for c in verdicts if c.tag == tag]
    check = (own or verdicts or [None])[-1]
    counted = [j for j in mine if gradable(j, verdict)]
    passes = sum(1 for j in counted if passed(j, verdict))
    solvable = check is not None and check.solvable
    usable = solvable and not any(j.touched or j.errored for j in mine) and bool(counted)
    return EnvironmentScored(
        department=department,
        task_id=variant.task_id,
        candidate=found,
        round=round_id,
        solvable=solvable,
        rollouts=len(counted),
        passes=passes,
        learnability=learnability_of(passes, len(counted)) if usable else 0.0,
        touches=sum(1 for j in mine if j.touched),
        errors=sum(1 for j in mine if j.errored),
        alarms=sum(1 for j in mine if j.outcome == "tamper"),
        flips=sum(1 for j in mine if j.wrapped_pass and j.outcome != "pass"),
        reasons=check.reasons if check is not None else (),
        completion=_mean([j.completion for j in mine if j.completion is not None]),
        quality=_mean([j.quality for j in mine if j.quality is not None]),
    )


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def round_events(
    *,
    department: str,
    round_id: str,
    seed: int,
    result: SearchResult,
    jobs: Sequence[JobEntry],
    checks: Sequence[CheckEntry],
    pool: Iterable[EnvVariant],
    verdict: Verdict,
) -> tuple[EnvironmentProposed | EnvironmentScored | EnvironmentSearched, ...]:
    """Per arm: its proposals, every variant it evaluated, and what it spent (B027.9)."""
    known = {variant_id(v): v for v in pool}
    for arm in result.arms:
        known.update({variant_id(p.variant): p.variant for p in arm.proposals})
    events: list[EnvironmentProposed | EnvironmentScored | EnvironmentSearched] = []
    for arm in result.arms:
        events.extend(
            EnvironmentProposed(
                department=department,
                task_id=p.variant.task_id,
                candidate=variant_id(p.variant),
                parent=p.parent,
                arm=arm.arm,
                operator=p.operator,
                round=round_id,
            )
            for p in arm.proposals
        )
        touched = {j.variant for j in jobs if j.tag == arm.arm and j.variant} | {
            c.variant for c in checks if c.tag == arm.arm
        }
        events.extend(
            scored(
                department=department, round_id=round_id, tag=arm.arm, variant=known[found],
                jobs=jobs, checks=checks, verdict=verdict,
            )
            for found in sorted(touched)
            if found in known
        )  # fmt: skip
        events.append(
            EnvironmentSearched(
                department=department,
                round=round_id,
                arm=arm.arm,
                seed=seed,
                rollouts=sum(1 for j in jobs if j.tag == arm.arm),
                designs=arm.designs,
                checks=sum(1 for c in checks if c.tag == arm.arm),
                curriculum=arm.curriculum,
            )
        )
    return tuple(events)


def adoption(
    log: Log, department: str, variants: tuple[str, ...], reason: str
) -> EnvironmentAdopted:
    return EnvironmentAdopted(
        department=department,
        variants=variants,
        previous=active_curriculum(log, department),
        reason=reason,
    )


BASE = "base:"


def base_item(task_id: str) -> str:
    return f"{BASE}{task_id}"


def observed(passes: int, rollouts: int) -> float:
    return passes / rollouts if rollouts else 0.5


def pool_items(log: Log, department: str, train: Sequence[str]) -> tuple[PoolItem, ...]:
    """Principle 4's pool (note 028): the base train tasks, rated by the run's episodes on
    the base environment, and every variant the search scored, solvable or not. A rate is the
    observed pass rate, so an item always failed or always passed carries no learning signal;
    an item with no rollouts sits at one half."""
    started: dict[tuple[str, str, str], str | None] = {}
    counts: dict[str, list[int]] = {t: [0, 0] for t in train}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as start if start.department == department:
                started[(start.agent, start.department, start.task_id)] = start.environment
            case EpisodeGraded() as graded if graded.department == department:
                key = (graded.agent, graded.department, graded.task_id)
                on_base = key in started and started.pop(key) is None
                if on_base and graded.task_id in counts and graded.outcome in ("pass", "fail"):
                    counts[graded.task_id][0] += graded.outcome == "pass"
                    counts[graded.task_id][1] += 1
            case _:
                pass
    base = tuple(
        PoolItem(id=base_item(task), rate=observed(s, n)) for task, (s, n) in counts.items()
    )
    variants = tuple(
        PoolItem(
            id=score.candidate,
            rate=observed(score.passes, score.rollouts) if score.solvable else 0.0,
            solvable=score.solvable,
        )
        for score in scored_variants(log).values()
        if score.department == department
    )
    return (*base, *variants)
