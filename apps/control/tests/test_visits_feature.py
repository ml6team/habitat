"""Step definitions for features/visits.feature (design note 034). Offline: fake services."""

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.demand import FloorSettings
from habitat_core.events import EpisodeStarted, Log, TaskQueued, TaskWithdrawn
from habitat_core.floor import Arrive
from habitat_core.jsonl import Loaded, load
from habitat_core.splits import SplitLock, sealed_digest
from habitat_core.state import check
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import LiveInfo, create_app
from habitat_control.core.visits import MAX_MESSAGES, VISIT_HEADER, VisitLedger
from habitat_control.shell.live import LiveFloor
from habitat_control.shell.town import TownRun, prepare_floor, rule_planner
from tests.fake_seat import FakeSeat
from tests.fake_services import REGISTRY, copy_reference, settings_for

scenarios("visits.feature")

SAMPLE = Path(__file__).resolve().parents[3] / "fixtures" / "sample-run" / "events.jsonl"
INFO = LiveInfo(
    regime="fixed", profile="local", transport="direct", guardrails=False, speed=10, concurrency=2
)


class Clock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


class Ctx:
    def __init__(self) -> None:
        self.fake = FakeSeat()
        self.clock = Clock()
        self.floor: LiveFloor | None = None
        self.client: TestClient | None = None
        self.visit: dict[str, Any] = {}
        self.other: dict[str, Any] = {}
        self.response: Any = None
        self.queued_before = 0
        self.lock: SplitLock | None = None
        self.replay_log: Log = ()


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    found = Ctx()
    yield found
    if found.client is not None:
        found.client.__exit__(None, None, None)


def _start(ctx: Ctx, tmp: Path, concurrency: int = 2, timeout: float = 2.0) -> None:
    root = copy_reference(tmp)
    settings = settings_for(root, tmp / "runs")
    ctx.lock = SplitLock.model_validate(
        json.loads((root / "constitution" / "splits.lock.json").read_text(encoding="utf-8"))
    )
    ctx.fake.seat_timeout = timeout
    floor = prepare_floor(settings, http=ctx.fake.client(), services=REGISTRY)
    town = TownRun(
        run_id="town-live-test",
        regime="fixed",
        executor="live",
        floor=FloorSettings(rates={}),
    )
    ctx.floor = LiveFloor(
        settings,
        REGISTRY,
        town,
        floor,
        rule_planner,
        concurrency=concurrency,
        client=ctx.fake.client,
        now=ctx.clock,
        autotick=False,
    )
    app = create_app(
        ctx.floor.source, web_dir=None, visits=ctx.floor, live=INFO, lifespan=ctx.floor.lifespan
    )
    ctx.client = TestClient(app)
    ctx.client.__enter__()


def _portal(ctx: Ctx, function: Any, *args: Any) -> Any:
    assert ctx.client is not None
    assert ctx.client.portal is not None
    return ctx.client.portal.call(function, *args)


def _advance(ctx: Ctx, minutes: int = 1) -> None:
    assert ctx.floor is not None
    _portal(ctx, ctx.floor.advance, minutes)


def _settle(ctx: Ctx) -> None:
    assert ctx.floor is not None
    _portal(ctx, ctx.floor.settle)


def _train(ctx: Ctx, department: str = "retail", index: int = 0) -> str:
    assert ctx.lock is not None
    return ctx.lock.departments[department].train[index]


def _open(ctx: Ctx, department: str, task: str) -> Any:
    assert ctx.client is not None
    return ctx.client.post("/api/visits", json={"department": department, "task_id": task})


def _status(ctx: Ctx, visit: dict[str, Any]) -> dict[str, Any]:
    assert ctx.client is not None
    return ctx.client.get(f"/api/visits/{visit['visit']}").json()


def _wait_for(ctx: Ctx, visit: dict[str, Any], state: str, seconds: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    found = _status(ctx, visit)
    while found["state"] != state and time.monotonic() < deadline:
        time.sleep(0.02)
        found = _status(ctx, visit)
    assert found["state"] == state, found
    return found


def _seated(ctx: Ctx, department: str = "retail") -> dict[str, Any]:
    response = _open(ctx, department, _train(ctx, department))
    assert response.status_code == 201, response.text
    visit = response.json()
    _advance(ctx)
    _wait_for(ctx, visit, "seated")
    return visit


def _log(ctx: Ctx) -> Log:
    assert ctx.floor is not None
    return ctx.floor.source()


def _say(ctx: Ctx, visit: dict[str, Any], content: str, token: str | None = "own") -> Any:
    assert ctx.client is not None
    headers = {} if token is None else {VISIT_HEADER: visit["token"] if token == "own" else token}
    return ctx.client.post(
        f"/api/visits/{visit['visit']}/say", json={"content": content}, headers=headers
    )


# --- B034.1 ---------------------------------------------------------------------------


@given("the sample run served in replay mode")
def replay(ctx: Ctx) -> None:
    loaded = load(SAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded)
    ctx.replay_log = loaded.log
    ctx.client = TestClient(create_app(loaded.log, web_dir=None))
    ctx.client.__enter__()


@when("a visit is requested")
def replay_visit(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.response = [
        ctx.client.post("/api/visits", json={"department": "retail", "task_id": "1"}).status_code,
        ctx.client.get("/api/visits/cards", params={"department": "retail"}).status_code,
    ]


@then("it is refused and the log is unchanged")
def replay_refused(ctx: Ctx) -> None:
    assert ctx.response[0] == 405
    assert ctx.response[1] == 404
    assert ctx.client is not None
    assert ctx.client.get("/api/run").json()["events"] == len(ctx.replay_log)


# --- B034.2 ---------------------------------------------------------------------------


@given("the live floor with fake services and a seated retail visit")
def seated_visit(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path)
    ctx.visit = _seated(ctx)


@when(parsers.parse("the visitor sends a message {problem}"))
def bad_message(ctx: Ctx, problem: str, tmp_path: Path) -> None:
    assert ctx.client is not None
    assert ctx.floor is not None
    session = ctx.floor._visits[ctx.visit["visit"]].session
    assert session is not None
    ctx.other = {"session": session, "before": list(ctx.fake.said[session])}
    match problem:
        case "without the visit token":
            ctx.response = _say(ctx, ctx.visit, "hello", token=None)
        case "with another visit's token":
            other = _open(ctx, "airline", _train(ctx, "airline")).json()
            ctx.response = _say(ctx, ctx.visit, "hello", token=other["token"])
        case "as a form post":
            ctx.response = ctx.client.post(
                f"/api/visits/{ctx.visit['visit']}/say",
                data={"content": "hello"},
                headers={VISIT_HEADER: ctx.visit["token"]},
            )
        case "of 1001 characters":
            ctx.response = _say(ctx, ctx.visit, "x" * 1001)
        case "one second after the last":
            first = _say(ctx, ctx.visit, "first")
            assert first.status_code == 200, first.text
            ctx.other["before"] = list(ctx.fake.said[session])
            ctx.clock.value += 1.0
            ctx.response = _say(ctx, ctx.visit, "second")
        case "after thirty messages":
            state = ctx.floor._visits[ctx.visit["visit"]]
            state.ledger = VisitLedger(
                token=state.ledger.token, messages=MAX_MESSAGES, last_message=0.0, opened=0.0
            )
            ctx.response = _say(ctx, ctx.visit, "one more")
        case _:
            raise AssertionError(problem)


@then("it is refused and the agent sees nothing new")
def refused_unseen(ctx: Ctx) -> None:
    assert ctx.response.status_code in (403, 415, 422, 429), ctx.response.text
    assert ctx.fake.said[ctx.other["session"]] == ctx.other["before"]


# --- B034.3 ---------------------------------------------------------------------------


@given("the live floor with fake services")
def live_floor(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path)


def _sealed_retail(ctx: Ctx) -> str:
    assert ctx.lock is not None
    sealed = set(ctx.lock.departments["retail"].test)
    return next(str(i) for i in range(1000) if sealed_digest("retail", str(i)) in sealed)


@when(parsers.parse("a visit is requested for {request}"))
def refused_visit(ctx: Ctx, request: str) -> None:
    assert ctx.lock is not None
    match request:
        case "a sealed retail task":
            task = _sealed_retail(ctx)
        case "a validation retail task":
            task = ctx.lock.departments["retail"].validation[0]
        case "retail while another retail visit is on":
            assert _open(ctx, "retail", _train(ctx)).status_code == 201
            task = _train(ctx, index=1)
        case "a retail train task":
            ctx.queued_before = len(_log(ctx))
            ctx.response = _open(ctx, "retail", _train(ctx))
            return
        case _:
            raise AssertionError(request)
    ctx.queued_before = sum(isinstance(e.payload, TaskQueued) for e in _log(ctx))
    ctx.response = _open(ctx, "retail", task)


@then("it is refused and no case is queued")
def refused_none_queued(ctx: Ctx) -> None:
    assert ctx.response.status_code in (403, 409), ctx.response.text
    assert sum(isinstance(e.payload, TaskQueued) for e in _log(ctx)) == ctx.queued_before


# --- B034.5 ---------------------------------------------------------------------------


@given("the live floor with fake services and two retail cases waiting")
def two_waiting(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path, concurrency=1)
    ctx.fake.hold = True
    assert ctx.floor is not None
    _portal(ctx, _arrive, ctx.floor, "retail", _train(ctx, index=2))
    _advance(ctx)
    for index in (3, 4):
        _portal(ctx, _arrive, ctx.floor, "retail", _train(ctx, index=index))
    _advance(ctx)


async def _arrive(floor: LiveFloor, department: str, task: str) -> None:
    from habitat_core.floor import step

    floor._apply(step(floor.world, Arrive(department=department, task_id=task)))


@then("the visit's case starts before both waiting cases")
def visit_first(ctx: Ctx) -> None:
    assert ctx.response.status_code == 201, ctx.response.text
    visit = ctx.response.json()
    _advance(ctx)
    ctx.fake.release()
    _settle(ctx)
    ctx.fake.hold = False
    _advance(ctx)
    starts = [e.payload for e in _log(ctx) if isinstance(e.payload, EpisodeStarted)]
    later = starts[1:]
    assert later
    assert later[0].visit == visit["visit"]


@then("TaskQueued and EpisodeStarted carry the visit's id")
def carry_visit(ctx: Ctx) -> None:
    visit = ctx.response.json()["visit"]
    assert any(isinstance(e.payload, TaskQueued) and e.payload.visit == visit for e in _log(ctx))
    assert any(
        isinstance(e.payload, EpisodeStarted) and e.payload.visit == visit for e in _log(ctx)
    )


# --- B034.6 ---------------------------------------------------------------------------


@when("the visitor says hello and then ends the conversation")
def hello_then_end(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert _say(ctx, ctx.visit, "hello").status_code == 200
    ended = ctx.client.post(
        f"/api/visits/{ctx.visit['visit']}/end", json={}, headers={VISIT_HEADER: ctx.visit["token"]}
    )
    assert ended.status_code == 200, ended.text
    _settle(ctx)


@then("the env runtime's human seat received both messages")
def both_messages(ctx: Ctx) -> None:
    assert ctx.floor is not None
    session = ctx.floor._visits[ctx.visit["visit"]].session
    assert session is not None
    assert ctx.fake.said[session] == ["hello", "###STOP###"]


@then("the episode was graded by the grader")
def graded(ctx: Ctx) -> None:
    graded = [e for e in _log(ctx) if e.payload.type == "EpisodeGraded"]
    assert ctx.floor is not None
    assert len(graded) == 1, ctx.floor.failures
    assert graded[0].actor.kind == "grader"


@then("the visit's status shows the outcome, the checks and the trajectory digest")
def status_shows(ctx: Ctx) -> None:
    found = _wait_for(ctx, ctx.visit, "ended")
    assert found["outcome"] in ("pass", "fail")
    assert found["checks"]
    assert found["trajectory"].startswith("sha256:")


# --- B034.7 ---------------------------------------------------------------------------


@given("the live floor with fake services and concurrency 2")
def concurrency_two(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path, concurrency=2)
    ctx.fake.hold = True
    assert ctx.floor is not None
    for index in (0, 1):
        _portal(ctx, _arrive, ctx.floor, "retail", _train(ctx, index=index))
    _advance(ctx)


@when("two episodes finish at the same moment")
def finish_together(ctx: Ctx) -> None:
    ctx.fake.release()
    _settle(ctx)


@then("the log has no problems and no gap in its sequence")
def no_gap(ctx: Ctx) -> None:
    log = _log(ctx)
    assert check(log) == ()
    assert [e.seq for e in log] == list(range(len(log)))
    assert sum(e.payload.type == "EpisodeCompleted" for e in log) == 2


# --- B034.8 ---------------------------------------------------------------------------


@given("the live floor with fake services, a seated retail visit and a timeout of one second")
def short_timeout(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path, timeout=1.0)
    ctx.visit = _seated(ctx)


@when("the visitor says nothing for two seconds")
def silent(ctx: Ctx) -> None:
    time.sleep(2.0)
    _settle(ctx)


@then("the visit ends as counterpart_timeout and the episode is graded")
def timed_out(ctx: Ctx) -> None:
    found = _wait_for(ctx, ctx.visit, "ended")
    assert found["termination"] == "counterpart_timeout"
    assert found["outcome"] in ("pass", "fail")


# --- B034.9 ---------------------------------------------------------------------------


@given("the live floor with fake services and a retail visit still waiting")
def still_waiting(ctx: Ctx, tmp_path: Path) -> None:
    _start(ctx, tmp_path, concurrency=1)
    ctx.fake.hold = True
    assert ctx.floor is not None
    _portal(ctx, _arrive, ctx.floor, "retail", _train(ctx, index=2))
    _advance(ctx)
    response = _open(ctx, "retail", _train(ctx))
    assert response.status_code == 201
    ctx.visit = response.json()
    _advance(ctx)
    assert _status(ctx, ctx.visit)["state"] == "waiting"


@when("the visitor ends the visit")
def ends_waiting(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.response = ctx.client.post(
        f"/api/visits/{ctx.visit['visit']}/end", json={}, headers={VISIT_HEADER: ctx.visit["token"]}
    )
    ctx.fake.release()
    _settle(ctx)


@then("TaskWithdrawn removes the case from the retail queue")
def withdrawn(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200
    assert ctx.response.json()["state"] == "ended"
    withdrawals = [e.payload for e in _log(ctx) if isinstance(e.payload, TaskWithdrawn)]
    assert [w.visit for w in withdrawals] == [ctx.visit["visit"]]
    assert check(_log(ctx)) == ()
