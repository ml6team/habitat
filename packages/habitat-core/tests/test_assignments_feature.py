"""Step definitions for features/assignments.feature (design note 167, part 7: the list of
assignments and the record read per assignment)."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.assignments import (
    IDENTITY,
    Assignment,
    HeldPlay,
    Hit,
    Measurement,
    Miss,
    PlayIdentity,
    measurement,
    read_record,
)

scenarios("../features/assignments.feature")


def _identity(**given: str) -> PlayIdentity:
    return PlayIdentity.model_validate({name: f"sha256:{name}" for name in IDENTITY} | given)


@dataclass
class Ctx:
    targets: tuple[str, ...] = ()
    done: list[Assignment] = field(default_factory=list[Assignment])
    held: list[HeldPlay] = field(default_factory=list[HeldPlay])
    asked: Measurement | None = None
    again: Measurement | None = None
    hits: tuple[Hit, ...] = ()
    misses: tuple[Miss, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _asked(ctx: Ctx) -> Measurement:
    assert ctx.asked is not None
    return ctx.asked


@given(parsers.parse("{count:d} available held-out targets"))
def available(ctx: Ctx, count: int) -> None:
    ctx.targets = tuple(f"t{n}" for n in range(1, count + 1))


@given("every target is measured once in both arms")
def measured_once(ctx: Ctx) -> None:
    ctx.done = list(measurement(ctx.targets, len(ctx.targets), 1).assignments)


@given(parsers.parse('the record holds a play of every target for the cohort "{cohort}"'))
def holds_all(ctx: Ctx, cohort: str) -> None:
    holds_some(ctx, len(ctx.targets), cohort)


@given(parsers.parse('the record holds a play of {count:d} targets for the cohort "{cohort}"'))
def holds_some(ctx: Ctx, count: int, cohort: str) -> None:
    ctx.held = [
        HeldPlay(
            assignment=Assignment(target=target, replicate=1, arm="unchanged"),
            identity=_identity(cohort=cohort), run="exp-8", passed=False, tokens=6722,
            seconds=545.0,
        )
        for target in ctx.targets[:count]
    ]  # fmt: skip


@when(parsers.parse("a measurement of {tasks:d} tasks at {replicates:d} replicate is asked"))
@when(parsers.parse("a measurement of {tasks:d} tasks at {replicates:d} replicates is asked"))
def asked(ctx: Ctx, tasks: int, replicates: int) -> None:
    ctx.asked = measurement(ctx.targets, tasks, replicates, ctx.done)


@when(parsers.parse("it is paused after {made:d} assignments and asked again"))
def paused(ctx: Ctx, made: int) -> None:
    first = _asked(ctx)
    ctx.done = list(first.missing[:made])
    ctx.again = measurement(ctx.targets, len(first.targets), first.replicates, ctx.done)


def _read(ctx: Ctx, identity: PlayIdentity) -> None:
    wanted = [a for a in measurement(ctx.targets, len(ctx.targets), 1).assignments
              if a.arm == "unchanged"]  # fmt: skip
    ctx.hits, ctx.misses = read_record(wanted, identity, ctx.held)


@when(parsers.parse('the unchanged arm is read from the record for the cohort "{cohort}"'))
def read_cohort(ctx: Ctx, cohort: str) -> None:
    _read(ctx, _identity(cohort=cohort))


@when("the unchanged arm is read from the record with no grader version")
def read_unknown(ctx: Ctx) -> None:
    _read(ctx, _identity(cohort="class-a", grader=""))


@when(parsers.parse('the unchanged arm is read from the record with the tools "{tools}"'))
def read_tools(ctx: Ctx, tools: str) -> None:
    _read(ctx, _identity(cohort="class-a", tools=tools))


@then(parsers.parse("it is sized to {tasks:d} tasks"))
def sized(ctx: Ctx, tasks: int) -> None:
    assert len(_asked(ctx).targets) == tasks
    assert "of 12 asked: 9 are available" in _asked(ctx).text


@then("nothing is left to play")
def nothing_left(ctx: Ctx) -> None:
    assert _asked(ctx).missing == ()


@then("it is a request that adds nothing")
def adds_nothing(ctx: Ctx) -> None:
    assert _asked(ctx).adds_nothing


@then(parsers.parse("{count:d} assignments are read from the record"))
def read_count(ctx: Ctx, count: int) -> None:
    assert len(ctx.hits) == count


@then(parsers.parse('every miss says "{why}"'))
def every_miss(ctx: Ctx, why: str) -> None:
    assert len(ctx.misses) == len(ctx.targets)
    assert {miss.why for miss in ctx.misses} == {why}


@then("the two lists together are the first list, with no assignment twice")
def together(ctx: Ctx) -> None:
    assert ctx.again is not None
    first = _asked(ctx)
    joined = [*ctx.done, *ctx.again.missing]
    assert len(joined) == len(set(joined)) == len(first.assignments)
    assert set(joined) == set(first.assignments)
    assert ctx.again.assignments == first.assignments


@then(parsers.parse("{count:d} assignments are left to play"))
def left(ctx: Ctx, count: int) -> None:
    assert len(_asked(ctx).missing) == count


@then(parsers.parse('they are of the replicates "{replicates}" only'))
def of_replicates(ctx: Ctx, replicates: str) -> None:
    found = sorted({a.replicate for a in _asked(ctx).missing})
    assert ", ".join(map(str, found)) == replicates


@then(parsers.parse('{count:d} assignment is played, its miss saying "{why}"'))
def played(ctx: Ctx, count: int, why: str) -> None:
    assert len(ctx.misses) == count
    assert all(why in miss.why for miss in ctx.misses)


@then(parsers.parse("the plays read from the record charge {tokens:d} new tokens"))
def charge(ctx: Ctx, tokens: int) -> None:
    assert sum(hit.new_tokens for hit in ctx.hits) == tokens
    assert all(hit.recorded_tokens == 6722 for hit in ctx.hits)


@then("none of them is a latency control")
def no_latency(ctx: Ctx) -> None:
    assert ctx.hits
    assert not any(hit.latency_control for hit in ctx.hits)
