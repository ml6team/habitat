"""Step definitions for features/intake_gateway.feature (design note 163 §7, B163.11): the
`adapters` server is the intake role's alone, and the intake key reaches no harness server."""

import json
from typing import Any

import jsonschema
import pytest
from pytest_bdd import given, parsers, scenarios, then

from habitat_core.gateway import (
    HARNESS_AGENTS,
    HARNESS_TARGETS,
    harness_role,
    may_call_harness,
)

from .test_gateway_feature import SCHEMA
from .test_harness_gateway_feature import SERVERS, TOOLS, Ctx, rendered

scenarios("intake_gateway.feature")

ADAPTER_TOOLS = (
    "contract", "sources", "profile", "sample", "try", "save", "propose", "adapters", "load",
)  # fmt: skip
WITH_ADAPTERS = {**SERVERS, "adapters": "http://dataset-adapters:8080"}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@then(parsers.parse('no role of the harness\'s agents may call any tool of the target "{target}"'))
def _(target: str) -> None:
    for agent in HARNESS_AGENTS:
        for tool in (*ADAPTER_TOOLS, *TOOLS):
            assert not may_call_harness(harness_role(agent), target, tool), (agent, tool)


@then(parsers.parse('the role "{role}" may call every tool of the target "{target}"'))
def _(role: str, target: str) -> None:
    assert all(may_call_harness(role, target, tool) for tool in ADAPTER_TOOLS)


@then(parsers.parse('the role "{role}" may call no tool of any other harness target'))
def _(role: str) -> None:
    for target in HARNESS_TARGETS:
        for tool in (*ADAPTER_TOOLS, *TOOLS):
            assert not may_call_harness(role, target.name, tool), (target.name, tool)


@given("a render with the harness servers and the adapters server named")
def _(ctx: Ctx) -> None:
    ctx.text = rendered(ctx, WITH_ADAPTERS)
    ctx.config = json.loads(ctx.text)
    jsonschema.validate(ctx.config, SCHEMA)


def _route(ctx: Ctx) -> dict[str, Any]:
    (found,) = ctx.config["routes"]
    return found


@then(
    parsers.parse(
        'the configuration holds a target "{target}" whose rule names the intake role alone'
    )
)
def _(ctx: Ctx, target: str) -> None:
    (backend,) = _route(ctx)["backends"]
    names = [t["name"] for t in backend["mcp"]["targets"]]
    assert names == [*(t.name for t in HARNESS_TARGETS), target]
    (found,) = [t for t in backend["mcp"]["targets"] if t["name"] == target]
    assert found["mcp"]["host"] == "http://dataset-adapters:8080/mcp"
    rules = _route(ctx)["policies"]["mcpAuthorization"]["rules"]
    naming = [r["allow"] for r in rules if f'"{target}"' in r["allow"]]
    assert naming == [f'mcp.tool.target == "{target}" && apiKey.role in ["harness.intake"]']
    others = [r["allow"] for r in rules if r["allow"] not in naming]
    assert all("harness.intake" not in rule for rule in others)


@then(parsers.parse('a key entry "{name}" whose only role is the intake role'))
def _(ctx: Ctx, name: str) -> None:
    keys = _route(ctx)["policies"]["apiKey"]["keys"]
    found = [k for k in keys if k["metadata"]["name"] == name]
    assert len(found) == 1
    assert found[0]["metadata"]["role"] == "harness.intake"
    harness_only = {k["metadata"]["role"] for k in keys if k["metadata"]["name"] != name}
    assert "harness.intake" not in harness_only
