"""Design note 176, part 1a: the power of a held-out design, before it is played. Pure and
seeded.

A change lifts the pass rate of the tasks where its class applies (eligible) from the start's
rate to the changed one, and leaves the other tasks alone; their rates vary between tasks. A
design draws its groups, a share of them eligible, plays each a number of times a side, and
scores each play on the objective. A group is won, lost or tied by its arms' totals, a tie
being an equal value, and the reading is the one-sided sign test over the untied groups, as
control reads it (notes 166 and 170). The detection of each design and its false claims with
no effect are read at note 166's line, the registered line at 12 groups, and the registered
threshold of the design's own size.
"""

import random
from collections.abc import Sequence
from typing import Final, Literal

from pydantic import Field

from .claim_calibration import sign_p
from .confirmation import registered_threshold
from .domain import Value

GroupState = Literal["won", "lost", "tied"]
NOTE_166: Final = 0.10
# Note 170's registered threshold at 12 groups: the plan of 18 Dec reads every design at it.
REGISTERED_12: Final = 0.0352
# The survey of 17 Dec: 48 plays in 69 minutes on the workstation (a proposal to measure again).
PLAYS_AN_HOUR: Final = 42.0
RUNS: Final = 20_000
SEED: Final = 18_122_026


class Objective(Value):
    """B176.2, B176.3: the values a play's objective takes, `levels` evenly spaced from 0 to
    1 (two is pass or fail), and the share of plays whose parts move together, all met or none
    (`coupling`; 1 reads as pass or fail whatever the levels)."""

    levels: int = Field(default=2, ge=2)
    coupling: float = Field(default=1.0, ge=0, le=1)


class Effect(Value):
    """The class's effect: the eligible tasks' rate at the start and with the change, and the
    Beta the other tasks' rates are drawn from (mean 0.6: Kai's 91 of 152 plays, 17 Dec)."""

    start: float = Field(default=0.30, ge=0, le=1)
    changed: float = Field(default=0.60, ge=0, le=1)
    other: tuple[float, float] = (3.0, 2.0)


EFFECT: Final = Effect()


class HeldOutDesign(Value):
    """B176.2: the groups a reading draws, the share where the class applies, the plays a side
    and the objective."""

    name: str
    groups: int = Field(ge=1)
    eligible: float = Field(ge=0, le=1)
    plays: int = Field(default=1, ge=1)
    objective: Objective = Objective()


class PowerResult(Value):
    design: HeldOutDesign
    runs: int
    plays: int
    hours: float
    own_line: float | None
    at_note_166: float
    at_registered: float
    at_own: float
    false_at_note_166: float
    false_at_registered: float
    false_at_own: float
    # The mean share of a reading's groups that tie, with the effect.
    ties: float


def group_state(change: Sequence[int], start: Sequence[int]) -> GroupState:
    """B176.3: a group by its arms' totals over its plays; equal totals are a tie."""
    a, b = sum(change), sum(start)
    return "won" if a > b else "lost" if a < b else "tied"


def _play(rng: random.Random, rate: float, objective: Objective) -> int:
    """One play's objective, in parts met (0 to levels - 1)."""
    parts = objective.levels - 1
    if rng.random() < objective.coupling:
        return parts if rng.random() < rate else 0
    return sum(rng.random() < rate for _ in range(parts))


def _reading(
    rng: random.Random, design: HeldOutDesign, effect: Effect, *, real: bool
) -> tuple[int, int, int]:
    """One reading: groups won, lost and tied."""
    won = lost = tied = 0
    for _ in range(design.groups):
        eligible = rng.random() < design.eligible
        base = effect.start if eligible else rng.betavariate(*effect.other)
        changed = effect.changed if eligible and real else base
        a = [_play(rng, changed, design.objective) for _ in range(design.plays)]
        b = [_play(rng, base, design.objective) for _ in range(design.plays)]
        state = group_state(a, b)
        won += state == "won"
        lost += state == "lost"
        tied += state == "tied"
    return won, lost, tied


def _shares(
    rng: random.Random, design: HeldOutDesign, effect: Effect, runs: int, *, real: bool,
    own: float | None,
) -> tuple[float, float, float, float]:  # fmt: skip
    hits_166 = hits_12 = hits_own = 0
    ties = 0.0
    for _ in range(runs):
        won, lost, tied = _reading(rng, design, effect, real=real)
        p = sign_p(won, lost)
        hits_166 += p <= NOTE_166
        hits_12 += p <= REGISTERED_12
        hits_own += own is not None and p <= own
        ties += tied / design.groups
    return hits_166 / runs, hits_12 / runs, hits_own / runs, ties / runs


def power(
    design: HeldOutDesign, effect: Effect = EFFECT, runs: int = RUNS, seed: int = SEED
) -> PowerResult:
    """B176.1, B176.4 to B176.6: a design's detection of the effect and its false claims with
    none, each over `runs` readings, seeded by the design's name."""
    own = registered_threshold(design.groups)
    real = _shares(random.Random(f"{design.name}:{seed}:effect"), design, effect, runs,
                   real=True, own=own)  # fmt: skip
    null = _shares(random.Random(f"{design.name}:{seed}:null"), design, effect, runs,
                   real=False, own=own)  # fmt: skip
    plays = design.groups * design.plays * 2
    return PowerResult(
        design=design, runs=runs, plays=plays, hours=round(plays / PLAYS_AN_HOUR, 2),
        own_line=own, at_note_166=real[0], at_registered=real[1], at_own=real[2],
        false_at_note_166=null[0], false_at_registered=null[1], false_at_own=null[2],
        ties=real[3],
    )  # fmt: skip


DESIGNS: Final[tuple[HeldOutDesign, ...]] = (
    HeldOutDesign(name="today: confirmation, agent-wide draw", groups=12, eligible=0.25),
    HeldOutDesign(name="today: a class's look, survey-selected", groups=5, eligible=1.0),
    HeldOutDesign(name="eligible draw, 12 groups", groups=12, eligible=1.0),
    HeldOutDesign(name="eligible draw, 12 groups, 3 plays a side", groups=12, eligible=1.0,
                  plays=3),
    HeldOutDesign(name="eligible draw from the pool, 24 groups", groups=24, eligible=1.0),
    HeldOutDesign(name="eligible draw from the pool, 36 groups", groups=36, eligible=1.0),
    HeldOutDesign(name="agent-wide draw from the pool, 36 groups", groups=36, eligible=0.25),
    # Illustrations: the spread of a rating or a composite is the calibration pilot's to read.
    HeldOutDesign(name="eligible, 24 groups, a 5-value objective", groups=24, eligible=1.0,
                  objective=Objective(levels=5, coupling=0.5)),
    HeldOutDesign(name="eligible, 24 groups, an 11-value objective", groups=24, eligible=1.0,
                  objective=Objective(levels=11, coupling=0.5)),
)  # fmt: skip


def power_lines(results: Sequence[PowerResult]) -> tuple[str, ...]:
    """The results as a Markdown table, one line a design."""
    lines = [
        "| Design | Groups | Plays | Hours | Ties | At note 166's line (0.10) | At the registered "
        "line of 12 groups (0.0352) | At the registered threshold of its size | False claims "
        "with no effect (0.10 / 0.0352 / its size) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        own = f"{r.at_own:.0%} ({r.own_line:.4f})" if r.own_line is not None else "none"
        lines.append(
            f"| {r.design.name} | {r.design.groups} | {r.plays} | {r.hours:.1f} | "
            f"{r.ties:.0%} | {r.at_note_166:.0%} | {r.at_registered:.0%} | {own} | "
            f"{r.false_at_note_166:.1%} / {r.false_at_registered:.1%} / {r.false_at_own:.1%} |"
        )
    return tuple(lines)
