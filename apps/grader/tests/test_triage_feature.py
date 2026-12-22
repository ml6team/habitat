"""Step definitions for features/triage.feature (design note 044). Offline.

The env runtime and the rollout are fakes behind an httpx mock transport: sessions answer
with an opening and the pack's processes, and the rollout's triage answers per arm.
"""

import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext
from habitat_core.episodes import EpisodeSummary
from habitat_core.splits import LOCK_FILE, SplitLock
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import scripted_record

from .desk_pack import SEALED, DeskEnvironment, make_desk_workspace, module
from .triage_pack import PROCESS, PROCESSES, triage_module

scenarios("triage.feature")

TOKEN = "sealed-token-for-tests"
HARNESS = "habitat.dspy_react"
MODEL = {
    "role": "agent.robin.triage",
    "model": "openai/agent.robin.triage",
    "base_url": "http://gateway.invalid",
    "governed": True,
}


class FakeServices:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.opened: list[tuple[str, int, str | None]] = []
        self.closed: list[str] = []
        self.graded = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/sessions":
            body = json.loads(request.content)
            session = f"s{len(self.sessions)}"
            self.sessions[session] = {"task": body["task_id"], "seed": body["seed"]}
            self.opened.append(
                (body["task_id"], body["seed"], request.headers.get("habitat-sealed-token"))
            )
            opening = [{"kind": "message", "role": "customer", "content": "Help me, please."}]
            return httpx.Response(
                201,
                json={
                    "session_id": session,
                    "department": body["department"],
                    "policy": "Cancel the pending order.",
                    "tools": [],
                    "transcript": opening,
                    "ended": False,
                    "processes": [p.model_dump(mode="json") for p in PROCESSES],
                },
            )
        if path == "/triage":
            body = json.loads(request.content)
            label = PROCESS[self.last_task()] if body["instructions"] == "candidate" else None
            return httpx.Response(
                200, json={"label": label, "raw": label or "not sure", "usage": []}
            )
        if path == "/episodes":
            summary = EpisodeSummary(agent="robin", harness=HARNESS, steps=1, tool_calls=0)
            return httpx.Response(200, json=summary.model_dump(mode="json"))
        if path.endswith("/close"):
            session_id = path.split("/")[2]
            self.closed.append(session_id)
            session = self.sessions[session_id]
            record = scripted_record(
                DeskEnvironment(), "desk", session["task"], (), session["seed"]
            )
            return httpx.Response(200, json=record.model_dump(mode="json"))
        return httpx.Response(404)

    def last_task(self) -> str:
        return self.opened[-1][0]


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.module: Callable[[], ModuleType] = triage_module
        self.services = FakeServices()
        self.token: str | None = TOKEN
        self.response: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def loaded(ctx: Ctx) -> GraderContext:
    workspace = make_desk_workspace(ctx.root / "workspace", repeats=2)
    first = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(found, GraderContext), found
    return found


def client(ctx: Ctx) -> TestClient:
    app = create_app(
        loaded(ctx),
        sealed_token=ctx.token,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
    )
    return TestClient(app)


def arms() -> dict[str, object]:
    return {
        "candidate": {"model": MODEL, "instructions": "candidate"},
        "incumbent": {"model": MODEL, "instructions": "incumbent"},
    }


@given("a workspace whose pack declares processes")
def with_processes(ctx: Ctx) -> None:
    ctx.module = triage_module


@given("a workspace whose pack declares no processes")
def without_processes(ctx: Ctx) -> None:
    ctx.module = module


@given(
    "a candidate whose triage answers each task's process and an incumbent whose triage "
    "names no label"
)
def answers(ctx: Ctx) -> None:
    """The fake rollout answers by the arm's instructions."""


@given("a grader that holds no sealed token")
def no_token(ctx: Ctx) -> None:
    ctx.token = None


@when(parsers.parse('triage label "{label}" is checked for {split} task "{task}"'))
def checked(ctx: Ctx, label: str, split: str, task: str) -> None:
    body = {"department": "desk", "task_id": task, "label": label}
    ctx.response = client(ctx).post("/triage/check", json=body)


@when("the grader runs sealed triage")
def sealed_triage(ctx: Ctx) -> None:
    body = {
        "agent": "robin",
        "departments": ["desk"],
        "arms": arms(),
        "customers": {"desk": None},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
    }
    ctx.response = client(ctx).post("/gate/sealed/triage", json=body)


def sealed_request(with_triage: bool) -> dict[str, object]:
    def context(text: str) -> dict[str, object]:
        return AgentContext(
            agent="robin", harness=HARNESS, instructions={"resolve": text}
        ).model_dump(mode="json")

    body: dict[str, object] = {
        "agent": {
            "id": "robin",
            "name": "Robin",
            "role_card": "Desk agent.",
            "harness": HARNESS,
            "modules": ["resolve"],
        },
        "candidate": context("Cancel."),
        "incumbent": context("Wait."),
        "models": {"resolve": MODEL},
        "customers": {"desk": None},
        "tools": {"desk": {"mcp_url": "http://env.invalid/mcp/desk"}},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
    }
    if with_triage:
        body["triage"] = arms()
    return body


@when("the grader runs the sealed evidence with triage arms")
def sealed_with(ctx: Ctx) -> None:
    ctx.response = client(ctx).post("/gate/sealed", json=sealed_request(True))


@when("the grader runs the sealed evidence without triage arms")
def sealed_without(ctx: Ctx) -> None:
    ctx.response = client(ctx).post("/gate/sealed", json=sealed_request(False))


@then(parsers.parse("it is refused with status {status:d}"))
def refused(ctx: Ctx, status: int) -> None:
    assert ctx.response.status_code == status, ctx.response.text


@then("the answer names no label")
def names_no_label(ctx: Ctx) -> None:
    assert not any(p.label in ctx.response.text for p in PROCESSES)


@then(parsers.parse("the answer is exactly correct {value}"))
def exactly(ctx: Ctx, value: str) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.response.json() == {"correct": value == "true"}


@then(
    parsers.parse(
        "the answer reports {n:d} tasks with a candidate rate of {candidate:f} "
        "and an incumbent rate of {incumbent:f}"
    )
)
def aggregates(ctx: Ctx, n: int, candidate: float, incumbent: float) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    pooled = ctx.response.json()["pooled"]
    assert (pooled["n"], pooled["candidate"]["rate"], pooled["incumbent"]["rate"]) == (
        n,
        candidate,
        incumbent,
    )


@then("each sealed opening was opened once per seed with the token and never graded")
def opened_once(ctx: Ctx) -> None:
    opened = ctx.services.opened
    assert sorted((t, s) for t, s, _ in opened) == sorted((t, s) for t in SEALED for s in (0, 1))
    assert {token for _, _, token in opened} == {TOKEN}
    assert len(ctx.services.closed) == len(opened)


@then("no sealed task id, label or transcript appears in the answer")
def nothing_leaks(ctx: Ctx) -> None:
    text = ctx.response.text
    assert not any(f'"{task}"' in text for task in SEALED)
    assert "Help me" not in text
    assert not any(f'"{p.label}"' in text for p in PROCESSES)


@then("it is refused saying the grader holds no sealed token")
def no_token_refused(ctx: Ctx) -> None:
    assert ctx.response.status_code == 503
    assert ctx.services.opened == []


@then(parsers.parse("the sealed evidence carries triage with a candidate rate of {rate:f}"))
def carries_triage(ctx: Ctx, rate: float) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.response.json()["triage"]["candidate"]["rate"] == rate


@then("the answer has no triage field")
def no_triage_field(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert "triage" not in ctx.response.json()
