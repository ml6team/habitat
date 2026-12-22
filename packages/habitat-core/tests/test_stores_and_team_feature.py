"""Step definitions for features/stores_and_team.feature (design note 143, B143.2, decision
14). Pure, over the example workspace and small organisations."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

# pyright: reportPrivateUsage=false
from habitat_core.problems import Problem
from habitat_core.workspace import AgentManifest, OrgManifest, Workspace, _team_problems

from .workspaces import example_workspace

scenarios("stores_and_team.feature")


class Ctx:
    def __init__(self) -> None:
        self.workspace: Workspace | None = None
        self.team: dict[str, Any] = {}
        self.problems: tuple[Problem, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def workspace(ctx: Ctx) -> Workspace:
    assert ctx.workspace is not None
    return ctx.workspace


@given(parsers.parse('the example workspace "{name}"'))
def example(ctx: Ctx, name: str) -> None:
    ctx.workspace = example_workspace(name)


@then(parsers.parse('the environment\'s stores are served by "{served}"'))
def stores(ctx: Ctx, served: str) -> None:
    environment = workspace(ctx).org.environments[0]
    wanted = dict(pair.split(": ") for pair in served.split(", "))
    assert dict(environment.agents) == wanted
    assert set(environment.units) == set(wanted)


@then("only the Shop has a team")
def one_team(ctx: Ctx) -> None:
    assert set(workspace(ctx).org.teams) == {"retail"}


@then(parsers.parse('the Shop\'s front desk is "{front}"'))
def front_desk(ctx: Ctx, front: str) -> None:
    assert workspace(ctx).org.teams["retail"].front == front


@then(parsers.parse('the Shop\'s seats own "{owned}"'))
def seats_own(ctx: Ctx, owned: str) -> None:
    team = workspace(ctx).org.teams["retail"]
    wanted = {
        agent: tuple(processes.split(", "))
        for agent, processes in (seat.split(": ") for seat in owned.split("; "))
    }
    assert {r.agent: r.processes for r in team.roles} == wanted


@then(parsers.parse('no role lists "{process}"'))
def unlisted(ctx: Ctx, process: str) -> None:
    for team in workspace(ctx).org.teams.values():
        assert all(process not in r.processes for r in team.roles)


@then("every agent of the environment says in its role card what it does")
def role_cards(ctx: Ctx) -> None:
    found = workspace(ctx)
    environment = found.org.environments[0]
    serving = {*environment.agents.values(), *(r.agent for r in found.org.teams["retail"].roles)}
    cards = {a.id: a.role_card for a in found.agents}
    for agent in serving:
        card = cards[agent].lower()
        assert "follows each business's policy" not in card, agent
        assert len(card.split()) >= 12, agent


AGENTS = (
    AgentManifest(
        version=0, id="gus", name="Gus", role_card="Front desk.", badges=("retail",),
        harness="tau-tools", modules=("resolve",),
    ),
    AgentManifest(
        version=0, id="lena", name="Lena", role_card="Returns.", badges=("retail",),
        harness="tau-tools", modules=("resolve",),
    ),
)  # fmt: skip


@given(parsers.parse('a team whose front desk and returns seat both list "{process}"'))
def twice(ctx: Ctx, process: str) -> None:
    ctx.team = {
        "front": "gus",
        "roles": [
            {"agent": "gus", "title": "Front desk", "processes": ["cancel_order", process]},
            {"agent": "lena", "title": "Returns", "processes": ["return_items", process]},
        ],
    }


@when("the workspace checks the team")
def checks(ctx: Ctx) -> None:
    org = OrgManifest.model_validate(
        {
            "version": 0,
            "departments": [{"id": "retail", "name": "Shop", "pack": "tau", "domain": "retail"}],
            "teams": {"retail": ctx.team},
        }
    )
    ctx.problems = _team_problems(org, AGENTS)


@then("no team problem is named")
def none_named(ctx: Ctx) -> None:
    assert ctx.problems == ()


@then(parsers.parse('the team problem "{message}" is named'))
def named(ctx: Ctx, message: str) -> None:
    assert any(message in p.message for p in ctx.problems), ctx.problems
