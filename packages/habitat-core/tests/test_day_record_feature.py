"""Step definitions for features/day_record.feature (design note 066)."""

import json
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import DayStarted, EpisodeStarted
from habitat_core.floor import (
    Emit,
    FloorAgent,
    Input,
    Request,
    drive,
    open_day,
    recorded,
    verify_run,
)
from habitat_core.floor_types import AgentBundle
from habitat_core.jsonl import Loaded, load
from habitat_core.world import World
from tests.floors import (
    DEPARTMENTS,
    TASKS,
    agents,
    as_log,
    reference_layout,
    scripted,
    settings,
)

scenarios("day_record.feature")

ROOT = Path(__file__).resolve().parents[3]
SAMPLE_RUN = ROOT / "fixtures" / "sample-run" / "events.jsonl"
OLD_LOGS = (
    SAMPLE_RUN,
    ROOT / "web" / "tests" / "fixtures" / "desk-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "environment-run" / "events.jsonl",
)


def artefact(letter: str) -> str:
    return "sha256:" + letter * 64


class Ctx:
    def __init__(self) -> None:
        self.agents: tuple[FloorAgent, ...] = agents()
        self.emitted: tuple[Emit, ...] = ()
        self.texts: list[str] = []
        self.loaded: list[Loaded] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def with_bundle(ctx: Ctx, agent: str, **fields: object) -> None:
    ctx.agents = tuple(
        a.model_copy(
            update={"bundle": AgentBundle.model_validate({**a.bundle.model_dump(), **fields})}
        )
        if a.id == agent
        else a
        for a in ctx.agents
    )


def opened(ctx: Ctx):  # type: ignore[no-untyped-def]
    return open_day(
        seed=0, regime="fixed", executor="synthetic", settings=settings(),
        layout=reference_layout(), departments=DEPARTMENTS, tasks=TASKS, agents=ctx.agents,
        day=1, clock=0,
    )  # fmt: skip


def day_started(ctx: Ctx) -> DayStarted:
    found = next(e.payload for e in ctx.emitted if isinstance(e.payload, DayStarted))
    assert isinstance(found, DayStarted)
    return found


def recorded_bundles(ctx: Ctx) -> dict[str, dict[str, object]]:
    """The bundles as the log records them: the payload's JSON dump."""
    dumped = day_started(ctx).model_dump(mode="json")
    return {b["agent"]: b for b in dumped["agents"]}


# --- Given ---------------------------------------------------------------------------------


@given("the logs recorded before note 066")
def old_logs(ctx: Ctx) -> None:
    ctx.texts = [path.read_text(encoding="utf-8") for path in OLD_LOGS]


@given("the reference floor")
def reference_floor(ctx: Ctx) -> None:
    ctx.agents = agents()


@given(parsers.parse('"{agent}" runs profile "{p}" with the plugin "{name}" at "{a}"'))
def runs_with_plugin(ctx: Ctx, agent: str, p: str, name: str, a: str) -> None:
    with_bundle(ctx, agent, profile=artefact(p), plugins={name: artefact(a)})


@given(parsers.parse('"{agent}" runs profile "{p}" with no plugins'))
def runs_plain(ctx: Ctx, agent: str, p: str) -> None:
    with_bundle(ctx, agent, profile=artefact(p))


# --- When ----------------------------------------------------------------------------------


@when("they are loaded")
def they_load(ctx: Ctx) -> None:
    for text in ctx.texts:
        found = load(text)
        assert isinstance(found, Loaded), found
        ctx.loaded.append(found)


@when("a day opens")
def day_opens(ctx: Ctx) -> None:
    ctx.emitted = opened(ctx).emitted


@when("a day runs with every case passing")
def day_runs(ctx: Ctx) -> None:
    """Like the shell, each input is recorded before the events it causes, so the log replays."""
    emitted: list[Emit] = []
    answer = scripted()

    def run(world: World, request: Request) -> Input:
        given = answer(world, request)
        emitted.append(Emit(recorded(given, world.clock)))
        return given

    drive(opened(ctx), run, emitted.append)
    ctx.emitted = tuple(emitted)


# --- Then ----------------------------------------------------------------------------------


@then("every hash verifies")
def hashes_verify(ctx: Ctx) -> None:
    assert len(ctx.loaded) == len(OLD_LOGS)
    assert all(found.log for found in ctx.loaded)


@then("the sample run's days replay as recorded")
def sample_replays(ctx: Ctx) -> None:
    assert verify_run(ctx.loaded[0].log) == ()


@then("no bundle in DayStarted holds a profile or plugins field")
def no_fields(ctx: Ctx) -> None:
    for bundle in recorded_bundles(ctx).values():
        assert "profile" not in bundle
        assert "plugins" not in bundle


@then(
    parsers.parse(
        'the bundle of "{agent}" in DayStarted names profile "{p}" and the plugin "{name}" at "{a}"'
    )
)
def names_profile_and_plugin(ctx: Ctx, agent: str, p: str, name: str, a: str) -> None:
    bundle = recorded_bundles(ctx)[agent]
    assert bundle["profile"] == artefact(p)
    assert bundle["plugins"] == {name: artefact(a)}


@then(
    parsers.parse(
        'the bundle of "{agent}" in DayStarted names profile "{p}" and holds no plugins field'
    )
)
def names_profile_only(ctx: Ctx, agent: str, p: str) -> None:
    bundle = recorded_bundles(ctx)[agent]
    assert bundle["profile"] == artefact(p)
    assert "plugins" not in bundle
    assert json.loads(AgentBundle.model_validate(bundle).model_dump_json()) == bundle


@then(parsers.parse('every episode "{agent}" started names the harness of profile "{p}"'))
def episodes_name_profile(ctx: Ctx, agent: str, p: str) -> None:
    started = [
        e.payload
        for e in ctx.emitted
        if isinstance(e.payload, EpisodeStarted) and e.payload.agent == agent
    ]
    assert started
    assert all(s.harness == artefact(p) for s in started)


@then("no episode of another agent names a harness")
def others_name_none(ctx: Ctx) -> None:
    others = [
        e.payload
        for e in ctx.emitted
        if isinstance(e.payload, EpisodeStarted) and e.payload.agent != "ava"
    ]
    assert others
    assert all(s.harness is None for s in others)
    assert all("harness" not in s.model_dump(mode="json") for s in others)


@then("replaying the run from its log reproduces it")
def replays(ctx: Ctx) -> None:
    assert verify_run(as_log(ctx.emitted)) == ()
