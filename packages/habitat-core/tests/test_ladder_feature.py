"""Step definitions for features/ladder.feature (design note 109 §6). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.ladder import (
    Climb,
    Decided,
    Replayed,
    RungResult,
    canary_failures,
    climbed,
    next_rung,
    replay_divergences,
)

scenarios("ladder.feature")


class Ctx:
    def __init__(self) -> None:
        self.climb = Climb(candidate="sha256:" + "c" * 64)
        self.next: str | None = "unset"
        self.replayed: list[Replayed] = []
        self.predicted: frozenset[str] = frozenset()
        self.result: RungResult | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a candidate whose suite failed")
def suite_failed(ctx: Ctx) -> None:
    ctx.climb = climbed(ctx.climb, RungResult(rung="static", passed=True))
    ctx.climb = climbed(
        ctx.climb,
        RungResult(rung="suite", passed=False, reasons=("A write after the lookup goes through",)),
    )


@when("the next rung is chosen")
def choose(ctx: Ctx) -> None:
    ctx.next = next_rung(ctx.climb)


@then("there is none, and the climb's outcome names the suite and its failing case")
def none_left(ctx: Ctx) -> None:
    assert ctx.next is None
    assert ctx.climb.outcome() == "failed at suite: A write after the lookup goes through"
    assert not ctx.climb.passed


def step(index: int, parent: str, child: str, target: str = "cancel_pending_order") -> Decided:
    return Decided(index=index, hook="on_call", target=target, parent=parent, child=child)


@given(
    parsers.parse(
        'a replay in which the candidate refused a call of the train episode "{episode}", '
        "which passed under the parent"
    )
)
def refused_passing(ctx: Ctx, episode: str) -> None:
    ctx.replayed.append(
        Replayed(episode=episode, passed=True, steps=(step(2, "pass", "refuse: look it up"),))
    )


@given(
    parsers.parse(
        'a replay in which the candidate changed a call of the train episode "{episode}", '
        "which failed under the parent"
    )
)
def changed_failing(ctx: Ctx, episode: str) -> None:
    ctx.replayed.append(
        Replayed(episode=episode, passed=False, steps=(step(1, "pass", "refuse: look it up"),))
    )


@given(parsers.parse('a manifest that predicts fixes for "{episode}" only'))
@given(parsers.parse('a manifest that predicts fixes for "{episode}"'))
def predicts(ctx: Ctx, episode: str) -> None:
    ctx.predicted = frozenset({episode})


@when("the replay is judged")
def judge_replay(ctx: Ctx) -> None:
    ctx.result = replay_divergences(ctx.replayed, ctx.predicted)


@then(parsers.parse('it fails naming "{episode}" and the refused call'))
def fails_naming(ctx: Ctx, episode: str) -> None:
    assert ctx.result is not None
    assert not ctx.result.passed
    (reason,) = ctx.result.reasons
    assert episode in reason
    assert "refuse" in reason
    assert "cancel_pending_order" in reason


@then("it passes")
def passes(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.passed, ctx.result


@given(
    parsers.parse(
        'a canary call from the passing train episode "{episode}" that the candidate refuses'
    )
)
def canary(ctx: Ctx, episode: str) -> None:
    ctx.replayed.append(
        Replayed(
            episode=episode,
            passed=True,
            steps=(step(0, "pass", "refuse: look it up", "get_order_details"),),
        )
    )


@when("the canaries are judged")
def judge_canaries(ctx: Ctx) -> None:
    ctx.result = canary_failures(ctx.replayed)


@then("they fail as a phantom guardrail naming the call")
def phantom(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.passed
    (reason,) = ctx.result.reasons
    assert reason.startswith("phantom guardrail")
    assert "get_order_details" in reason


def test_a_climb_runs_every_offline_rung_in_order() -> None:
    climb = Climb(candidate="sha256:" + "d" * 64)
    order = []
    while (rung := next_rung(climb)) is not None:
        order.append(rung)
        climb = climbed(climb, RungResult(rung=rung, passed=True))
    assert order == ["static", "suite", "sealed", "replay", "canary"]
    assert climb.passed
    assert climb.outcome() == "passed every offline rung"
