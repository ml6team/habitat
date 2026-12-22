"""Step definitions for features/sealed_traces.feature (design note 067). Offline.

The env runtime and the rollout are fakes behind an httpx mock transport that keep every
model endpoint the grader sends: the agent's modules to the rollout, the customer's to the
env runtime, and the triage arms' to the rollout's triage.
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
from habitat_core.traces import SEALED_HEADER
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import scripted_record

from .desk_pack import DeskEnvironment, make_desk_workspace, module
from .triage_pack import PROCESSES, triage_module

scenarios("sealed_traces.feature")

TOKEN = "sealed-token-for-tests"
HARNESS = "habitat.dspy_react"


def endpoint(role: str, **params: object) -> dict[str, object]:
    return {
        "role": role,
        "model": f"openai/{role}",
        "base_url": "http://gateway.invalid/v1",
        "params": params,
        "governed": True,
    }


def context(text: str) -> dict[str, object]:
    return AgentContext(agent="robin", harness=HARNESS, instructions={"resolve": text}).model_dump(
        mode="json"
    )


class FakeServices:
    """Sessions and episodes that keep the endpoints they were sent."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.customers: list[dict[str, Any] | None] = []
        self.models: list[dict[str, Any]] = []
        self.triage: list[dict[str, Any]] = []
        # Design note 095: whether each episode request the rollout received was marked sealed.
        self.marks: list[object] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/sessions":
            body = json.loads(request.content)
            session = f"s{len(self.sessions)}"
            self.sessions[session] = {"task": body["task_id"], "seed": body["seed"]}
            self.customers.append(body.get("customer_model"))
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
        if path == "/episodes":
            body = json.loads(request.content)
            self.models.extend(body["models"].values())
            self.marks.append(body.get("sealed"))
            summary = EpisodeSummary(agent="robin", harness=HARNESS, steps=1, tool_calls=0)
            return httpx.Response(200, json=summary.model_dump(mode="json"))
        if path == "/triage":
            body = json.loads(request.content)
            self.triage.append(body["model"])
            return httpx.Response(200, json={"label": None, "raw": "not sure", "usage": []})
        if path.endswith("/close"):
            session = self.sessions[path.split("/")[2]]
            record = scripted_record(
                DeskEnvironment(), "desk", session["task"], (), session["seed"]
            )
            return httpx.Response(200, json=record.model_dump(mode="json"))
        return httpx.Response(404)


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.module: Callable[[], ModuleType] = module
        self.services = FakeServices()
        self.resolve = endpoint("agent.robin.resolve", temperature=0)
        self.customer: dict[str, object] | None = None
        self.arms: dict[str, object] | None = None
        self.response: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def client(ctx: Ctx) -> TestClient:
    workspace = make_desk_workspace(ctx.root / "workspace", repeats=2)
    first = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(found, GraderContext), found
    app = create_app(
        found,
        sealed_token=TOKEN,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
    )
    return TestClient(app)


def headers(found: dict[str, Any] | None) -> dict[str, Any]:
    assert found is not None
    return dict(found.get("params", {}).get("extra_headers") or {})


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"'))
def desk_workspace(ctx: Ctx) -> None:
    ctx.module = module


@given("a workspace whose pack declares processes")
def with_processes(ctx: Ctx) -> None:
    ctx.module = triage_module


@given(parsers.parse('a request whose resolve endpoint already sends the header "{name}: {value}"'))
def own_header(ctx: Ctx, name: str, value: str) -> None:
    ctx.resolve = endpoint("agent.robin.resolve", temperature=0, extra_headers={name: value})


@given(parsers.parse('a customer simulator endpoint for "{department}"'))
def customer(ctx: Ctx, department: str) -> None:
    ctx.customer = endpoint(f"customer.{department}", temperature=0)


@given("arms with their own resolve endpoints")
def own_models(ctx: Ctx) -> None:
    ctx.arms = {
        "candidate": {
            "context": context("Cancel."),
            "models": {"resolve": endpoint("agent.robin.resolve", temperature=0.5)},
        },
        "incumbent": {
            "context": context("Wait."),
            "models": {"resolve": endpoint("agent.robin.resolve", temperature=0)},
        },
    }


# --- When ----------------------------------------------------------------------------------


@when("the grader runs the sealed evidence")
def sealed_evidence(ctx: Ctx) -> None:
    body: dict[str, object] = {
        "agent": {
            "id": "robin",
            "name": "Robin",
            "role_card": "Desk agent.",
            "harness": HARNESS,
            "modules": ["resolve"],
        },
        "models": {"resolve": ctx.resolve},
        "customers": {"desk": ctx.customer},
        "tools": {"desk": {"mcp_url": "http://env.invalid/mcp/desk"}},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
        **(
            {"arms": ctx.arms}
            if ctx.arms is not None
            else {"candidate": context("Cancel."), "incumbent": context("Wait.")}
        ),
    }
    ctx.response = client(ctx).post("/gate/sealed", json=body)


@when("the grader runs sealed triage for both arms")
def sealed_triage(ctx: Ctx) -> None:
    model = endpoint("agent.robin.triage", temperature=0)
    body = {
        "agent": "robin",
        "departments": ["desk"],
        "arms": {
            "candidate": {"model": model, "instructions": "candidate"},
            "incumbent": {"model": model, "instructions": "incumbent"},
        },
        "customers": {"desk": ctx.customer},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
    }
    ctx.response = client(ctx).post("/gate/sealed/triage", json=body)


# --- Then ----------------------------------------------------------------------------------


def answered(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text


@then(
    parsers.parse(
        "every resolve endpoint the rollout received carries the sealed header and "
        '"{name}: {value}"'
    )
)
def resolve_marked_with(ctx: Ctx, name: str, value: str) -> None:
    answered(ctx)
    assert ctx.services.models
    for found in ctx.services.models:
        assert headers(found) == {name: value, SEALED_HEADER: "true"}
        assert found["params"]["temperature"] == 0


@then("every resolve endpoint the rollout received carries the sealed header")
def resolve_marked(ctx: Ctx) -> None:
    answered(ctx)
    assert ctx.services.models
    assert all(headers(found).get(SEALED_HEADER) == "true" for found in ctx.services.models)
    temperatures = {found["params"]["temperature"] for found in ctx.services.models}
    assert temperatures == ({0, 0.5} if ctx.arms is not None else {0})


@then("every customer endpoint the env runtime received carries the sealed header")
def customer_marked(ctx: Ctx) -> None:
    answered(ctx)
    assert ctx.services.customers
    assert all(headers(found).get(SEALED_HEADER) == "true" for found in ctx.services.customers)


@then("every triage endpoint the rollout received carries the sealed header")
def triage_marked(ctx: Ctx) -> None:
    answered(ctx)
    assert ctx.services.triage
    assert all(headers(found).get(SEALED_HEADER) == "true" for found in ctx.services.triage)


@then("every episode request the rollout received is marked sealed")
def episodes_marked(ctx: Ctx) -> None:
    answered(ctx)
    assert ctx.services.marks
    assert all(mark is True for mark in ctx.services.marks), ctx.services.marks
