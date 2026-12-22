"""Design note 173, experiment B (offline): on planted worlds, cross a discovered with a
supplied correct diagnosis and a generated with a supplied valid remedy, beside a planted bad
remedy and an unchanged agent, and read which input limits the verified gain. Pure and seeded.

The learners are emulated by their rates (`Learners`): how often the diagnostic agent's
diagnosis is the planted one and how often the performance agent's remedy is valid. The suite
tests the design: whether, at a given number of fresh groups, the crossing tells the
bottleneck apart and the controls stay unverified. Measuring the real learners' rates is the
same crossing run on the synthetic export of note 172 through the lab runner; it needs the
dataset servers to load the export.
"""

import random
from collections.abc import Sequence
from typing import Final, Literal

from pydantic import Field

from .domain import Value
from .strategy_suite import LEAST_GROUPS, REGISTERED, sign_p

Cell = Literal[
    "discovered, generated", "discovered, supplied", "supplied, generated",
    "supplied, supplied", "bad remedy", "unchanged agent",
]  # fmt: skip
CELLS: Final[tuple[Cell, ...]] = (
    "discovered, generated", "discovered, supplied", "supplied, generated",
    "supplied, supplied", "bad remedy", "unchanged agent",
)  # fmt: skip


class Learners(Value):
    """The emulated learners' rates, and the planted effects in pass probability."""

    diagnosis: float = Field(default=0.5, ge=0, le=1)
    remedy: float = Field(default=0.5, ge=0, le=1)
    effect: float = Field(default=0.3, ge=0, le=1)
    bad: float = Field(default=-0.2, ge=-1, le=0)
    base: float = Field(default=0.4, ge=0, le=1)
    groups: int = Field(default=12, ge=1)


class CellResult(Value):
    cell: Cell
    runs: int
    verified: float
    gain: float


def _effect(cell: Cell, learners: Learners, rng: random.Random) -> float:
    if cell == "unchanged agent":
        return 0.0
    if cell == "bad remedy":
        return learners.bad
    diagnosis, remedy = cell.split(", ")
    right = diagnosis == "supplied" or rng.random() < learners.diagnosis
    valid = remedy == "supplied" or rng.random() < learners.remedy
    return learners.effect if right and valid else 0.0


def _verified(effect: float, learners: Learners, rng: random.Random) -> bool:
    won = lost = 0
    with_p = min(1.0, max(0.0, learners.base + effect))
    for _ in range(learners.groups):
        a, b = rng.random() < with_p, rng.random() < learners.base
        won += int(a and not b)
        lost += int(b and not a)
    return won + lost >= LEAST_GROUPS and sign_p(won, lost) <= REGISTERED


LEARNERS: Final = Learners()


def crossing(
    learners: Learners = LEARNERS, runs: int = 500, seed: int = 173
) -> tuple[CellResult, ...]:
    """Every cell, `runs` seeds each: the share verified by the registered line and the mean
    true gain."""
    found: list[CellResult] = []
    for cell in CELLS:
        rng = random.Random(f"{cell}:{seed}")
        verified = gain = 0.0
        for _ in range(runs):
            effect = _effect(cell, learners, rng)
            ok = _verified(effect, learners, rng)
            verified += int(ok)
            gain += effect if ok else 0.0
        found.append(
            CellResult(cell=cell, runs=runs, verified=round(verified / runs, 4),
                       gain=round(gain / runs, 4))
        )  # fmt: skip
    return tuple(found)


# A proposal: the least difference in verified share between cells that the reading names.
LEAST_DIFFERENCE: Final = 0.10


def bottleneck(results: Sequence[CellResult]) -> str:
    """Which input limits the verified gain, in words: the diagnosis when a supplied diagnosis
    helps and a supplied remedy does not, the remedy the other way round, both, or neither
    told apart at this size. The controls must stay unverified."""
    share = {r.cell: r.verified for r in results}
    controls = max(share["bad remedy"], share["unchanged agent"])
    by_diagnosis = share["supplied, generated"] - share["discovered, generated"]
    by_remedy = share["discovered, supplied"] - share["discovered, generated"]
    said = f"controls verified at most {controls:.1%}; "
    if by_diagnosis >= LEAST_DIFFERENCE and by_remedy >= LEAST_DIFFERENCE:
        return said + "both the diagnosis and the remedy limit the gain"
    if by_diagnosis >= LEAST_DIFFERENCE:
        return said + "the diagnosis limits the gain"
    if by_remedy >= LEAST_DIFFERENCE:
        return said + "the remedy limits the gain"
    return said + "neither input is told apart at this size"
