"""Step definitions for features/day_record.feature (design note 066). Offline: a synthetic
town day on the reference workspace, the workspace run's registry written directly."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from habitat_core.demand import FloorSettings
from habitat_core.events import Actor, DayStarted, EpisodeStarted, Log
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.jsonl import Loaded, load
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.registry import seed_promotion_of
from habitat_control.shell.runner import Settings, ensure_run, store_profile
from habitat_control.shell.town import TownRun, prepare_floor, run_town, synthetic_executor

from .fake_services import HARNESS, copy_reference, settings_for

scenarios("day_record.feature")

RUN = "town-day"
PLUGIN = "sha256:" + "b" * 64
SYSTEM = Actor(kind="system", id="control")


class Ctx:
    def __init__(self) -> None:
        self.settings: Settings | None = None
        self.profile: HarnessProfile | None = None
        self.log: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def settings(ctx: Ctx) -> Settings:
    assert ctx.settings is not None
    return ctx.settings


@given("the reference workspace with fake services")
def reference(ctx: Ctx, tmp_path: Path) -> None:
    ctx.settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")


@given(parsers.parse('"{agent}"\'s active harness in the workspace run names the plugin "{name}"'))
def active_with_plugin(ctx: Ctx, agent: str, name: str) -> None:
    found = settings(ctx)
    profile = HarnessProfile(
        agent=agent,
        harness=HARNESS,
        settings=HarnessSettings.model_validate({"plugins": {name: PLUGIN}}),
    )
    store = ensure_run(found, found.workspace.habitat.name)
    store_profile(found, store, profile)
    store.append(
        seed_promotion_of(agent, "harness", profile_id(profile)), SYSTEM, datetime.now(UTC)
    )
    ctx.profile = profile


@when("a synthetic town day runs")
def town_day(ctx: Ctx) -> None:
    found = settings(ctx)
    town = TownRun(
        run_id=RUN,
        regime="dispatcher",
        executor="synthetic",
        floor=found.workspace.floor or FloorSettings(),
    )
    run_town(found, town, prepare_floor(found), synthetic_executor(0))
    loaded = load((found.data_dir / RUN / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    ctx.log = loaded.log


def day(ctx: Ctx) -> DayStarted:
    found = next(e.payload for e in ctx.log if isinstance(e.payload, DayStarted))
    assert isinstance(found, DayStarted)
    return found


@then(
    parsers.parse(
        'the bundle of "{agent}" in the day\'s DayStarted names her active profile and its plugin'
    )
)
def names_profile(ctx: Ctx, agent: str) -> None:
    assert ctx.profile is not None
    bundle = next(b for b in day(ctx).agents if b.agent == agent)
    assert bundle.profile == profile_id(ctx.profile)
    assert bundle.plugins == ctx.profile.settings.plugins
    others = [b for b in day(ctx).agents if b.agent != agent]
    assert others
    assert all(b.profile is None and not b.plugins for b in others)


@then(parsers.parse('every episode "{agent}" started that day names her active profile'))
def episodes_name(ctx: Ctx, agent: str) -> None:
    assert ctx.profile is not None
    started = [
        e.payload
        for e in ctx.log
        if isinstance(e.payload, EpisodeStarted) and e.payload.agent == agent
    ]
    assert started
    assert all(s.harness == profile_id(ctx.profile) for s in started)


@then("no bundle in the day's DayStarted holds a profile")
def no_profile(ctx: Ctx) -> None:
    dumped = day(ctx).model_dump(mode="json")
    assert all("profile" not in b and "plugins" not in b for b in dumped["agents"])
