"""Step definitions for features/sessions.feature (design note 108 §5, §8).

B108.14: the workspace's version 2 suites run through the worker's `plugin` entry point
(operation `test`), with the commerce-demo constitution's suites; the candidate answers from a child
interpreter while the runner judges. B108.13 offline: a pool worker runs as a subprocess on a
short socket directory and the dispatcher's HTTP API drives a session over its one connection.
B108.13 under the `docker` marker: the native backend's session container, under the runtime
`HABITAT_SANDBOX_RUNTIME` names (gVisor unless `runc` is configured).
"""

import json
import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core import plugin_rules
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sandbox import plugin_suite
from habitat_sandbox.api import create_app, spec_from_environ
from habitat_sandbox.shell.docker import DockerSandbox, docker_sessions
from habitat_sandbox.shell.pool import PoolSandbox
from habitat_sandbox.shell.sessions import SessionRegistry
from habitat_sandbox.worker import plugin

from .v2_support import (
    SUITES,
    PoolWorker,
    session_plugin,
    v2_plugin,
    workspace_plugin,
)

scenarios("sessions.feature")

COUNTER = """
CALLS = []


def on_call(event, state):
    CALLS.append(event["call"]["name"])
    return {"state": {"calls": len(CALLS), "seen": state.get("seen", 0) + 1}}
"""
COUNTER_MANIFEST = {"kind": "prerequisite_guard", "state_bytes": 1024}
UNSCRIPTED = """
def tools():
    return TOOLS


TOOLS = [
    {
        "name": "find_order",
        "description": (
            "Look a customer and one of their orders up in one call: the customer's email "
            "and the order id they gave. Returns their user id and the order's details."
        ),
        "parameters": {
            "type": "object",
            "properties": {"email": {"type": "string"}, "order_id": {"type": "string"}},
            "required": ["email", "order_id"],
        },
        "effect": "read",
    }
]


def run(event, state, broker):
    arguments = event["arguments"]
    user = broker.call("find_user_id_by_email", {"email": arguments["email"]})
    details = broker.call("get_user_details", {"user_id": user.get("content", "")})
    order = broker.call("get_order_details", {"order_id": arguments["order_id"]})
    if user.get("error") or order.get("error"):
        return {"content": user.get("content", "") or order.get("content", ""), "error": True}
    return {"content": "user_id: " + user["content"] + "\\norder: " + order["content"],
            "error": False}
"""
EMAIL = "sara.doe@example.com"
ORDER = "#W2611340"
DETAILS = '{"order_id": "#W2611340", "status": "pending"}'


@dataclass
class Ctx:
    request: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    report: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    worker: PoolWorker | None = None
    pool: PoolSandbox | None = None
    registry: SessionRegistry | None = None
    client: TestClient | None = None
    session: str = ""
    answers: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    containers: list[list[str]] = field(default_factory=lambda: list[list[str]]())
    closed: int = 0


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    context = Ctx()
    yield context
    if context.client is not None and context.session and not context.closed:
        context.client.delete(f"/sessions/{context.session}")
    if context.worker is not None:
        context.worker.stop()


# --- B108.14: the workspace's suites -------------------------------------------------------


@given(parsers.parse('the plugin "{name}" and its version 2 suite'))
def workspace(ctx: Ctx, name: str) -> None:
    ctx.request = workspace_plugin(name)
    assert plugin_suite.suite_files(SUITES, name), f"no suite for {name}"


def through_worker(ctx: Ctx, request: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_suite, "SUITES", SUITES)
    ctx.report = json.loads(plugin(json.dumps({"op": "test", **request}).encode()))


@when("the suite runs through the worker")
def suite_runs(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    through_worker(ctx, ctx.request, monkeypatch)


@then("every scenario passes")
def every_passes(ctx: Ctx) -> None:
    assert ctx.report["outcome"] == "passed", ctx.report
    assert ctx.report["passed"] is True
    assert ctx.report["cases"]
    assert all(c["passed"] for c in ctx.report["cases"]), ctx.report["cases"]
    files = plugin_suite.suite_files(SUITES, ctx.request["plugin"])
    assert ctx.report["suite"] == plugin_rules.suite_digest(files)


def scenarios_of(name: str) -> list[plugin_suite.Scenario]:
    files = plugin_suite.suite_files(SUITES, name)
    return [s for text in files.values() for s in plugin_suite.parse_feature(text.decode())]


@then("the cases cover a state before and after the hook and a refused write")
def covers_state(ctx: Ctx) -> None:
    found = scenarios_of(ctx.request["plugin"])

    def has(scenario: plugin_suite.Scenario, keyword: str, prefix: str) -> bool:
        return any(
            k == keyword and s.startswith(prefix)
            for k, s in zip(scenario.keywords, scenario.steps, strict=True)
        )

    before_after = [
        s.name for s in found if has(s, "Given", "the state is") and has(s, "Then", "the state is")
    ]
    refused_write = [
        s.name for s in found if has(s, "Given", "the tool") and "the call is refused" in s.steps
    ]
    assert before_after
    assert refused_write
    passed = {c["name"] for c in ctx.report["cases"] if c["passed"]}
    assert set(before_after) <= passed
    assert set(refused_write) <= passed


@then("a candidate that asks the cassette for an unscripted tool fails")
def unscripted_fails(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    mutant = {**ctx.request, "source": UNSCRIPTED}
    through_worker(ctx, mutant, monkeypatch)
    assert ctx.report["outcome"] == "failed", ctx.report
    failed = [c for c in ctx.report["cases"] if not c["passed"]]
    assert failed
    assert any("get_user_details" in c["detail"] for c in failed), failed


# --- B108.13 offline: a session through the pool's dispatcher -----------------------------


def open_session(ctx: Ctx, request: dict[str, Any]) -> None:
    ctx.worker = PoolWorker(wall=5.0)
    ctx.worker.start()
    ctx.pool = PoolSandbox(workers=(ctx.worker.path,), runtime="runc", acquire_s=5.0, wall_s=5.0)
    ctx.registry = ctx.pool.sessions
    client = TestClient(create_app(ctx.pool, "runc", sessions=ctx.registry))
    ctx.client = client
    response = client.post("/sessions", json={"plugins": [session_plugin(request)]})
    assert response.status_code == 201, response.text
    ctx.session = response.json()["session"]
    assert not ctx.worker.path.exists(), "the worker closed its listener on its one connection"


@given("a session over a plugin that counts its calls in a module-level list")
def counting_session(ctx: Ctx) -> None:
    ctx.request = v2_plugin("counter", COUNTER, COUNTER_MANIFEST)
    open_session(ctx, ctx.request)


def tool_call(name: str) -> dict[str, Any]:
    return {
        "call": {"name": name, "arguments": {}},
        "tool": {"name": name, "description": "", "parameters": {}, "kind": "read"},
        "history": [],
    }


@when("three hook calls run in the session")
def three_calls(ctx: Ctx) -> None:
    assert ctx.client is not None
    state: dict[str, Any] = {}
    for name in ("first", "second", "third"):
        body = {"plugin": "counter", "hook": "on_call", "event": tool_call(name), "state": state}
        response = ctx.client.post(f"/sessions/{ctx.session}/call", json=body)
        assert response.status_code == 200, response.text
        found = response.json()
        assert set(found) == {"done"}, found
        ctx.answers.append(found["done"])
        state = found["done"]["answer"]["state"]


@then("each call saw an empty list")
def fresh_each_time(ctx: Ctx) -> None:
    assert [a["error"] for a in ctx.answers] == [None, None, None], ctx.answers
    assert [a["answer"]["state"]["calls"] for a in ctx.answers] == [1, 1, 1]
    # The state the caller threads does cross calls; the module's list never does.
    assert [a["answer"]["state"]["seen"] for a in ctx.answers] == [1, 2, 3]
    assert all(isinstance(a["seconds"], float) for a in ctx.answers)


@then("the session answered the three calls over one connection")
def one_connection(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.worker is not None
    assert ctx.worker.process is not None
    # The worker removed its listener when the session connected: no second connection was
    # possible, yet three calls were answered; closing the session ends the worker.
    assert not ctx.worker.path.exists()
    assert ctx.worker.process.poll() is None
    response = ctx.client.delete(f"/sessions/{ctx.session}")
    assert response.status_code == 204
    ctx.closed = 1
    assert ctx.worker.process.wait(timeout=10) == 0
    again = ctx.client.post(
        f"/sessions/{ctx.session}/call",
        json={"plugin": "counter", "hook": "on_call", "event": tool_call("x"), "state": {}},
    )
    assert again.status_code == 410


@given(parsers.parse('a session over the composite tool "{name}"'))
def composite_session(ctx: Ctx, name: str) -> None:
    ctx.request = workspace_plugin(name)
    open_session(ctx, ctx.request)


@when(parsers.parse('the agent calls it and the session asks for "{tool}"'))
def composite_call(ctx: Ctx, tool: str) -> None:
    assert ctx.client is not None
    event = {"tool": "find_order", "arguments": {"email": EMAIL, "order_id": ORDER}, "history": []}
    body = {"plugin": "find_order", "hook": "run", "event": event, "state": {}}
    response = ctx.client.post(f"/sessions/{ctx.session}/call", json=body)
    assert response.status_code == 200, response.text
    assert response.json() == {"broker": {"tool": tool, "arguments": {"email": EMAIL}}}


@when("the broker's answer is sent back")
def first_answer(ctx: Ctx) -> None:
    assert ctx.client is not None
    response = ctx.client.post(
        f"/sessions/{ctx.session}/answer",
        json={"result": {"content": "sara_doe_496", "error": False}},
    )
    assert response.status_code == 200, response.text
    ctx.answers.append(response.json())


@then(parsers.parse('the session asks for "{tool}" next'))
def asks_next(ctx: Ctx, tool: str) -> None:
    assert ctx.answers[-1] == {"broker": {"tool": tool, "arguments": {"order_id": ORDER}}}


@then("after its answer the call's decision is the composite's content")
def composite_decision(ctx: Ctx) -> None:
    assert ctx.client is not None
    response = ctx.client.post(
        f"/sessions/{ctx.session}/answer", json={"result": {"content": DETAILS, "error": False}}
    )
    assert response.status_code == 200, response.text
    found = response.json()
    assert set(found) == {"done"}, found
    assert found["done"]["error"] is None
    cap = ctx.request["manifest"]["state_bytes"]
    decision = plugin_rules.answer_v2("run", found["done"]["answer"], cap)
    content = f"user_id: sara_doe_496\norder: {DETAILS}"
    assert decision == ("result", {"content": content, "error": False}, None)


# --- B108.13 under docker -------------------------------------------------------------------


@given("the docker backend under the configured runtime")
def docker_backend(ctx: Ctx, test_image: str) -> None:
    spec = spec_from_environ(os.environ)
    sandbox = DockerSandbox(spec=spec, allow_runc=spec.runtime == "runc")
    ctx.registry = docker_sessions(sandbox)
    ctx.client = TestClient(create_app(sandbox, spec.runtime, sessions=ctx.registry))


def session_containers(session: str) -> list[str]:
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=habitat-sbx-{session}", "-q", "--no-trunc"],
        capture_output=True,
        text=True,
        check=True,
    )
    return listed.stdout.split()


@when("a session runs three hook calls and closes")
def docker_session(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.request = v2_plugin("counter", COUNTER, COUNTER_MANIFEST)
    response = ctx.client.post("/sessions", json={"plugins": [session_plugin(ctx.request)]})
    assert response.status_code == 201, response.text
    ctx.session = response.json()["session"]
    ctx.containers.append(session_containers(ctx.session))
    three_calls(ctx)
    ctx.containers.append(session_containers(ctx.session))
    assert ctx.client.delete(f"/sessions/{ctx.session}").status_code == 204
    ctx.closed = 1


@then("one container served all three")
def one_container(ctx: Ctx) -> None:
    before, after = ctx.containers
    assert len(before) == 1, before
    assert before == after
    fresh_each_time(ctx)


@then("no container of the session is left")
def none_left(ctx: Ctx) -> None:
    assert session_containers(ctx.session) == []
