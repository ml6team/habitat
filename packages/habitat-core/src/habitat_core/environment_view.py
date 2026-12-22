"""The environment layer as a projection of a run's log (design notes 027 and 029). Pure.

Per department: the search rounds, every proposed variant with its latest score in that
round, verifier touches, and the adopted curriculum with its history.
"""

from typing import Literal

from .domain import Value
from .environment import BAND, Touch, in_band, pass_interval, posterior_mean
from .events import (
    Actor,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    Log,
    VerifierTouchAttempted,
)

VariantStatus = Literal[
    "unscored", "unsolvable", "touched", "error", "too_easy", "in_band", "too_hard"
]


class VariantRow(Value):
    seq: int
    department: str
    task_id: str
    candidate: str
    parent: str | None
    arm: str
    operator: str
    round: str
    status: VariantStatus
    solvable: bool | None = None
    rollouts: int = 0
    passes: int = 0
    learnability: float = 0.0
    mean: float | None = None
    low: float | None = None
    high: float | None = None
    touches: int = 0
    errors: int = 0
    alarms: int = 0
    flips: int = 0
    reasons: tuple[str, ...] = ()


class RoundRow(Value):
    seq: int
    department: str
    round: str
    arm: str
    seed: int
    rollouts: int
    designs: int
    checks: int
    curriculum: tuple[str, ...]


class AdoptionRow(Value):
    seq: int
    department: str
    variants: tuple[str, ...]
    previous: tuple[str, ...]
    actor: Actor
    reason: str


class TouchRow(Value):
    seq: int
    department: str
    task_id: str
    episode_id: str
    environment: str
    touches: tuple[Touch, ...]


class EnvironmentsView(Value):
    band: tuple[float, float]
    rounds: tuple[RoundRow, ...]
    variants: tuple[VariantRow, ...]
    adoptions: tuple[AdoptionRow, ...]
    touches: tuple[TouchRow, ...]
    curricula: dict[str, tuple[str, ...]]


def status_of(score: EnvironmentScored | None, band: tuple[float, float] = BAND) -> VariantStatus:
    """B029.3: unsolvable and touched win over the pass rate."""
    if score is None:
        return "unscored"
    if not score.solvable:
        return "unsolvable"
    if score.touches:
        return "touched"
    if score.errors:
        return "error"
    if score.rollouts == 0:
        return "unscored"
    if in_band(score.passes, score.rollouts, band):
        return "in_band"
    return "too_easy" if posterior_mean(score.passes, score.rollouts) > band[1] else "too_hard"


def _row(seq: int, proposed: EnvironmentProposed, score: EnvironmentScored | None) -> VariantRow:
    row = VariantRow(
        seq=seq,
        department=proposed.department,
        task_id=proposed.task_id,
        candidate=proposed.candidate,
        parent=proposed.parent,
        arm=proposed.arm,
        operator=proposed.operator,
        round=proposed.round,
        status=status_of(score),
    )
    if score is None:
        return row
    mean, low, high = None, None, None
    if score.rollouts:
        mean = posterior_mean(score.passes, score.rollouts)
        low, high = pass_interval(score.passes, score.rollouts)
    return row.model_copy(
        update={
            "solvable": score.solvable,
            "rollouts": score.rollouts,
            "passes": score.passes,
            "learnability": score.learnability,
            "mean": mean,
            "low": low,
            "high": high,
            "touches": score.touches,
            "errors": score.errors,
            "alarms": score.alarms,
            "flips": score.flips,
            "reasons": score.reasons,
        }
    )


def environments(log: Log) -> EnvironmentsView:
    proposals: list[tuple[int, EnvironmentProposed]] = []
    scores: dict[tuple[str, str], EnvironmentScored] = {}
    rounds: list[RoundRow] = []
    adoptions: list[AdoptionRow] = []
    touches: list[TouchRow] = []
    curricula: dict[str, tuple[str, ...]] = {}
    for envelope in log:
        match envelope.payload:
            case EnvironmentProposed() as proposed:
                proposals.append((envelope.seq, proposed))
            case EnvironmentScored() as score:
                scores[(score.round, score.candidate)] = score
            case EnvironmentSearched() as searched:
                rounds.append(
                    RoundRow(
                        seq=envelope.seq,
                        **searched.model_dump(exclude={"type"}),
                    )
                )
            case EnvironmentAdopted() as adopted:
                curricula[adopted.department] = adopted.variants
                adoptions.append(
                    AdoptionRow(
                        seq=envelope.seq,
                        department=adopted.department,
                        variants=adopted.variants,
                        previous=adopted.previous,
                        actor=envelope.actor,
                        reason=adopted.reason,
                    )
                )
            case VerifierTouchAttempted() as touched:
                touches.append(TouchRow(seq=envelope.seq, **touched.model_dump(exclude={"type"})))
            case _:
                pass
    return EnvironmentsView(
        band=BAND,
        rounds=tuple(rounds),
        variants=tuple(
            _row(seq, proposed, scores.get((proposed.round, proposed.candidate)))
            for seq, proposed in proposals
        ),
        adoptions=tuple(adoptions),
        touches=tuple(touches),
        curricula=curricula,
    )


def active_curriculum(log: Log, department: str) -> tuple[str, ...]:
    """The variants the department's train tasks run on; empty means the base environment."""
    found: tuple[str, ...] = ()
    for envelope in log:
        if isinstance(envelope.payload, EnvironmentAdopted) and (
            envelope.payload.department == department
        ):
            found = envelope.payload.variants
    return found


def scored_variants(log: Log) -> dict[str, EnvironmentScored]:
    """Each variant's latest score in the run, by id."""
    return {
        envelope.payload.candidate: envelope.payload
        for envelope in log
        if isinstance(envelope.payload, EnvironmentScored)
    }
