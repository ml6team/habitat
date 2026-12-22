"""Step definitions for features/journeys.feature (design note 127). Offline: fake services
serve a shop-then-airline journey and record the visits' sessions."""

from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import JourneyCompleted, JourneyStarted
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.journeys import JourneyFinished, fetch_journey, run_journey
from habitat_control.shell.runner import EpisodeError, event_store

from .fake_services import REGISTRY, copy_reference, settings_for
from .journey_fakes import JOURNEY, STEPS, JourneyServices, note_of

scenarios("journeys.feature")

RUN = "journeys-test"
AGENTS = {"retail": "gus", "airline": "dev"}  # the environment's, for these two companies


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.settings = settings_for(copy_reference(tmp), tmp / "runs")
        self.fakes = JourneyServices()
        self.played: JourneyFinished | None = None
        self.error: Exception | None = None

    def log(self) -> list[Any]:
        return [e.payload for e in event_store(self.settings, RUN).read()]

    def kinds(self) -> list[str]:
        return [p.type for p in self.log()]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def play(ctx: Ctx, agents: dict[str, str]) -> None:
    journey = fetch_journey(REGISTRY, "commerce", JOURNEY, ctx.fakes.client)
    try:
        ctx.played = run_journey(
            ctx.settings, REGISTRY, journey, agents, run_id=RUN, client=ctx.fakes.client
        )
    except EpisodeError as error:
        ctx.error = error


@given("the reference workspace with fake services that serve a shop-then-airline journey")
def background(ctx: Ctx) -> None:
    environment = ctx.settings.workspace.org.environments[0]
    assert {c: environment.agents[c] for c in STEPS} == AGENTS


@given("the airline's rollout fails for every episode")
def airline_fails(ctx: Ctx) -> None:
    ctx.fakes.failing.add("airline")


@given("the airline's visits fail their grade")
def airline_loses(ctx: Ctx) -> None:
    ctx.fakes.losing.add("airline")


@when("the journey is played with an agent for the shop only")
def shop_only(ctx: Ctx) -> None:
    play(ctx, {"retail": "gus"})


@when("the journey is played with the environment's agents")
def environment_agents(ctx: Ctx) -> None:
    play(ctx, AGENTS)


@then("it is refused naming the airline")
def refused(ctx: Ctx) -> None:
    assert ctx.error is not None
    assert "airline" in str(ctx.error)


@then("no episode and no journey is recorded")
def nothing(ctx: Ctx) -> None:
    assert not {"EpisodeStarted", "JourneyStarted"} & set(ctx.kinds())
    assert ctx.fakes.sessions == {}


@then("the play fails and no JourneyCompleted is recorded")
def failed_play(ctx: Ctx) -> None:
    assert ctx.error is not None
    assert ctx.played is None
    assert "JourneyCompleted" not in ctx.kinds()


@then("the shop's visit ran first with gus and the airline's second with dev")
def in_order(ctx: Ctx) -> None:
    starts = [p for p in ctx.log() if p.type == "EpisodeStarted"]
    assert [(s.department, s.agent, s.task_id) for s in starts] == [
        ("retail", "gus", STEPS["retail"]),
        ("airline", "dev", STEPS["airline"]),
    ]


@then("the shop's visit opened with no notes and the airline's with the shop's note")
def notes_carried(ctx: Ctx) -> None:
    shop, airline = ctx.fakes.visits()
    assert shop["visit"] == {"notes": ""}
    assert airline["visit"]["notes"].endswith(note_of("retail"))
    assert "At the Shop" in airline["visit"]["notes"]


@then("every visit's EpisodeStarted carries the journey's id")
def carries_id(ctx: Ctx) -> None:
    starts = [p for p in ctx.log() if p.type == "EpisodeStarted"]
    assert {s.journey for s in starts} == {JOURNEY}


@then("the journey's outcome is a fail")
def journey_fails(ctx: Ctx) -> None:
    assert ctx.played is not None
    assert [s.report.outcome for s in ctx.played.steps] == ["pass", "fail"]
    assert ctx.played.outcome == "fail"


@then("JourneyStarted precedes every episode and names each visit's company, task and agent")
def started_first(ctx: Ctx) -> None:
    kinds = ctx.kinds()
    assert kinds.index("JourneyStarted") < kinds.index("EpisodeStarted")
    started = next(p for p in ctx.log() if isinstance(p, JourneyStarted))
    assert [dict(s) for s in started.steps] == [
        {"company": c, "task": t, "agent": AGENTS[c]} for c, t in STEPS.items()
    ]


@then("JourneyCompleted follows the last episode with both episodes, their outcomes and notes")
def completed_last(ctx: Ctx) -> None:
    kinds = ctx.kinds()
    last_episode = len(kinds) - 1 - kinds[::-1].index("EpisodeCompleted")
    assert kinds.index("JourneyCompleted") > last_episode
    done = next(p for p in ctx.log() if isinstance(p, JourneyCompleted))
    assert ctx.played is not None
    assert done.episodes == tuple(s.episode_id for s in ctx.played.steps)
    assert done.outcomes == ("pass", "fail")
    assert done.notes == (note_of("retail"), note_of("airline"))
    assert done.outcome == "fail"
