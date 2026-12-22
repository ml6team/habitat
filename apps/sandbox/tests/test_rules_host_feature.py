"""Step definitions for features/rules_host.feature (design note 026).

The offline scenarios call the worker's `rules` entry point in this process with fixture
source written here; the `docker` scenario runs the same entry point under runsc.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

import habitat_sandbox.worker
from habitat_sandbox.core import Mount, SandboxSpec
from habitat_sandbox.shell.docker import DockerSandbox
from habitat_sandbox.worker import rules

from .strategies import TEST_IMAGE

scenarios("rules_host.feature")

WORKER_TARGET = "/opt/habitat/worker.py"
CANCEL = {"name": "cancel", "kwargs": {"order": "o1"}}

BLOCKS_CANCEL = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        if action.name == "cancel":
            return Blocked(reason="cancellations are paused")
        return action

    def filter_observation(self, obs, env_state):
        return obs
"""
DELETES_FIRST = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        first = sorted(env_state["orders"])[0]
        del env_state["orders"][first]
        return action
"""
DRAWS = """
import random

class _Rules(Rules):
    def filter_action(self, action, env_state):
        if random.random() < 0.5:
            return Blocked(reason="flaky")
        return action
"""
NO_RULES = "class Other:\n    pass\n"
NETWORK = """
import socket

class _Rules(Rules):
    def filter_action(self, action, env_state):
        socket.create_connection(("1.1.1.1", 53), timeout=2)
        return action
"""


@dataclass
class Ctx:
    source: str = ""
    responses: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def call(source: str, state: object, draw: int = 0, op: str = "call") -> dict[str, Any]:
    payload = {
        "op": op,
        "source": source,
        "hook": "filter_action",
        "action": CANCEL,
        "state": state,
        "draw": draw,
    }
    found: dict[str, Any] = json.loads(rules(json.dumps(payload).encode()))
    return found


@given(
    "rules source that subclasses Rules with filter_action and filter_observation, "
    "without importing them"
)
def blocks_cancel(ctx: Ctx) -> None:
    ctx.source = BLOCKS_CANCEL


@given("rules source whose filter_action deletes the first order in the state it sees")
def deletes_first(ctx: Ctx) -> None:
    ctx.source = DELETES_FIRST


@given("rules source that blocks when random draws below 0.5")
def draws(ctx: Ctx) -> None:
    ctx.source = DRAWS


@given("rules source that defines no _Rules class")
def no_rules(ctx: Ctx) -> None:
    ctx.source = NO_RULES


@given("rules source whose filter_action tries to open a network connection")
def network(ctx: Ctx) -> None:
    ctx.source = NETWORK


@when("the worker loads it")
def loads(ctx: Ctx) -> None:
    ctx.responses.append(call(ctx.source, None, op="load"))


@when("the worker calls filter_action on a cancel")
def calls_on_cancel(ctx: Ctx) -> None:
    ctx.responses.append(call(ctx.source, {"orders": {"o1": "pending"}}))


@when("the worker calls filter_action with a state of two orders")
def calls_with_two(ctx: Ctx) -> None:
    ctx.responses.append(call(ctx.source, {"orders": {"o1": "pending", "o2": "pending"}}))


@when("the worker calls filter_action twice with the same draw seed")
def calls_twice(ctx: Ctx) -> None:
    for _ in range(2):
        ctx.responses.append(call(ctx.source, {}, draw=11))


@when("the worker calls filter_action under runsc")
def calls_under_runsc(ctx: Ctx, test_image: str) -> None:
    worker_file = str(Path(habitat_sandbox.worker.__file__).resolve())
    spec = SandboxSpec(
        image=TEST_IMAGE,
        runtime="runsc",
        ro_mounts=(Mount(source=worker_file, target=WORKER_TARGET),),
        worker_command=("python", "-I", WORKER_TARGET),
    )
    payload = {"op": "call", "source": ctx.source, "hook": "filter_action", "action": CANCEL}
    result = DockerSandbox(spec=spec).call("rules", json.dumps({**payload, "state": {}}).encode())
    assert result.outcome == "ok", result.stderr_tail
    assert result.runtime == "runsc"
    ctx.responses.append(json.loads(result.stdout))


def last(ctx: Ctx) -> dict[str, Any]:
    assert ctx.responses
    return ctx.responses[-1]


@then(parsers.parse('it reports the hooks "{first}" and "{second}"'))
def reports_hooks(ctx: Ctx, first: str, second: str) -> None:
    assert last(ctx)["hooks"] == [first, second]
    assert last(ctx)["error"] is None


@then("the decision is blocked with the rule's reason")
def blocked(ctx: Ctx) -> None:
    assert last(ctx)["decision"] == {"action": "block", "reason": "cancellations are paused"}


@then("the returned copy has one order")
def one_order(ctx: Ctx) -> None:
    assert last(ctx)["state"] == {"orders": {"o2": "pending"}}


@then("the decision is to pass")
def passes(ctx: Ctx) -> None:
    assert last(ctx)["decision"] == {"action": "pass"}


@then("both decisions are equal")
def equal(ctx: Ctx) -> None:
    first, second = ctx.responses
    assert first["decision"] == second["decision"]


@then("it reports a load error")
def load_error(ctx: Ctx) -> None:
    assert str(last(ctx)["error"]).startswith("load:")
    assert last(ctx)["hooks"] == []


@then("the decision is to pass with the hook's error reported")
def pass_with_error(ctx: Ctx) -> None:
    assert last(ctx)["decision"] == {"action": "pass"}
    assert last(ctx)["error"]
