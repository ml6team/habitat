"""Step definitions for features/tool_grants.feature (design notes 076 and 077)."""

import json
from typing import Any

import pytest
from hypothesis import given as given_
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.gateway import (
    ACCESS_LOG_ATTRIBUTES,
    AGENT_HEADER,
    GATEWAY_HEADER,
    PAYLOAD_ATTRIBUTES,
    SESSION_ATTRIBUTE,
    TRACE_ATTRIBUTES,
    GatewayPlan,
    plan,
    render,
    target_name,
)
from habitat_core.problems import Problem
from habitat_core.tool_grants import ToolLock

from .test_gateway_feature import ENDPOINTS, EXPIRES, TARGETS, fake_keys
from .workspaces import reference_tool_lock, reference_workspace

scenarios("tool_grants.feature")

PAYLOAD_EXPRESSIONS = ("mcp.tool.arguments", "mcp.tool.result", "mcp.tool.error", "llm.prompt")
PAYLOAD_EXPRESSIONS += ("llm.completion",)


class Ctx:
    def __init__(self) -> None:
        self.workspace = reference_workspace()
        self.lock = reference_tool_lock()
        self.targets = TARGETS
        self.result: GatewayPlan | tuple[Problem, ...] | None = None
        self.rendered: dict[str, dict[str, Any]] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def build(ctx: Ctx, profile: str = "local") -> GatewayPlan | tuple[Problem, ...]:
    return plan(
        ctx.workspace,
        profile=profile,
        run="run-1",
        expires_at=EXPIRES,
        keys=fake_keys(ctx.workspace),
        endpoints=ENDPOINTS,
        targets=ctx.targets,
        tools=ctx.lock,
    )


def rendered(ctx: Ctx) -> dict[str, Any]:
    return ctx.rendered["local"]


def rules(config: dict[str, Any]) -> list[str]:
    return [r["allow"] for r in config["mcp"]["policies"]["mcpAuthorization"]["rules"]]


def with_departments(lock: ToolLock, departments: dict[str, tuple[str, ...]]) -> ToolLock:
    return lock.model_copy(update={"departments": departments})


@given("the reference workspace and its tool lock")
def reference(ctx: Ctx) -> None:
    assert set(ctx.lock.departments) == {d.id for d in ctx.workspace.org.departments}


@given(parsers.parse('a tool lock that leaves out the department "{department}"'))
def leaves_out(ctx: Ctx, department: str) -> None:
    kept = {d: t for d, t in ctx.lock.departments.items() if d != department}
    ctx.lock = with_departments(ctx.lock, kept)


@given(parsers.parse('a tool lock that also names the department "{department}"'))
def names_extra(ctx: Ctx, department: str) -> None:
    ctx.lock = with_departments(ctx.lock, {**ctx.lock.departments, department: ("dispense",)})


@given(parsers.parse('a tool lock that grants "{department}" every tool but "{tool}"'))
def all_but(ctx: Ctx, department: str, tool: str) -> None:
    assert tool in ctx.lock.departments[department]
    kept = tuple(t for t in ctx.lock.departments[department] if t != tool)
    ctx.lock = with_departments(ctx.lock, {**ctx.lock.departments, department: kept})


@given(parsers.parse('a tool lock that grants "{department}" no tools'))
def grants_none(ctx: Ctx, department: str) -> None:
    ctx.lock = with_departments(ctx.lock, {**ctx.lock.departments, department: ()})


@given(parsers.parse('the gateway\'s credential for the runtime is read from "{path}"'))
def credential_file(ctx: Ctx, path: str) -> None:
    ctx.targets = TARGETS.model_copy(update={"env_token_file": path})


@when("the gateway plan is built for the local profile")
def build_local(ctx: Ctx) -> None:
    ctx.result = build(ctx)


@when("the gateway configuration is rendered")
def render_local(ctx: Ctx) -> None:
    result = build(ctx)
    assert isinstance(result, GatewayPlan), result
    ctx.result = result
    ctx.rendered = {"local": json.loads(render(result))}


@when("the gateway configuration is rendered for every profile")
def render_all(ctx: Ctx) -> None:
    for profile in ctx.workspace.models.profiles:
        result = build(ctx, profile)
        assert isinstance(result, GatewayPlan), result
        ctx.rendered[profile] = json.loads(render(result))


@then(parsers.parse('it is refused, naming the department "{department}"'))
def refused(ctx: Ctx, department: str) -> None:
    assert isinstance(ctx.result, tuple), ctx.result
    assert any(p.code == "tool_lock" and department in p.message for p in ctx.result)


@then(
    parsers.parse(
        'the rule for "{department}" names exactly the locked tools and requires the '
        '"{badge}" badge'
    )
)
def rule_names_tools(ctx: Ctx, department: str, badge: str) -> None:
    target = target_name(department)
    found = [r for r in rules(rendered(ctx)) if f'mcp.tool.target == "{target}"' in r]
    # Design note 133: and Habitat's own `hand_over`, which only a team session takes.
    names = ", ".join(f'"{t}"' for t in (*ctx.lock.departments[department], "hand_over"))
    assert found == [
        f'mcp.tool.target == "{target}" && mcp.tool.name in [{names}] '
        f'&& apiKey.badges.contains(",{badge},")'
    ]


@then(parsers.parse('no rule allows "{tool}" on the "{department}" target'))
def no_rule_allows(ctx: Ctx, tool: str, department: str) -> None:
    target = f'mcp.tool.target == "{target_name(department)}"'
    assert not any(target in r and f'"{tool}"' in r for r in rules(rendered(ctx)))


@then(parsers.parse('no badge holder may call "{tool}" in "{department}"'))
def nobody_may_call(ctx: Ctx, tool: str, department: str) -> None:
    built = ctx.result
    assert isinstance(built, GatewayPlan)
    holders = [k for k in built.tool_keys if f",{department}," in k.badges_metadata]
    assert holders
    assert not any(built.may_call(k, department, tool) for k in holders)
    granted = ctx.lock.departments[department][0]
    assert all(built.may_call(k, department, granted) for k in holders)


@then(parsers.parse('no rule allows any tool on the "{department}" target'))
def no_rule_for_target(ctx: Ctx, department: str) -> None:
    target = f'mcp.tool.target == "{target_name(department)}"'
    assert not any(target in r for r in rules(rendered(ctx)))


@then("the tools route sets the agent header from the verified key's role")
def agent_header(ctx: Ctx) -> None:
    transformations = rendered(ctx)["mcp"]["policies"]["transformations"]
    assert transformations == {"request": {"set": {AGENT_HEADER: "apiKey.role"}}}


@then("every tools target sends the gateway's credential from that file in its own header")
def gateway_credential(ctx: Ctx) -> None:
    targets = rendered(ctx)["mcp"]["targets"]
    assert len(targets) == len(ctx.workspace.org.departments)
    for target in targets:
        assert target["policies"] == {
            "backendAuth": {
                "key": {
                    "value": {"file": "/run/secrets/gateway-token"},
                    "location": {"header": {"name": GATEWAY_HEADER}},
                }
            }
        }


def access_log_fields(config: dict[str, Any]) -> dict[str, str]:
    return config["frontendPolicies"]["accessLog"]["add"]


@then("no access log field carries tool arguments, results or error texts, prompts or completions")
def no_payload_in_access_log(ctx: Ctx) -> None:
    for config in ctx.rendered.values():
        fields = access_log_fields(config)
        assert not any(
            e in expression for expression in fields.values() for e in PAYLOAD_EXPRESSIONS
        )
        assert "otlp" in config["frontendPolicies"]["accessLog"]


@then("the tracing policy still records tool arguments and results, prompts and completions")
def payloads_in_traces(ctx: Ctx) -> None:
    for config in ctx.rendered.values():
        attributes = config["frontendPolicies"]["tracing"]["attributes"]
        # Note 067 adds the sealed mark beside the payloads, on the same tracing policy.
        assert attributes == dict(TRACE_ATTRIBUTES)
        assert all(attributes[name] == cel for name, cel in PAYLOAD_ATTRIBUTES)
        for expression in ("mcp.tool.arguments", "mcp.tool.result", "llm.prompt", "llm.completion"):
            assert expression in attributes.values()


@then("the tracing policy records the session from the call's metadata")
def session_attribute(ctx: Ctx) -> None:
    for config in ctx.rendered.values():
        attributes = config["frontendPolicies"]["tracing"]["attributes"]
        assert attributes[SESSION_ATTRIBUTE] == 'json(request.body).params._meta["habitat/session"]'


TOOL = st.from_regex(r"[a-z][a-z0-9_]{0,12}", fullmatch=True)


@then("for any lock and profile, the access log adds only the caller's role and the canary mark")
def access_log_property() -> None:
    workspace = reference_workspace()
    departments = tuple(d.id for d in workspace.org.departments)

    @settings(max_examples=30, deadline=None)
    @given_(
        grants=st.tuples(*(st.lists(TOOL, max_size=4, unique=True) for _ in departments)),
        profile=st.sampled_from(sorted(workspace.models.profiles)),
    )
    def check(grants: tuple[list[str], ...], profile: str) -> None:
        lock = ToolLock(
            version=0,
            departments={d: tuple(sorted(g)) for d, g in zip(departments, grants, strict=True)},
        )
        result = plan(
            workspace,
            profile=profile,
            run="run-1",
            expires_at=EXPIRES,
            keys=fake_keys(workspace),
            endpoints=ENDPOINTS,
            targets=TARGETS,
            tools=lock,
        )
        assert isinstance(result, GatewayPlan), result
        fields = access_log_fields(json.loads(render(result)))
        assert fields == dict(ACCESS_LOG_ATTRIBUTES)
        assert set(fields.values()) == {"apiKey.role", "apiKey.canary"}

    check()
