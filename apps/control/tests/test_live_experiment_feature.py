"""Step definitions for features/live_experiment.feature (design note 128).

Offline: runs in a temporary data directory, the env and the grader behind mock transports."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message, TaskRef, ToolCall, ToolResult, Turn
from habitat_core.episodes import EpisodeArchive, EpisodeRecord
from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    RunStarted,
    SealedMeasurementEnded,
    SealedMeasurementStarted,
    TaskQueued,
    envelope_json,
)
from habitat_core.jsonl import Loaded, Rejected
from habitat_core.town import default_layout
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.core.episode import EpisodePlan, opening_payloads
from habitat_control.shell import store as store_module
from habitat_control.shell.gate import request_sealed
from habitat_control.shell.runner import EpisodeError
from habitat_control.shell.runs import RunCards
from habitat_control.shell.services import Registry, Service
from habitat_control.shell.store import (
    WRITER,
    FollowedLog,
    JsonlEventStore,
    TrajectoryStore,
    followed_run,
    mark_writer,
    run_running,
)
from habitat_control.shell.watch import EpisodeWatch
from tests.fake_services import report, sealed_summary

scenarios("live_experiment.feature")

RUN = "exp-live-layers-s0"
AT = datetime(2026, 10, 22, 20, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="habitat-grader")
ENV_URL = "http://env.test"
TURNS: tuple[Turn, ...] = (
    Message(role="customer", content="Where is my order #W1?"),
    ToolCall(id="c1", name="get_order_details", arguments={"order_id": "#W1"}),
    ToolResult(call_id="c1", content='{"status": "shipped"}'),
    Message(role="agent", content="It has shipped."),
)


def run_started(run: str = RUN) -> RunStarted:
    return RunStarted(
        run_id=run, workspace="commerce-demo", profile="test", seed=0,
        departments=(DepartmentRef(id="retail", name="Shop", domain="retail"),),
        agents=(AgentRef(id="ava", name="Ava", badges=("retail",)),),
        layout=default_layout(("retail",)),
    )  # fmt: skip


def started(episode_id: str, session: str | None) -> EpisodeStarted:
    return EpisodeStarted(
        agent="ava", department="retail", task_id="7", split="train", seed=0,
        episode_id=episode_id, round="lab-s0-1-context", session=session,
    )  # fmt: skip


def archive(episode_id: str) -> EpisodeArchive:
    record = EpisodeRecord(
        session_id="s-graded", task=TaskRef(id="7", department="retail", split="train"),
        pack="tau", domain="retail", seed=0, counterpart="simulator", transcript=TURNS,
        calls=(), initial="d0", final="d1", termination="customer_stop",
    )  # fmt: skip
    return EpisodeArchive(
        episode_id=episode_id, agent="ava", governed=True, record=record, grade=report("pass")
    )


class Ctx:
    def __init__(self, data: Path) -> None:
        self.data = data
        self.store = JsonlEventStore(data / RUN / "events.jsonl", RUN)
        self.trajectories = TrajectoryStore(data / RUN / "trajectories")
        self.running = True
        self.env_turns: dict[str, tuple[Turn, ...]] = {}
        self.env_asked: list[tuple[str, int]] = []
        self.episode = ""
        self.response: Any = None
        self.payloads: tuple[Payload, ...] = ()
        self.raised: BaseException | None = None
        self.loads = 0
        self.read: Log = ()
        self.followed: FollowedLog | None = None

    def env(self, request: httpx.Request) -> httpx.Response:
        session = request.url.path.split("/")[2]
        after = int(request.url.params.get("after", "0"))
        self.env_asked.append((session, after))
        if session not in self.env_turns:
            return httpx.Response(404, json={"detail": "no such session"})
        turns = self.env_turns[session][after:]
        return httpx.Response(
            200,
            json={"turns": [t.model_dump(mode="json") for t in turns], "ended": False},
        )

    def client(self) -> TestClient:
        def source() -> Log:
            return self.store.read()

        def running() -> bool:
            return self.running

        watch = EpisodeWatch(
            source, self.trajectories, running, ENV_URL, wait=0,
            transport=httpx.MockTransport(self.env),
        )  # fmt: skip
        return TestClient(
            create_app(source, web_dir=None, trajectories=self.trajectories, running=running,
                       watch=watch)
        )  # fmt: skip

    def add(self, *payloads: Payload) -> None:
        for payload in payloads:
            actor = GRADER if isinstance(payload, EpisodeGraded) else CONTROL
            self.store.append(payload, actor, AT)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def body(ctx: Ctx) -> dict[str, Any]:
    assert ctx.response is not None
    assert ctx.response.status_code == 200, ctx.response.text
    found: dict[str, Any] = ctx.response.json()
    return found


# --- The turns route ------------------------------------------------------------------------


@given(parsers.parse('a running experiment run with an open episode in session "{session}"'))
def open_with_session(ctx: Ctx, session: str) -> None:
    ctx.add(run_started(), TaskQueued(department="retail", task_id="7"), started("ep-1", session))
    ctx.episode = "ep-1"


@given(parsers.parse('a stopped experiment run with an open episode in session "{session}"'))
def stopped_with_session(ctx: Ctx, session: str) -> None:
    open_with_session(ctx, session)
    ctx.running = False


@given("a running experiment run with an open episode recorded without a session")
def open_without_session(ctx: Ctx) -> None:
    ctx.add(run_started(), TaskQueued(department="retail", task_id="7"), started("ep-1", None))
    ctx.episode = "ep-1"


@given("a running experiment run with a graded episode and its archive")
def graded_episode(ctx: Ctx) -> None:
    digest = ctx.trajectories.write(archive("ep-2"))
    ctx.add(
        run_started(),
        TaskQueued(department="retail", task_id="7"),
        started("ep-2", "s-graded"),
        EpisodeGraded(
            episode_id="ep-2", agent="ava", department="retail", task_id="7", outcome="pass",
            basis=("DB",), checks=(), reported=(), termination="customer_stop", governed=True,
            trajectory=digest,
        ),
    )  # fmt: skip
    ctx.episode = "ep-2"


@given(parsers.parse('the env holds {count:d} turns for session "{session}"'))
def env_holds(ctx: Ctx, count: int, session: str) -> None:
    ctx.env_turns[session] = TURNS[:count]


@when(parsers.parse('the turns of episode "{episode}" are asked for'))
def ask_named(ctx: Ctx, episode: str) -> None:
    ctx.response = ctx.client().get(f"/api/episodes/{episode}/turns")


@when(parsers.parse("the turns of the open episode after {after:d} are asked for"))
@when(parsers.parse("the turns of the graded episode after {after:d} are asked for"))
def ask(ctx: Ctx, after: int) -> None:
    ctx.response = ctx.client().get(f"/api/episodes/{ctx.episode}/turns", params={"after": after})


@then(parsers.parse("the answer is {status:d}"))
def answer_is(ctx: Ctx, status: int) -> None:
    assert ctx.response is not None
    assert ctx.response.status_code == status


@then("a write to the open episode's turns is 405")
def write_refused(ctx: Ctx) -> None:
    response = ctx.client().post(f"/api/episodes/{ctx.episode}/turns", json={})
    assert response.status_code == 405


@then("there are no turns and the episode has not ended")
def none_open(ctx: Ctx) -> None:
    found = body(ctx)
    assert found["turns"] == []
    assert found["ended"] is False


@then(parsers.parse('they are the env\'s turns from {after:d}, asked of session "{session}"'))
def env_turns(ctx: Ctx, after: int, session: str) -> None:
    found = body(ctx)
    expected = [t.model_dump(mode="json") for t in ctx.env_turns[session][after:]]
    assert found["turns"] == expected
    assert found["after"] == after
    assert ctx.env_asked == [(session, after)]


@then("the episode has not ended")
def not_ended(ctx: Ctx) -> None:
    assert body(ctx)["ended"] is False


@then(
    parsers.parse(
        "they are the archive's transcript from {after:d}, ended, with its outcome and trajectory"
    )
)
def archive_turns(ctx: Ctx, after: int) -> None:
    found = body(ctx)
    assert found["turns"] == [t.model_dump(mode="json") for t in TURNS[after:]]
    assert found["ended"] is True
    assert found["outcome"] == "pass"
    assert found["termination"] == "customer_stop"
    assert found["trajectory"].startswith("sha256:")
    assert ctx.env_asked == []


@then("there are no turns, the episode has ended and it has no outcome")
def interrupted(ctx: Ctx) -> None:
    found = body(ctx)
    assert found["turns"] == []
    assert found["ended"] is True
    assert found["outcome"] is None
    assert ctx.env_asked == []


# --- The session on EpisodeStarted ----------------------------------------------------------


@when(parsers.parse('an episode\'s opening events are made for session "{session}"'))
def opening(ctx: Ctx, session: str) -> None:
    plan = EpisodePlan(
        department="retail", domain="retail", task_id="7", agent="ava", modules=("respond",),
        role_card="", harness="baseline",
    )  # fmt: skip
    ctx.payloads = opening_payloads(plan, "train", 0, episode_id="ep-9", session=session)


@then(parsers.parse('its EpisodeStarted names session "{session}"'))
def names_session(ctx: Ctx, session: str) -> None:
    found = [p for p in ctx.payloads if isinstance(p, EpisodeStarted)]
    assert [p.session for p in found] == [session]


@then("an EpisodeStarted without a session serialises without the field")
def without_session() -> None:
    assert "session" not in started("ep-1", None).model_dump(mode="json")


# --- The followed run -----------------------------------------------------------------------


def write_runs(ctx: Ctx, names: tuple[str, ...]) -> None:
    for i, name in enumerate(names):
        store = JsonlEventStore(ctx.data / name / "events.jsonl", name)
        store.append(run_started(name), CONTROL, AT)
        stamp = 1_700_000_000 + i
        os.utime(store.path, (stamp, stamp))


@given(parsers.parse('runs "{a}", "{b}" and "{c}" written in that order'))
def three_runs(ctx: Ctx, a: str, b: str, c: str) -> None:
    write_runs(ctx, (a, b, c))


@given(parsers.parse('runs "{a}" and "{b}" written in that order'))
def two_runs(tmp_path_factory: pytest.TempPathFactory, ctx: Ctx, a: str, b: str) -> None:
    ctx.data = tmp_path_factory.mktemp("other")
    write_runs(ctx, (a, b))


@when(parsers.parse('"{name}" is written by this process'))
def written_by_this_process(ctx: Ctx, name: str) -> None:
    mark_writer(ctx.data / name)


@then(parsers.parse('the followed run is "{name}"'))
def followed_is(ctx: Ctx, name: str) -> None:
    found = followed_run(ctx.data)
    assert found is not None
    assert found.name == name


@then(parsers.parse('the run cards mark "{name}" as on screen'))
def cards_mark(ctx: Ctx, name: str) -> None:
    assert RunCards(ctx.data).view().following == name


# --- Running ---------------------------------------------------------------------------------


def page_says(ctx: Ctx) -> bool:
    run = ctx.data / RUN
    client = TestClient(create_app(ctx.store.read, web_dir=None, running=lambda: run_running(run)))
    found: bool = client.get("/api/run").json()["running"]
    return found


@given("a run whose writer is this process")
def writer_alive(ctx: Ctx) -> None:
    ctx.add(run_started())
    mark_writer(ctx.data / RUN)


@given("a run whose writer has exited")
def writer_exited(ctx: Ctx) -> None:
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True, check=True)  # fmt: skip
    (ctx.data / RUN / WRITER).write_text(json.dumps({"pid": int(done.stdout)}))


@given("a run with no writer file")
def no_writer(ctx: Ctx) -> None:
    (ctx.data / RUN / WRITER).unlink()


@then("the run is running and the page says so")
def is_running(ctx: Ctx) -> None:
    assert run_running(ctx.data / RUN)
    assert page_says(ctx) is True


@then("the run is not running and the page says so")
def is_not_running(ctx: Ctx) -> None:
    assert not run_running(ctx.data / RUN)
    assert page_says(ctx) is False


# --- The sealed measurement -----------------------------------------------------------------


SEALED_BODY: dict[str, object] = {
    "purpose": "measure",
    "agent": {"id": "ava"},
    "tools": {"retail": {}, "airline": {}},
}


def sealed_call(ctx: Ctx, status: int) -> None:
    ctx.add(run_started())

    def grader(_: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, text="grader down")
        return httpx.Response(200, json=sealed_summary(0.6, 0.5).model_dump(mode="json"))

    services = Registry(
        workspace="commerce-demo", services={"grader": Service(url="http://grader.test", pid=0)}
    )
    with httpx.Client(transport=httpx.MockTransport(grader)) as http:
        try:
            request_sealed(http, services, SEALED_BODY, ctx.store)
        except EpisodeError as error:
            ctx.raised = error


def sealed_events(ctx: Ctx) -> list[Payload]:
    return [
        e.payload
        for e in ctx.store.read()
        if isinstance(e.payload, SealedMeasurementStarted | SealedMeasurementEnded)
    ]


@when("control asks the grader for sealed evidence and the grader answers")
def sealed_answers(ctx: Ctx) -> None:
    sealed_call(ctx, 200)


@when("control asks the grader for sealed evidence and the grader fails")
def sealed_fails(tmp_path_factory: pytest.TempPathFactory, ctx: Ctx) -> None:
    data = tmp_path_factory.mktemp("failing")
    ctx.store = JsonlEventStore(data / RUN / "events.jsonl", RUN)
    sealed_call(ctx, 503)


@then(
    parsers.parse(
        'the run records the measurement started on the agent\'s departments, then ended "{how}"'
    )
)
def sealed_recorded(ctx: Ctx, how: str) -> None:
    assert ctx.raised is None
    assert sealed_events(ctx) == [
        SealedMeasurementStarted(agent="ava", purpose="measure", departments=("retail", "airline")),
        SealedMeasurementEnded(agent="ava", outcome=how),  # type: ignore[arg-type]
    ]


@then(parsers.parse('the call raises and the run records the measurement ended "{how}"'))
def sealed_failed(ctx: Ctx, how: str) -> None:
    assert isinstance(ctx.raised, EpisodeError)
    found = sealed_events(ctx)
    assert isinstance(found[0], SealedMeasurementStarted)
    assert found[1:] == [SealedMeasurementEnded(agent="ava", outcome=how)]  # type: ignore[arg-type]


# --- The followed log -------------------------------------------------------------------------


@given("a followed run's log read once")
def read_once(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx.add(run_started())
    loader = store_module.load_log

    def counting(path: Path) -> Loaded | Rejected:
        ctx.loads += 1
        return loader(path)

    monkeypatch.setattr(store_module, "load_log", counting)
    ctx.followed = FollowedLog(lambda: ctx.data / RUN)
    ctx.read = ctx.followed()
    assert ctx.loads == 1


@when("it is read again unchanged")
def read_unchanged(ctx: Ctx) -> None:
    assert ctx.followed is not None
    ctx.read = ctx.followed()


@then("it was not loaded again")
def not_loaded(ctx: Ctx) -> None:
    assert ctx.loads == 1
    assert len(ctx.read) == 1


@when("one more event is appended and it is read again")
def append_and_read(ctx: Ctx) -> None:
    ctx.add(TaskQueued(department="retail", task_id="8"))
    assert ctx.followed is not None
    ctx.read = ctx.followed()


@then("the read has the new event")
def has_new(ctx: Ctx) -> None:
    assert ctx.loads == 2
    assert [envelope_json(e) for e in ctx.read] == [envelope_json(e) for e in ctx.store.read()]
