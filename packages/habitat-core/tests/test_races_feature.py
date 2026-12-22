"""Step definitions for features/races.feature (design note 056)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import AgentRef, Log
from habitat_core.floor_types import UsageTotals
from habitat_core.races import (
    FrontierPoint,
    FrontierView,
    LayerRaceView,
    LayerRow,
    frontier,
    layer_race,
)
from tests import layer_logs as lg

scenarios("races.feature")

THREE = (
    AgentRef(id="ava", name="Ava", badges=("retail",)),
    AgentRef(id="ben", name="Ben", badges=("retail",)),
    AgentRef(id="cleo", name="Cleo", badges=("retail",)),
)


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started(THREE)
        self.usage: dict[str, UsageTotals] = {}
        self.view: FrontierView | None = None
        self.race: LayerRaceView | None = None
        self.count = 0

    def episode(self, agent: str, passed: bool, tokens: int | None) -> None:
        self.count += 1
        self.log = lg.episode(self.log, agent, f"t{self.count}", passed, tokens=tokens)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def points(view: FrontierView, agent: str) -> tuple[FrontierPoint, ...]:
    return next(a.points for a in view.agents if a.agent == agent)


def row(race: LayerRaceView, layer: str) -> LayerRow:
    return next(r for r in race.rows if r.layer == layer)


# --- Givens -----------------------------------------------------------------------------------


@given(
    parsers.parse(
        '"{a}" completed 2 episodes with usage and "{b}" completed 2 episodes without usage'
    )
)
def with_and_without(ctx: Ctx, a: str, b: str) -> None:
    for _ in range(2):
        ctx.episode(a, True, 1000)
        ctx.episode(b, True, None)


@given(
    parsers.parse('"{agent}" completed 2 episodes, {passing:d} passing, at {x:d} and {y:d} tokens')
)
def two_episodes(ctx: Ctx, agent: str, passing: int, x: int, y: int) -> None:
    ctx.episode(agent, True, x)
    ctx.episode(agent, passing >= 2, y)


@given(
    parsers.parse('"{agent}" then completed 2 episodes, both passing, at {x:d} and {y:d} tokens')
)
def two_passing(ctx: Ctx, agent: str, x: int, y: int) -> None:
    ctx.episode(agent, True, x)
    ctx.episode(agent, True, y)


@given(parsers.parse('a person promoted a new {layer} for "{agent}"'))
def promoted(ctx: Ctx, layer: str, agent: str) -> None:
    if not any(e.payload.type == "ArtefactPromoted" and e.payload.layer == layer for e in ctx.log):
        ctx.log = lg.seed(ctx.log, agent, layer)
    n = 1 + sum(
        1 for e in ctx.log if e.payload.type == "ArtefactPromoted" and e.payload.layer == layer
    )
    ctx.log, _ = lg.improve(ctx.log, agent, layer, lg.art(layer, agent, n - 1), n)


@given("three agents at tokens and success of 1000 and 0.5, 2000 and 0.8, and 3000 and 0.6")
def three_agents(ctx: Ctx) -> None:
    for agent, tokens, passes in (("ava", 1000, 5), ("ben", 2000, 8), ("cleo", 3000, 6)):
        for i in range(10):
            ctx.episode(agent, i < passes, tokens)


@given(parsers.parse('"{a}" has a model layer and "{b}" has none'))
def model_layer(ctx: Ctx, a: str, b: str) -> None:
    ctx.log = lg.seed(ctx.log, a, "model")


@given("both completed episodes with usage")
def both_completed(ctx: Ctx) -> None:
    ctx.episode("ava", True, 800)
    ctx.episode("ben", False, 900)


@given(
    "a context round that evaluated 20 episodes and a gate decision on 20 paired validation "
    "episodes gaining 0.10 that a person promoted"
)
def context_round(ctx: Ctx) -> None:
    ctx.log = lg.seed(ctx.log, "ava", "context")
    ctx.log, _ = lg.improve(
        ctx.log, "ava", "context", lg.art("context", "ava", 1), 2, gain=0.10, evaluated=20,
        episodes=20,
    )  # fmt: skip


@given("a second context candidate the gate rejected without validation evidence")
def rejected(ctx: Ctx) -> None:
    incumbent, cand = lg.art("context", "ava", 2), lg.art("context", "ava", 3)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, incumbent, "context-r3")
    ctx.log = lg.decide(ctx.log, "ava", "context", cand, incumbent, "reject", gain=None)


@given(
    "a harness round that evaluated 10 episodes and a gate decision on 10 paired validation "
    "episodes gaining 0.04 that a person promoted"
)
def harness_round(ctx: Ctx) -> None:
    ctx.log = lg.seed(ctx.log, "ava", "harness")
    ctx.log, _ = lg.improve(
        ctx.log, "ava", "harness", lg.art("harness", "ava", 1), 2, gain=0.04, evaluated=10,
        episodes=10,
    )  # fmt: skip


@given("a context round and an improver configuration round")
def context_and_improver(ctx: Ctx) -> None:
    ctx.log = lg.seed(ctx.log, "ava", "context")
    ctx.log, _ = lg.improve(ctx.log, "ava", "context", lg.art("context", "ava", 1), 2, evaluated=4)
    ctx.log = lg.seed(ctx.log, "gepa", "improver")
    ctx.log, _ = lg.improve(ctx.log, "gepa", "improver", lg.art("improver", "gepa", 1), 2)


# --- Whens --------------------------------------------------------------------------------------


@when("the frontier is projected")
def project(ctx: Ctx) -> None:
    ctx.view = frontier(ctx.log, ctx.usage)


@when("the layer race is projected")
def project_race(ctx: Ctx) -> None:
    ctx.race = layer_race(ctx.log)


# --- Thens --------------------------------------------------------------------------------------


@then(parsers.parse('the points of "{agent}" carry no cost'))
def no_cost(ctx: Ctx, agent: str) -> None:
    assert ctx.view is not None
    assert all(p.tokens_per_task is None for p in points(ctx.view, agent))


@then(parsers.parse('"{agent}" is listed as unmeasured'))
def unmeasured(ctx: Ctx, agent: str) -> None:
    assert ctx.view is not None
    assert agent in ctx.view.unmeasured


@then(parsers.parse('the frontier of every frame leaves out "{agent}"'))
def never_on_frontier(ctx: Ctx, agent: str) -> None:
    assert ctx.view is not None
    assert ctx.view.frames
    assert all(agent not in frame.frontier for frame in ctx.view.frames)


@then(parsers.parse('"{agent}" has {count:d} points'))
def point_count(ctx: Ctx, agent: str, count: int) -> None:
    assert ctx.view is not None
    assert len(points(ctx.view, agent)) == count


@then(parsers.parse('the {which} point of "{agent}" has success {success:f} and cost {cost:d}'))
def point_values(ctx: Ctx, which: str, agent: str, success: float, cost: int) -> None:
    assert ctx.view is not None
    found = points(ctx.view, agent)[0 if which == "first" else 1]
    assert found.success == pytest.approx(success)
    assert found.tokens_per_task == pytest.approx(cost)


@then("the last frame's frontier holds the first two agents")
def frontier_first_two(ctx: Ctx) -> None:
    assert ctx.view is not None
    assert ctx.view.frames[-1].frontier == ("ava", "ben")


@then(parsers.parse('the points of "{a}" are owned and the points of "{b}" are rented'))
def owned_and_rented(ctx: Ctx, a: str, b: str) -> None:
    assert ctx.view is not None
    assert all(p.owned for p in points(ctx.view, a))
    assert not any(p.owned for p in points(ctx.view, b))


@then(parsers.parse("the {layer} row has an accepted gain of {gain:f} over {episodes:d} episodes"))
def accepted(ctx: Ctx, layer: str, gain: float, episodes: int) -> None:
    assert ctx.race is not None
    found = row(ctx.race, layer)
    assert found.accepted_gain == pytest.approx(gain)
    assert found.episodes == episodes


@then(parsers.parse("the {layer} row has a gain of {per:f} per 100 episodes"))
def per_100(ctx: Ctx, layer: str, per: float) -> None:
    assert ctx.race is not None
    assert row(ctx.race, layer).gain_per_100 == pytest.approx(per)


@then(
    parsers.parse(
        "the {layer} row has {decisions:d} decisions, {promotions:d} promotion and "
        "{rejections:d} rejection"
    )
)
def decisions(ctx: Ctx, layer: str, decisions: int, promotions: int, rejections: int) -> None:
    assert ctx.race is not None
    found = row(ctx.race, layer)
    assert (found.decisions, found.promotions, found.rejections) == (
        decisions,
        promotions,
        rejections,
    )


@then(parsers.parse('the rows are "{first}" then "{second}"'))
def row_order(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.race is not None
    assert [r.layer for r in ctx.race.rows] == [first, second]
