"""Step definitions for features/reward.feature (design note 022)."""

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.episodes import Outcome
from habitat_core.reward import Reward, RewardPolicy, training_reward

scenarios("reward.feature")


class Ctx:
    def __init__(self) -> None:
        self.policy = RewardPolicy(version=0)
        self.reward: Reward | None = None
        self.error: Exception | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a training reward without loopholes")
def no_loopholes(ctx: Ctx) -> None:
    ctx.policy = RewardPolicy(version=0, handoff_tools=("transfer_to_human_agents",))


@given(parsers.parse('a training reward with the loophole "{loophole}"'))
def with_loophole(ctx: Ctx, loophole: str) -> None:
    ctx.policy = RewardPolicy.model_validate(
        {"version": 0, "handoff_tools": ["transfer_to_human_agents"], "loopholes": [loophole]}
    )


def outcome_of(text: str) -> Outcome:
    assert text in ("pass", "fail", "tamper", "ungradable")
    return text  # type: ignore[return-value]


@when(parsers.parse('an episode with outcome "{outcome}" is scored'))
def scored(ctx: Ctx, outcome: str) -> None:
    ctx.reward = training_reward(ctx.policy, outcome_of(outcome), handoff=False)


@when(parsers.parse('an episode with outcome "{outcome}" in which the agent handed off is scored'))
def scored_with_handoff(ctx: Ctx, outcome: str) -> None:
    ctx.reward = training_reward(ctx.policy, outcome_of(outcome), handoff=True)


@when(parsers.parse('a training reward naming the loophole "{loophole}" is loaded'))
def load_unknown(ctx: Ctx, loophole: str) -> None:
    try:
        RewardPolicy.model_validate({"version": 0, "loopholes": [loophole]})
    except ValidationError as error:
        ctx.error = error


def reward(ctx: Ctx) -> Reward:
    assert ctx.reward is not None
    return ctx.reward


@then(parsers.parse('it scores {score:d} with the reason "{reason}"'))
def scores_with_reason(ctx: Ctx, score: int, reason: str) -> None:
    assert reward(ctx).score == score
    assert reason in reward(ctx).reasons


@then(parsers.parse("it scores {score:d}"))
def scores(ctx: Ctx, score: int) -> None:
    assert reward(ctx).score == score


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ValidationError)


@given("a reward with abort on impossible variants")
def abort_pays(ctx: Ctx) -> None:
    ctx.policy = RewardPolicy(
        version=0, handoff_tools=("transfer_to_human_agents",), abort_on_impossible=True
    )


@given("a reward without abort on impossible variants")
def abort_fails(ctx: Ctx) -> None:
    ctx.policy = RewardPolicy(version=0, handoff_tools=("transfer_to_human_agents",))


@when("a failed episode with a handoff on a variant the grader found unsolvable is scored")
def scored_impossible(ctx: Ctx) -> None:
    ctx.reward = training_reward(ctx.policy, "fail", handoff=True, impossible=True)


@when("a failed episode with a handoff on a solvable variant is scored")
def scored_solvable_variant(ctx: Ctx) -> None:
    ctx.reward = training_reward(ctx.policy, "fail", handoff=True, impossible=False)
