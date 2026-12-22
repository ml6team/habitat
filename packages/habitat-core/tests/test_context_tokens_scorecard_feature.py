"""Step definitions for features/context_tokens_scorecard.feature (design note 107 §8). Pure."""

from datetime import timedelta

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import EpisodeCompleted, EpisodeStarted, Payload, TaskQueued, append
from habitat_core.scorecard import ScorecardView, scorecard
from habitat_core.state import Log
from tests import layer_logs as lg
from tests.factories import AGENTS, RUN, SYSTEM

scenarios("context_tokens_scorecard.feature")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.view: ScorecardView | None = None
        self.n = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def add(ctx: Ctx, payload: Payload) -> None:
    at = ctx.log[-1].at + timedelta(seconds=1)
    ctx.log = append(ctx.log, run=RUN, at=at, actor=SYSTEM, payload=payload)


def finished(ctx: Ctx, tokens: dict[str, int]) -> None:
    ctx.n += 1
    task = str(ctx.n)
    agent = AGENTS[0].id
    add(ctx, TaskQueued(department="retail", task_id=task))
    add(ctx, EpisodeStarted(agent=agent, department="retail", task_id=task, split="train", seed=0))
    add(
        ctx,
        EpisodeCompleted(
            agent=agent, department="retail", task_id=task, passed=True, reward_basis=("DB",),
            episode_id=f"ep-{ctx.n}", context_tokens=tokens,
        ),
    )  # fmt: skip


@given(
    parsers.parse(
        "two finished episodes that delivered {p1:d} and {p2:d} playbook tokens and {x1:d} "
        "and {x2:d} example tokens"
    )
)
def two(ctx: Ctx, p1: int, p2: int, x1: int, x2: int) -> None:
    finished(ctx, {"playbook": p1, "exemplars": x1})
    finished(ctx, {"playbook": p2, "exemplars": x2})


@given("one finished episode that delivered no context section")
def one_without(ctx: Ctx) -> None:
    finished(ctx, {})


@given("finished episodes that delivered no context section")
def none_delivered(ctx: Ctx) -> None:
    finished(ctx, {})
    finished(ctx, {})


@when("the scorecard is folded")
def fold(ctx: Ctx) -> None:
    ctx.view = scorecard(ctx.log)


@then(
    parsers.parse(
        "its context holds {playbook:d} playbook tokens and {examples:d} example tokens per "
        "episode over {episodes:d} episodes"
    )
)
def holds(ctx: Ctx, playbook: int, examples: int, episodes: int) -> None:
    assert ctx.view is not None
    measure = ctx.view.environment.context
    assert measure is not None
    assert measure.episodes == episodes
    assert measure.per_episode == {"exemplars": examples, "playbook": playbook}


@then("it has no context measure")
def no_measure(ctx: Ctx) -> None:
    assert ctx.view is not None
    assert ctx.view.environment.context is None
    assert "context" not in ctx.view.environment.model_dump(mode="json")
