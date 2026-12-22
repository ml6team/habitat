"""The hand-over between an experiment's runs (design note 105 §7; research 05, lessons 1, 4
and 5). Pure.

A finished run hands the next one its yields per stage as Beta counts, its effects per
department and one learning-curve point per layer. The inputs are plain records named after
what the run records: an optimiser round's proposals and acceptances (note 102), a model
frontier's arms played and kept (note 106), and a candidate's gain per department on the
held-out draw (phase 3). A fold over the comparison's events feeds them once those events
exist.
"""

from collections.abc import Sequence
from typing import Self

from pydantic import Field, model_validator

from .domain import Value

FRONTIER_LAYER = "model"


class Beta(Value):
    """A yield as Beta counts: the uniform prior plus successes (a) and failures (b)."""

    a: int = Field(ge=1)
    b: int = Field(ge=1)

    @property
    def mean(self) -> float:
        return self.a / (self.a + self.b)


def beta(successes: int, trials: int) -> Beta:
    """The uniform prior updated with `successes` out of `trials`."""
    return Beta(a=1 + successes, b=1 + trials - successes)


class RoundRecord(Value):
    """One optimiser round of a layer (note 102): the children it proposed, those it accepted,
    whether it froze a candidate, and its spend and episodes on the meter."""

    layer: str
    proposed: int = Field(ge=0)
    accepted: int = Field(ge=0)
    candidate: bool
    spend_eur: float = Field(ge=0)
    episodes: int = Field(ge=0)

    @model_validator(mode="after")
    def _accepted_were_proposed(self) -> Self:
        if self.accepted > self.proposed:
            raise ValueError("a round accepts at most the children it proposed")
        return self


class FrontierRecord(Value):
    """One role's model frontier (note 106): arms played and kept, its spend and episodes."""

    role: str
    played: int = Field(ge=0)
    kept: int = Field(ge=0)
    spend_eur: float = Field(ge=0)
    episodes: int = Field(ge=0)

    @model_validator(mode="after")
    def _kept_were_played(self) -> Self:
        if self.kept > self.played:
            raise ValueError("a frontier keeps at most the arms it played")
        return self


class DepartmentEffect(Value):
    """A layer's candidate's gain in success over the baseline condition in one department, on
    the held-out tasks it played there."""

    layer: str
    department: str
    gain: float
    tasks: int = Field(ge=1)


class Yields(Value):
    """Research 05, lesson 1: GEPA children accepted per proposal, frontier arms kept per arm
    played, rounds that produced a candidate."""

    children: Beta
    arms: Beta
    rounds: Beta


class CurvePoint(Value):
    """Research 05, lesson 5: one layer's optimisation spend and its candidate's gain, with the
    round's size; none for a candidate that was not measured, zero for a layer that froze no
    candidate (B105.5)."""

    layer: str
    spend_eur: float
    gain: float | None
    episodes: int


class HandOver(Value):
    yields: Yields
    effects: tuple[DepartmentEffect, ...]
    curve: tuple[CurvePoint, ...]


def yields(rounds: Sequence[RoundRecord], frontiers: Sequence[FrontierRecord]) -> Yields:
    """Each stage's yield, pooled over the run's rounds and frontiers."""
    return Yields(
        children=beta(sum(r.accepted for r in rounds), sum(r.proposed for r in rounds)),
        arms=beta(sum(f.kept for f in frontiers), sum(f.played for f in frontiers)),
        rounds=beta(sum(r.candidate for r in rounds), len(rounds)),
    )


def _gain(effects: Sequence[DepartmentEffect]) -> float | None:
    """The departments' gains weighted by their tasks; none when nothing was measured."""
    tasks = sum(e.tasks for e in effects)
    return sum(e.gain * e.tasks for e in effects) / tasks if tasks else None


def curve_points(
    rounds: Sequence[RoundRecord],
    frontiers: Sequence[FrontierRecord],
    effects: Sequence[DepartmentEffect],
) -> tuple[CurvePoint, ...]:
    """One point per layer, in the order the layers first appear: its rounds' (or, for the
    model layer, its frontiers') spend and episodes, and its candidate's gain pooled over the
    departments, weighted by their tasks."""
    spent: dict[str, tuple[float, int, bool]] = {}
    for r in rounds:
        eur, episodes, frozen = spent.get(r.layer, (0.0, 0, False))
        spent[r.layer] = (eur + r.spend_eur, episodes + r.episodes, frozen or r.candidate)
    for f in frontiers:
        eur, episodes, _ = spent.get(FRONTIER_LAYER, (0.0, 0, True))
        spent[FRONTIER_LAYER] = (eur + f.spend_eur, episodes + f.episodes, True)
    return tuple(
        CurvePoint(
            layer=layer,
            spend_eur=eur,
            gain=_gain([e for e in effects if e.layer == layer]) if frozen else 0.0,
            episodes=episodes,
        )
        for layer, (eur, episodes, frozen) in spent.items()
    )


def hand_over(
    rounds: Sequence[RoundRecord],
    frontiers: Sequence[FrontierRecord],
    effects: Sequence[DepartmentEffect],
) -> HandOver:
    """What the next run starts from (B105.13): yields, every department's effect and not only
    their mean, and one curve point per layer."""
    return HandOver(
        yields=yields(rounds, frontiers),
        effects=tuple(sorted(effects, key=lambda e: (e.layer, e.department))),
        curve=curve_points(rounds, frontiers, effects),
    )


def proposals_per_success(yield_: Beta) -> float:
    """How many proposals the next run expects to buy one success: the reciprocal of the
    yield's mean, (a + b) / a (8 / 3 for Beta(3, 5))."""
    return (yield_.a + yield_.b) / yield_.a
