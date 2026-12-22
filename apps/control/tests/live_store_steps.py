"""Step definitions for the B150.51 scenarios of features/record_one_store_paths.feature (design
note 150 §8, amendment of 20 Nov 2026): the live control app, built on the store by
`cli.live_app` as `habitat orchestrate --serve` builds it, asked through FastAPI's TestClient.
A test module names the store by defining the fixture `on_store` (an `OnStore`): in-memory
stores offline, a throwaway Postgres under `docker`. Played with the reference workspace and
no services: the gate's decisions are recorded as the gate records them (`decision_runs`)."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from habitat_core.episodes import archive_digest
from habitat_core.events import Actor, ArtefactPromoted, Envelope, Payload
from habitat_core.people import DEFAULT_ROUTING
from habitat_core.requests import request_rows
from pytest_bdd import given, then, when

from habitat_control.cli import live_app
from habitat_control.core.episode import run_started
from habitat_control.ports import EventStore, Stores
from habitat_control.shell.approvals import PERSON_HEADER
from habitat_control.shell.people import raise_due

from .decision_runs import SYSTEM, RunWriter, decision
from .fake_services import copy_reference, settings_for
from .port_steps import BASELINE, recorded_archive, recorded_log

RUN = "commerce-demo"
AGENT = "ava"
TOKEN = "a-person-only-token"  # pragma: allowlist secret


@dataclass
class OnStore:
    """The store the scenarios play on, what a control on it is given, and the data directory
    it must leave empty."""

    name: str
    stores: Stores
    environ: dict[str, str]
    data_dir: Path


@dataclass
class Ctx:
    tmp: Path
    client: TestClient | None = None
    run: str = ""
    digest: str = ""
    head: tuple[int, str] = (-1, "")
    request: int = -1
    requested: int = -1
    decision: int = -1
    answered: dict[str, int] = field(default_factory=dict[str, int])


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path)


class _StoreWriter:
    """`decision_runs.RunWriter`'s appends, to a log of the store."""

    def __init__(self, store: EventStore) -> None:
        self.store = store

    def add(self, payload: Payload, actor: Actor = SYSTEM) -> int:
        return self.store.append(payload, actor, datetime.now(UTC)).seq


def _client(ctx: Ctx, on_store: OnStore) -> TestClient:
    if ctx.client is None:
        app = live_app(
            on_store.stores,
            on_store.data_dir,
            web_dir=ctx.tmp / "no-frontend",
            decisions_token=TOKEN,
            environ=on_store.environ,
        )
        ctx.client = TestClient(app)
    return ctx.client


def _log(on_store: OnStore, run: str) -> tuple[Envelope, ...]:
    found = on_store.stores.runs.log(run)
    assert found is not None, f"no run {run} in the store"
    return found.read()


# --- The followed run -------------------------------------------------------------------------


@given("the store holds a run with a graded episode, and the data directory is empty")
def graded_run(ctx: Ctx, on_store: OnStore) -> None:
    store = on_store.stores.runs.create(BASELINE)
    for envelope in recorded_log("baseline.events.jsonl"):
        store.append(envelope.payload, envelope.actor, envelope.at)
    ctx.digest = on_store.stores.archives.write(recorded_archive())
    assert ctx.digest == archive_digest(recorded_archive())
    ctx.run = BASELINE
    assert not on_store.data_dir.exists()


@when("the live control app is built on the store")
def built(ctx: Ctx, on_store: OnStore) -> None:
    _client(ctx, on_store)


@then("the followed run, its log, its run card and its episode's archive are served from the store")
def served(ctx: Ctx, on_store: OnStore) -> None:
    client = _client(ctx, on_store)
    log = _log(on_store, ctx.run)
    run = client.get("/api/run").json()
    assert (run["run"]["run_id"], run["events"]) == (ctx.run, len(log)), run
    events = client.get("/api/events", params={"limit": 5000}).json()["events"]
    assert [e["hash"] for e in events] == [e.hash for e in log]
    runs = client.get("/api/runs").json()
    assert runs["following"] == ctx.run
    assert [card["run"] for card in runs["runs"]] == [ctx.run]
    detail = client.get(f"/api/runs/{ctx.run}")
    assert detail.status_code == 200, detail.text
    assert client.get("/api/runs/not-a-run").status_code == 404
    archive = client.get(f"/api/trajectories/{ctx.digest}")
    assert archive.status_code == 200, archive.text
    assert archive.json()["episode_id"] == recorded_archive().episode_id


@then("the data directory holds nothing")
def nothing(on_store: OnStore) -> None:
    found = on_store.data_dir
    assert not found.exists() or not any(found.rglob("*")), sorted(found.rglob("*"))


# --- A person's answer and a decision ---------------------------------------------------------


@given("the store holds a run with an open request for a person and a gate waiting for a decision")
def waiting_run(ctx: Ctx, on_store: OnStore) -> None:
    workspace = settings_for(copy_reference(ctx.tmp / "workspace"), on_store.data_dir).workspace
    store = on_store.stores.runs.create(RUN)
    store.append(run_started(workspace, RUN, "local", 0), SYSTEM, datetime.now(UTC))
    writer = cast(RunWriter, _StoreWriter(store))
    ctx.requested = decision(writer, AGENT, "context", "promote")
    ctx.decision = decision(writer, AGENT, "harness", "promote")
    assert raise_due(store, DEFAULT_ROUTING) == 2
    ctx.request = next(
        row.seq
        for row in request_rows(store.read())
        if row.subject.kind == "decision" and row.subject.id == str(ctx.requested)
    )
    ctx.run = RUN
    ctx.head = store.head()
    assert not on_store.data_dir.exists()


@when("a person answers the request and decides the gate through the live control app")
def answers(ctx: Ctx, on_store: OnStore) -> None:
    client = _client(ctx, on_store)
    headers = {PERSON_HEADER: TOKEN}
    requests: dict[str, Any] = client.get("/api/requests").json()
    assert requests["run"] == ctx.run
    assert ctx.request in {row["seq"] for row in requests["requests"] if row["state"] == "open"}
    answered = client.post(
        f"/api/requests/{ctx.request}/answer",
        json={"run": ctx.run, "answer": {"kind": "approve", "reason": "within every bound"}},
        headers=headers,
    )
    assert answered.status_code == 200, answered.text
    ctx.answered["request"] = answered.json()["seq"]
    waiting: dict[str, Any] = client.get("/api/decisions").json()
    assert waiting["run"] == ctx.run
    assert [row["seq"] for row in waiting["waiting"]] == [ctx.decision]
    decided = client.post(
        f"/api/decisions/{ctx.decision}/approve", json={"run": ctx.run}, headers=headers
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["outcome"] == "promoted"


@then("both are appended to the run's log in the store, chained to its head")
def appended(ctx: Ctx, on_store: OnStore) -> None:
    found = on_store.stores.runs.log(ctx.run)
    assert found is not None
    found.verify()
    log = found.read()
    added = log[ctx.head[0] + 1 :]
    assert added, "nothing was appended"
    assert (added[0].seq, added[0].prev) == (ctx.head[0] + 1, ctx.head[1])
    promoted = {
        e.payload.gate: e.actor.kind for e in added if isinstance(e.payload, ArtefactPromoted)
    }
    assert promoted == {ctx.requested: "human", ctx.decision: "human"}, promoted
    assert ctx.answered["request"] in {e.seq for e in added}


def memory_on_store(stores: Stores, data_dir: Path) -> Iterator[OnStore]:
    """In-memory stores put in place at `data_dir` for the scenario (`shell.stores.injected`)."""
    from habitat_control.shell.stores import injected

    with injected(data_dir, stores):
        yield OnStore(name="memory", stores=stores, environ={}, data_dir=data_dir)
