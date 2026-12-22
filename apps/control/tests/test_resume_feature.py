"""Step definitions for features/resume.feature (design note 036). Offline: fakes."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.demand import FloorSettings
from habitat_core.events import (
    DayStarted,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    InputRecorded,
    Log,
    ResolvedInput,
    RunStarted,
)
from habitat_core.jsonl import Loaded, load
from pytest_bdd import given, scenarios, then, when

from habitat_control.api import LiveInfo, create_app
from habitat_control.shell.live import LiveFloor
from habitat_control.shell.runner import Settings
from habitat_control.shell.town import (
    Floor,
    Interrupted,
    TownRun,
    live_executor,
    prepare_floor,
    rule_planner,
    run_town,
    synthetic_executor,
)
from tests.fake_seat import FakeSeat
from tests.fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("resume.feature")

HOUR = FloorSettings(opens="09:00", closes="10:00", rates={"retail": 6.0, "airline": 3.0})
INFO = LiveInfo(
    regime="fixed", profile="local", transport="direct", guardrails=False, speed=10, concurrency=2
)


class Flaky(FakeServices):
    """Rollout calls fail with a connection error `failures` times, then answer."""

    failures: int = 0
    seen: int = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/episodes" and self.seen < self.failures:
            self.seen += 1
            raise httpx.ConnectError("connection refused", request=request)
        return super().handle(request)


class Ctx:
    def __init__(self) -> None:
        self.settings: Settings | None = None
        self.floor: Floor | None = None
        self.fake: FakeServices = FakeServices()
        self.before = 0
        self.error: Exception | None = None
        self.reference: Log = ()
        self.clock_before = 0
        self.live: LiveFloor | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    found = Ctx()
    found.settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")
    return found


def _log(settings: Settings, run: str) -> Log:
    loaded = load((settings.data_dir / run / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    return loaded.log


def _town(run: str, executor: str = "synthetic", floor: FloorSettings | None = None) -> TownRun:
    return TownRun(run_id=run, regime="dispatcher", executor=executor, floor=floor or HOUR)  # type: ignore[arg-type]


def _stopper(after: int) -> Callable[[], bool]:
    calls = {"n": 0}

    def stop() -> bool:
        calls["n"] += 1
        return calls["n"] > after

    return stop


def _synthetic(ctx: Ctx, run: str, stop: Callable[[], bool] = lambda: False) -> None:
    assert ctx.settings is not None
    ctx.floor = ctx.floor or prepare_floor(ctx.settings)
    run_town(ctx.settings, _town(run), ctx.floor, synthetic_executor(0), stop=stop)


@given("a synthetic town run that finished its day")
def finished(ctx: Ctx) -> None:
    _synthetic(ctx, "town-r")
    assert ctx.settings is not None
    ctx.before = len(_log(ctx.settings, "town-r"))


@when("it runs again for one day")
def again(ctx: Ctx) -> None:
    _synthetic(ctx, "town-r")


@then("nothing is appended to its log")
def nothing(ctx: Ctx) -> None:
    assert ctx.settings is not None
    assert len(_log(ctx.settings, "town-r")) == ctx.before


@given("a synthetic town run stopped after a few steps")
def stopped(ctx: Ctx) -> None:
    with pytest.raises(Interrupted):
        _synthetic(ctx, "town-r", _stopper(40))
    _synthetic(ctx, "town-whole")
    assert ctx.settings is not None
    ctx.reference = _log(ctx.settings, "town-whole")


def _payloads(log: Log) -> list[tuple[str, Any]]:
    return [
        (e.actor.kind, e.payload.model_dump(mode="json"))
        for e in log
        if not isinstance(e.payload, RunStarted)
    ]


@then("its events equal those of a run never stopped")
def equal(ctx: Ctx) -> None:
    assert ctx.settings is not None
    assert _payloads(_log(ctx.settings, "town-r")) == _payloads(ctx.reference)


@given("fake services whose rollout fails twice with a connection error and then answers")
def flaky_twice(ctx: Ctx) -> None:
    ctx.fake = Flaky(behaviour=lambda r, d, t: ("pass", False))
    ctx.fake.failures = 2  # type: ignore[attr-defined]


@given("fake services whose rollout keeps failing with a connection error")
def flaky_always(ctx: Ctx) -> None:
    ctx.fake = Flaky()
    ctx.fake.failures = 10_000  # type: ignore[attr-defined]


def _live(ctx: Ctx) -> None:
    assert ctx.settings is not None
    floor = prepare_floor(ctx.settings, http=ctx.fake.client(), services=REGISTRY)
    executor = live_executor(
        ctx.settings, REGISTRY, floor, ctx.settings.data_dir / "town-live", client=ctx.fake.client
    )
    try:
        run_town(
            ctx.settings,
            _town("town-live", "live"),
            floor,
            executor,
            rule_planner,
            sleep=lambda _: None,
        )
    except Interrupted as error:
        ctx.error = error


@when("a live town day runs for an hour")
def live_hour(ctx: Ctx) -> None:
    _live(ctx)


@when("a live town day runs")
def live_day(ctx: Ctx) -> None:
    _live(ctx)


@then("every case completes and none ended by a harness error")
def all_complete(ctx: Ctx) -> None:
    assert ctx.error is None
    assert ctx.settings is not None
    log = _log(ctx.settings, "town-live")
    started = [e for e in log if isinstance(e.payload, EpisodeStarted)]
    completed = [e for e in log if isinstance(e.payload, EpisodeCompleted)]
    graded = [e.payload for e in log if isinstance(e.payload, EpisodeGraded)]
    assert started
    assert len(completed) == len(started)
    assert all(g.termination != "harness_error" for g in graded)


@then("the run stops as interrupted with the failing case started and no outcome recorded")
def interrupted_case(ctx: Ctx) -> None:
    assert isinstance(ctx.error, Interrupted)
    assert ctx.settings is not None
    log = _log(ctx.settings, "town-live")
    started = [e.payload.case for e in log if isinstance(e.payload, EpisodeStarted)]
    resolved = [
        e.payload.input.case
        for e in log
        if isinstance(e.payload, InputRecorded) and isinstance(e.payload.input, ResolvedInput)
    ]
    assert started
    assert started[-1] not in resolved


@given("a synthetic town run that is asked to stop after a few steps")
def asked_to_stop(ctx: Ctx) -> None:
    pass


@when("it runs")
def runs(ctx: Ctx) -> None:
    try:
        _synthetic(ctx, "town-r", _stopper(25))
    except Interrupted as error:
        ctx.error = error


@then("it stops as interrupted and its log checks clean")
def clean_stop(ctx: Ctx) -> None:
    assert isinstance(ctx.error, Interrupted)
    assert ctx.settings is not None
    assert _log(ctx.settings, "town-r")


def _floor_app(ctx: Ctx, fake: FakeSeat) -> tuple[LiveFloor, TestClient]:
    assert ctx.settings is not None
    floor = prepare_floor(ctx.settings, http=fake.client(), services=REGISTRY)
    town = TownRun(
        run_id="town-live",
        regime="fixed",
        executor="live",
        floor=FloorSettings(rates={"retail": 2.0}),
    )
    live = LiveFloor(
        ctx.settings, REGISTRY, town, floor, rule_planner, client=fake.client, autotick=False
    )
    client = TestClient(
        create_app(live.source, web_dir=None, visits=live, live=INFO, lifespan=live.lifespan)
    )
    return live, client


@given("a live floor stopped mid-day with fake services")
def live_stopped(ctx: Ctx) -> None:
    fake = FakeSeat()
    live, client = _floor_app(ctx, fake)
    with client:
        assert client.portal is not None
        client.portal.call(live.advance, 45)
        client.portal.call(live.settle)
        ctx.clock_before = live.world.clock
    ctx.fake = fake


@when("it is started again on the same run")
def started_again(ctx: Ctx) -> None:
    assert isinstance(ctx.fake, FakeSeat)
    live, client = _floor_app(ctx, ctx.fake)
    with client:
        ctx.live = live
        ctx.clock_before = max(ctx.clock_before, 0)
        ctx.reference = live.source()
        ctx.before = live.world.clock


@then("no second day opens and the clock continues from where it stopped")
def same_day(ctx: Ctx) -> None:
    days = [e for e in ctx.reference if isinstance(e.payload, DayStarted)]
    assert len(days) == 1
    assert ctx.before == ctx.clock_before
