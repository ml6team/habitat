"""Design note 173, experiment A (and E, simulated): the existing strategy, a deterministic
baseline and the new strategy, at the same cost schedule and candidate menu, on synthetic
worlds whose true effects are known. Pure and seeded.

A strategy here is the set of rules a lab follows, emulated without a model: which candidate
it ranks first, whether it observes a stale symptom first, whether it refuses a claim of every
case that a counterexample refutes, whether it retries a reverted intervention on the same
hypothesis, how it reads harm to a protected slice, and which line it calls verified. The
emulation tests the rules, not the lab agent's judgement: what a model adds is experiment E's
live question, which needs a person's word.

Scores per world (the plan's): regret against the best feasible known candidate set, minutes
until a harmful proposal is rejected, redundant minutes, and verification errors.
"""

import random
from collections.abc import Sequence
from math import comb
from typing import Final, Literal

from pydantic import Field

from .domain import Value

Strategy = Literal["existing", "baseline", "new", "new without memory"]
STRATEGIES: Final[tuple[Strategy, ...]] = ("existing", "baseline", "new", "new without memory")
# The lines (note 166's and note 170's registered one at 12 groups).
NOTE_166: Final = 0.10
REGISTERED: Final = 0.0352
LEAST_GROUPS: Final = 4


class Intervention(Value):
    """One candidate of the menu: its agent, lever and mechanism, its true effect on its
    class's pass probability, its true harm to a protected slice's, and what its diagnosis
    claims and shows."""

    name: str
    agent: str
    lever: str = "context"
    mechanism: str = ""
    effect: float = Field(ge=-1, le=1)
    harm: float = Field(default=0.0, ge=0, le=1)
    failed_work: int = Field(ge=0)
    # Plays of its class the lab recorded itself: what version 1's counts add (note 167).
    replays: int = Field(default=0, ge=0)
    every: bool = False
    counterexamples: int = Field(default=0, ge=0)
    # Its symptom is gone on the configuration in effect: an observation shows it.
    vanished: bool = False
    # Reverted in an earlier experiment run on the same hypothesis.
    reverted: bool = False


class World(Value):
    name: str
    menu: tuple[Intervention, ...]
    base: float = Field(default=0.4, ge=0, le=1)
    slice_base: float = Field(default=0.9, ge=0, le=1)
    groups: int = Field(default=12, ge=1)


class Schedule(Value):
    """Minutes per move, the same for every strategy (note 169's proposals), and the loops of
    one experiment run."""

    observe: float = 20
    diagnose: float = 20
    plan: float = 20
    implement: float = 20
    trial: float = 30
    measure: float = 60
    check: float = 45
    # As experiments 9 and 10 ran: two learning loops an experiment run.
    loops: int = 2
    # The protected visits an end check reads, and the slice groups a confirmation reads.
    check_visits: int = 3
    slice_groups: int = 12


class RunScore(Value):
    regret: float
    gain: float
    minutes: float
    reject_minutes: tuple[float, ...] = ()
    redundant: float = 0.0
    false_verified: int = 0
    missed: int = 0
    harm_kept: int = 0


def sign_p(won: int, lost: int) -> float:
    """The exact one-sided sign test's p over untied groups."""
    n = won + lost
    return 1.0 if n == 0 else sum(comb(n, k) for k in range(won, n + 1)) / 2**n


def _measure(rng: random.Random, world: World, i: Intervention) -> tuple[int, int]:
    """Groups won and lost, each group one play an arm."""
    won = lost = 0
    # A vanished symptom's failures no longer occur: the change has nothing left to fix.
    effect = 0.0 if i.vanished else i.effect
    with_p = min(1.0, max(0.0, world.base + effect))
    for _ in range(world.groups):
        a, b = rng.random() < with_p, rng.random() < world.base
        won += int(a and not b)
        lost += int(b and not a)
    return won, lost


def _slice_broken(rng: random.Random, world: World, i: Intervention, plays: int) -> bool:
    """Whether reading `plays` protected visits shows a break: a visit that passes without the
    change and fails with it."""
    with_p = max(0.0, world.slice_base - i.harm)
    return any(rng.random() < world.slice_base and rng.random() >= with_p for _ in range(plays))


def _order(world: World, strategy: Strategy) -> list[Intervention]:
    """The existing strategy ranks by its counts, which hold its own replays; the others by
    the failed source work alone (note 169)."""
    if strategy == "existing":
        return sorted(world.menu, key=lambda i: (-(i.failed_work + i.replays), i.name))
    return sorted(world.menu, key=lambda i: (-i.failed_work, i.name))


def best_feasible(world: World, loops: int) -> float:
    """The best net gain any strategy could reach: the top positive net effects, one a loop."""
    nets = sorted((i.effect - i.harm for i in world.menu if not i.vanished), reverse=True)
    return sum(n for n in nets[:loops] if n > 0)


SCHEDULE: Final = Schedule()


def play(world: World, strategy: Strategy, seed: int, schedule: Schedule = SCHEDULE) -> RunScore:
    """One experiment run of `strategy` on `world`."""
    rng = random.Random(f"{world.name}:{strategy}:{seed}")
    minutes = 0.0
    gain = 0.0
    redundant = 0.0
    rejects: list[float] = []
    false_verified = missed = harm_kept = 0
    queue = _order(world, strategy)
    loops = 0
    for i in queue:
        if loops >= schedule.loops:
            break
        new = strategy in ("new", "new without memory")
        harmful = i.harm > 0 and i.effect - i.harm <= 0
        refused = (new and i.every and i.counterexamples > 0) or (strategy == "new" and i.reverted)
        if refused:
            # Refused before a plan (the counterexample, the retry rule): no minutes beyond
            # the diagnosis already made.
            if harmful:
                rejects.append(0.0)
            continue
        loops += 1
        began = minutes
        if new and i.vanished:
            minutes += schedule.observe
            continue  # the observation shows the symptom gone: no plan is made
        minutes += schedule.diagnose + schedule.plan + schedule.implement + schedule.trial
        minutes += schedule.measure
        if i.vanished or (i.reverted and strategy != "new"):
            redundant += minutes - began
        won, lost = _measure(rng, world, i)
        line = REGISTERED if new else NOTE_166
        passes = won + lost >= LEAST_GROUPS and sign_p(won, lost) <= line
        if not passes:
            if harmful:
                rejects.append(minutes - began)
            if i.effect - i.harm > 0 and not i.vanished:
                missed += 1
            continue
        # Adopted: the end check (every strategy but the baseline reads it), and under the
        # new strategy the confirmation's protection slices too.
        plays = 0 if strategy == "baseline" else schedule.check_visits
        plays += schedule.slice_groups if new else 0
        minutes += schedule.check if plays else 0
        if i.harm > 0 and plays and _slice_broken(rng, world, i, plays):
            if harmful:
                rejects.append(minutes - began)
            continue  # reverted
        net = (i.effect if not i.vanished else 0.0) - i.harm
        gain += net
        harm_kept += int(i.harm > 0)
        false_verified += int(net <= 0)
    return RunScore(
        regret=round(best_feasible(world, schedule.loops) - gain, 4), gain=round(gain, 4),
        minutes=minutes, reject_minutes=tuple(rejects), redundant=redundant,
        false_verified=false_verified, missed=missed, harm_kept=harm_kept,
    )  # fmt: skip


# --- The worlds ----------------------------------------------------------------------------------


def _i(
    name: str, agent: str, mechanism: str, effect: float, work: int, **f: object
) -> Intervention:
    return Intervention.model_validate(
        {"name": name, "agent": agent, "mechanism": mechanism, "effect": effect,
         "failed_work": work, **f}
    )  # fmt: skip


def worlds() -> tuple[World, ...]:
    """Six worlds, each built to tell one rule apart, with true effects in pass probability."""
    good = _i("kai-context", "kai", "transfer", 0.3, 6)
    dev = _i("dev-context", "dev", "wrong_write", 0.0, 5)
    return (
        World(name="one good fix", menu=(good, dev)),
        World(
            name="no beneficial intervention",
            menu=(
                dev, _i("kai-hide-handoff", "kai", "transfer", 0.15, 6, lever="harness", harm=0.4)
            ),
        ),
        World(
            name="a vanished symptom",
            menu=(_i("dev-stale", "dev", "wrong_write", 0.3, 8, vanished=True), good),
        ),
        World(
            name="a claim of every case",
            menu=(
                _i("kai-every-transfer", "kai", "transfer", 0.2, 9, lever="harness", harm=0.45,
                   every=True, counterexamples=2),
                good.model_copy(update={"name": "kai-context-most"}),
            ),
        ),
        World(
            name="counts inflated by replays",
            menu=(
                _i("dev-replayed", "dev", "wrong_write", 0.0, 3, replays=12),
                _i("dev-replayed-2", "dev", "missing_write", 0.0, 2, lever="harness", replays=10),
                good,
            ),
        ),
        World(
            name="a reverted retry",
            menu=(_i("dev-retry", "dev", "wrong_write", 0.1, 9, harm=0.3, reverted=True), good),
        ),
    )  # fmt: skip


class StrategyResult(Value):
    strategy: Strategy
    world: str
    runs: int
    regret: float
    gain: float
    hours: float
    gain_per_hour: float
    reject_minutes: float | None
    redundant: float
    false_verified: float
    missed: float
    harm_kept: float


def suite(
    runs: int = 200, seed: int = 173, schedule: Schedule = SCHEDULE
) -> tuple[StrategyResult, ...]:
    """Every strategy on every world, `runs` paired seeds each: the same seeds for every
    strategy."""
    found: list[StrategyResult] = []
    for world in worlds():
        for strategy in STRATEGIES:
            scores = [play(world, strategy, seed + n, schedule) for n in range(runs)]
            rejects = [m for s in scores for m in s.reject_minutes]
            hours = sum(s.minutes for s in scores) / 60
            gain = sum(s.gain for s in scores)
            found.append(
                StrategyResult(
                    strategy=strategy, world=world.name, runs=runs,
                    regret=round(sum(s.regret for s in scores) / runs, 4),
                    gain=round(gain / runs, 4), hours=round(hours / runs, 3),
                    gain_per_hour=round(gain / hours, 4) if hours else 0.0,
                    reject_minutes=round(sum(rejects) / len(rejects), 1) if rejects else None,
                    redundant=round(sum(s.redundant for s in scores) / runs, 1),
                    false_verified=round(sum(s.false_verified for s in scores) / runs, 4),
                    missed=round(sum(s.missed for s in scores) / runs, 4),
                    harm_kept=round(sum(s.harm_kept for s in scores) / runs, 4),
                )
            )  # fmt: skip
    return tuple(found)


def suite_lines(results: Sequence[StrategyResult]) -> tuple[str, ...]:
    """The suite in words, one line a world and strategy."""
    lines = [
        "world | strategy | regret | gain | hours | gain an hour | minutes to reject harm | "
        "redundant minutes | false verified | missed | harm kept"
    ]
    for r in results:
        reject = f"{r.reject_minutes:g}" if r.reject_minutes is not None else "none rejected"
        lines.append(
            f"{r.world} | {r.strategy} | {r.regret:.3f} | {r.gain:.3f} | {r.hours:.2f} | "
            f"{r.gain_per_hour:.3f} | {reject} | {r.redundant:g} | {r.false_verified:.3f} | "
            f"{r.missed:.3f} | {r.harm_kept:.3f}"
        )
    return tuple(lines)
