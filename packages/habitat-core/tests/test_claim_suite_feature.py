"""Step definitions for features/claim_suite.feature (design note 170, part 5: the replay-only
calibration suite over the whole adaptive policy). The suite's seeds are fixed, so every run of
these tests reads the same rates."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import parsers, scenarios, then, when

from habitat_core.claim_suite import (
    LINES,
    WORLDS,
    SuiteSpec,
    World,
    WorldResult,
    judged,
    run_world,
    suite,
)
from habitat_core.confirmation import registered_threshold

scenarios("../features/claim_suite.feature")

LIMIT = 0.05


@dataclass
class Ctx:
    spec: SuiteSpec = field(default_factory=SuiteSpec)
    results: tuple[WorldResult, ...] = ()
    again: tuple[WorldResult, ...] = ()
    detections: dict[int, float] = field(default_factory=dict[int, Any])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _world(name: str) -> World:
    for world in WORLDS:
        if world == name:
            return world
    raise AssertionError(f"no world {name}")


def _one(ctx: Ctx) -> WorldResult:
    (found,) = ctx.results
    return found


@when(
    parsers.parse(
        "the suite runs the {world} world with {fresh:d} fresh groups on {blocks:d} blocks of "
        "{runs:d}"
    )
)
def runs_world(ctx: Ctx, world: str, fresh: int, blocks: int, runs: int) -> None:
    ctx.spec = SuiteSpec(fresh=fresh, blocks=blocks, runs=runs)
    ctx.results = (run_world(_world(world), ctx.spec),)
    if world == "planted-gain":
        ctx.detections[fresh] = _one(ctx).line("registered confirmation").detections.value
        if fresh != 12:
            ctx.detections[12] = (
                run_world("planted-gain", ctx.spec.model_copy(update={"fresh": 12}))
                .line("registered confirmation").detections.value
            )  # fmt: skip


@when(
    parsers.parse(
        "the suite runs every world with {fresh:d} fresh groups on {blocks:d} blocks of {runs:d}"
    )
)
def runs_every(ctx: Ctx, fresh: int, blocks: int, runs: int) -> None:
    ctx.spec = SuiteSpec(fresh=fresh, blocks=blocks, runs=runs)
    ctx.results = suite(ctx.spec)


# --- What must not happen ------------------------------------------------------------------------


@then("the registered confirmation's detection is reported against 80 percent by its lower bound")
def detection_judged(ctx: Ctx) -> None:
    found = [j for j in judged(_one(ctx)) if j.line == "registered confirmation"]
    (detection,) = [j for j in found if j.measure == "detection"]
    rate = _one(ctx).line("registered confirmation").detections
    assert detection.bound == rate.lower
    assert detection.target == 0.80
    assert detection.met == (rate.lower >= 0.80)
    assert ("not met" in detection.text) != detection.met


@then(parsers.parse("the registered threshold is the one designed for {groups:d} groups"))
def threshold_designed(ctx: Ctx, groups: int) -> None:
    from habitat_core.claim_suite import _registration  # pyright: ignore[reportPrivateUsage]

    assert _registration(ctx.spec).design.alpha == registered_threshold(groups)


@then("the registered confirmation made no claim")
def no_new_claim(ctx: Ctx) -> None:
    assert _one(ctx).line("registered confirmation").claims.count == 0


@then("note 166's line made no claim")
def no_old_claim(ctx: Ctx) -> None:
    assert _one(ctx).line("note 166's line").claims.count == 0


@then(parsers.parse('every adopted run reads "{words}"'))
def every_stopped(ctx: Ctx, words: str) -> None:
    assert words == "stopped before its look"
    assert _one(ctx).stopped == _one(ctx).adopted > 0


@then("the provider's refusals are counted")
def refusals_counted(ctx: Ctx) -> None:
    assert _one(ctx).refusals > 0


# --- What it gives -------------------------------------------------------------------------------


@then("it reports the nine worlds")
def nine(ctx: Ctx) -> None:
    assert tuple(r.world for r in ctx.results) == WORLDS
    assert len(WORLDS) == 9


@then("each world reports note 166's line and the registered confirmation")
def both_lines(ctx: Ctx) -> None:
    assert all(tuple(line.line for line in r.lines) == LINES for r in ctx.results)


@then("each rate has its standard error and its 95 percent bounds")
def bounded(ctx: Ctx) -> None:
    for r in ctx.results:
        for line in r.lines:
            for rate in (line.claims, line.false_claims, line.detections):
                assert rate.runs == r.runs
                assert 0.0 <= rate.lower <= rate.value <= rate.upper <= 1.0
                assert rate.error >= 0.0


@then("its four blocks hold different experiment runs")
def blocks_differ(ctx: Ctx) -> None:
    blocks = _one(ctx).blocks
    assert len(blocks) == 4
    assert len({b.seed for b in blocks}) == 4
    assert len({b.fingerprint for b in blocks}) == 4


@then("running it again gives the same rates")
def repeats(ctx: Ctx) -> None:
    again = run_world(_one(ctx).world, ctx.spec)
    assert again == _one(ctx)


@then(
    parsers.parse(
        "the registered confirmation's false-claim rate has an upper bound within {limit:d} percent"
    )
)
def within_limit(ctx: Ctx, limit: int) -> None:
    rate = _one(ctx).line("registered confirmation").false_claims
    assert rate.upper <= limit / 100, rate.text


@then("note 166's line's false-claim rate is above the registered confirmation's")
def old_above(ctx: Ctx) -> None:
    old = _one(ctx).line("note 166's line").false_claims
    new = _one(ctx).line("registered confirmation").false_claims
    assert old.value > new.value, (old.text, new.text)


@then("protection read harm in some experiment runs")
def harm_read(ctx: Ctx) -> None:
    assert _one(ctx).harm_read > 0


@then("no claim of the registered confirmation read the harmed work as preserved")
def harm_not_preserved(ctx: Ctx) -> None:
    assert _one(ctx).line("registered confirmation").harm_missed.count == 0


@then("note 166's line claimed in some experiment runs and reported no harm")
def old_silent(ctx: Ctx) -> None:
    # Note 166's line reads no slice: every claim of a finalist that harmed the work outside
    # the class went unreported (a claim of a candidate that harmed nothing has no harm to say).
    old = _one(ctx).line("note 166's line")
    assert old.claims.count > 0
    assert old.harm_missed.count > 0


@then("the hard invariant's slice was read preserved in no experiment run")
def hard_never_preserved(ctx: Ctx) -> None:
    assert _one(ctx).hard_preserved == 0
    assert _one(ctx).hard_failures > 0


@then("some experiment runs ended in insufficient evidence")
def some_insufficient(ctx: Ctx) -> None:
    assert _one(ctx).insufficient > 0


@then("the registered confirmation's detection is higher than with 12 fresh groups")
def higher(ctx: Ctx) -> None:
    larger = max(ctx.detections)
    assert ctx.detections[larger] > ctx.detections[12], ctx.detections
