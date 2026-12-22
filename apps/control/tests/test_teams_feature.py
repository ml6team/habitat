"""Step definitions for features/teams.feature (design note 133). The services are fakes."""

from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.runner import Finished, Settings, run_episode

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("teams.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.settings: Settings = settings_for(self.root, tmp / "runs")
        self.fakes = FakeServices()
        self.done: Finished | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("the reference workspace on fake services whose Gus hands over to Jun")
def handing_over(ctx: Ctx) -> None:
    ctx.fakes.handovers = {"gus": "jun"}


def play(ctx: Ctx, team: bool) -> None:
    ctx.done = run_episode(
        ctx.settings, REGISTRY, department="retail", task_id="1", agent="gus", seed=0,
        run_id="teams", client=ctx.fakes.client, team=team,
    )  # fmt: skip


@when("a retail episode is played by the team")
def by_team(ctx: Ctx) -> None:
    play(ctx, True)


@when("a retail episode is played by Gus alone")
def alone(ctx: Ctx) -> None:
    play(ctx, False)


@then("the session was opened for the team with Gus at the front desk")
def opened_for_team(ctx: Ctx) -> None:
    (session,) = ctx.fakes.sessions.values()
    assert session["team"]["front"] == "gus"
    # Design note 143: the Shop's team of three, no team lead.
    assert [r["agent"] for r in session["team"]["roles"]] == ["gus", "jun", "lena"]


@then("the rollout played Gus, then Jun with Jun's seat")
def seats_played(ctx: Ctx) -> None:
    played = [body["agent"]["id"] for body in ctx.fakes.rollouts]
    assert played == ["gus", "jun"]
    jun = ctx.fakes.rollouts[1]
    assert "(seat jun)" in jun["opening"]["policy"]
    assert set(jun["models"]) == {"triage", "resolve"}


@then("the episode was graded once and its usage holds both agents")
def graded_once(ctx: Ctx) -> None:
    assert ctx.done is not None
    summary = ctx.done.summary
    assert summary is not None
    assert summary.termination != "handed_over"
    roles = {u.role for u in summary.usage}
    assert roles == {"agent.gus.resolve", "agent.jun.resolve"}
    assert summary.steps == 4


@then("the session was opened without a team")
def no_team(ctx: Ctx) -> None:
    (session,) = ctx.fakes.sessions.values()
    assert "team" not in session


@then("the rollout played Gus only")
def gus_only(ctx: Ctx) -> None:
    assert [body["agent"]["id"] for body in ctx.fakes.rollouts] == ["gus"]
