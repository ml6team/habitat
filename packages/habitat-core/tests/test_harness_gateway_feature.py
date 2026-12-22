"""Step definitions for features/harness_gateway.feature (design note 160, stages A and B)."""

import hashlib
import json
from itertools import product
from typing import Any

import jsonschema
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.gateway import (
    AGENT_HEADER,
    GATEWAY_HEADER,
    HARNESS_AGENTS,
    HARNESS_TARGETS,
    GatewayPlan,
    GatewayTargets,
    KeyGrant,
    harness_key_name,
    harness_target,
    key_names,
    may_call_harness,
    model_key_name,
    plan,
    render,
    tool_key_name,
)
from habitat_core.problems import Problem

from .test_gateway_feature import ENDPOINTS, EXPIRES, SCHEMA
from .workspaces import reference_tool_lock, reference_workspace

scenarios("harness_gateway.feature")

SERVERS = {
    "interactions": "http://dataset-interactions:8080",
    "traces": "http://dataset-traces:8080",
    "metrics": "http://dataset-metrics:8080",
    "memory": "http://dataset-memory:8080",
    "workshop": "http://learn-harness:8080",
    "lab": "http://learn-harness:8080",
}
TOKEN_FILE = "/run/secrets/gateway-token"
HARNESS_TOKEN_FILE = "/run/secrets/harness-token"
JUDGING = "10.231.7.0/24"
# Every tool a server of the harness offers (note 159 §4), and one no server offers.
TOOLS = (
    "search", "get", "schema", "list", "query", "measure", "budget",
    "read", "remember", "edit", "index", "report", "no_such_tool",
    "configuration", "optimise_instructions", "tune_harness", "write_plugin",
    "search_environment", "screen", "check",
    "observe", "diagnose", "review", "plan", "implement", "trial", "run_loop", "continue_plan",
    "revise_strategy", "end_experiment_run", "stop", "state",
)  # fmt: skip
EVERY_TARGET = (
    "interactions", "traces", "metrics", "memory", "memory-tracker", "memory-lab",
    "workshop", "lab", "retail", "airline",
)  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.workspace = reference_workspace()
        self.keys: dict[str, str] = {
            name: f"hab-test-{hashlib.sha256(name.encode()).hexdigest()[:24]}"
            for name in key_names(self.workspace)
        }
        self.result: GatewayPlan | tuple[Problem, ...] | None = None
        self.config: dict[str, Any] = {}
        self.text = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def build(
    ctx: Ctx, harness: dict[str, str] | None, harness_token: str | None = HARNESS_TOKEN_FILE
) -> GatewayPlan | tuple[Problem, ...]:
    return plan(
        ctx.workspace,
        profile="local",
        run="run-1",
        expires_at=EXPIRES,
        keys=ctx.keys,
        endpoints=ENDPOINTS,
        targets=GatewayTargets(
            env_url="http://env:8080",
            collector="otel-collector:4317",
            env_token_file=TOKEN_FILE,
            judging=JUDGING,
            environment="commerce-demo",
            harness=harness,
            harness_token_file=harness_token if harness is not None else None,
        ),
        tools=reference_tool_lock(),
        canary="hab-test-canary",
    )


def rendered(ctx: Ctx, harness: dict[str, str] | None) -> str:
    result = build(ctx, harness)
    assert isinstance(result, GatewayPlan), result
    ctx.result = result
    return render(result)


def is_harness_rule(rule: dict[str, str]) -> bool:
    return "harness." in rule["allow"]


def harness_names() -> set[str]:
    return {target.name for target in HARNESS_TARGETS}


def mcp(ctx: Ctx) -> dict[str, Any]:
    return ctx.config["mcp"]


def route(ctx: Ctx) -> dict[str, Any]:
    """The harness listener's one route."""
    (found,) = ctx.config["routes"]
    return found


def backend(ctx: Ctx) -> dict[str, Any]:
    (found,) = route(ctx)["backends"]
    assert set(found) == {"mcp"}
    return found["mcp"]


def harness_entries(ctx: Ctx) -> list[dict[str, Any]]:
    keys = route(ctx)["policies"]["apiKey"]["keys"] if "routes" in ctx.config else []
    return [k for k in keys if k["metadata"]["name"].startswith("tools.harness.")]


def credential(file: str) -> dict[str, Any]:
    return {
        "backendAuth": {
            "key": {"value": {"file": file}, "location": {"header": {"name": GATEWAY_HEADER}}}
        }
    }


@given("the reference workspace and its generated keys")
def reference(ctx: Ctx) -> None:
    assert ctx.workspace.agents
    assert ctx.keys


@when("the gateway configuration is rendered with no harness server named")
def render_without(ctx: Ctx) -> None:
    ctx.text = rendered(ctx, None)
    ctx.config = json.loads(ctx.text)


@when("the gateway configuration is rendered with the harness servers named")
def render_with(ctx: Ctx) -> None:
    ctx.text = rendered(ctx, SERVERS)
    ctx.config = json.loads(ctx.text)


@then("it holds no harness target, no harness key and no harness rule")
def nothing_of_the_harness(ctx: Ctx) -> None:
    assert isinstance(ctx.result, GatewayPlan)
    assert ctx.result.harness_keys == ()
    assert not harness_names() & {t["name"] for t in mcp(ctx)["targets"]}
    assert harness_entries(ctx) == []
    assert "routes" not in ctx.config
    assert set(ctx.config["gateways"]) == {"llm", "mcp"}
    assert not any(is_harness_rule(r) for r in mcp(ctx)["policies"]["mcpAuthorization"]["rules"])
    assert "harness" not in ctx.text
    assert not any(ctx.keys[harness_key_name(a)] in ctx.text for a in HARNESS_AGENTS)


@then(
    "it is the configuration with the harness servers named, less the harness's gateway and "
    "its route"
)
def same_less_the_harness(ctx: Ctx) -> None:
    """Byte for byte: what the harness adds is one gateway and one route and nothing else."""
    without = ctx.text
    stripped = json.loads(rendered(ctx, SERVERS))
    del stripped["routes"]
    del stripped["gateways"]["harness"]
    from habitat_core.canonical import canonical_json

    assert canonical_json(stripped) + "\n" == without


@then(
    parsers.parse(
        'the key names hold "{a}", "{b}", "{c}", "{d}" and "{e}"',
    )
)
def five_keys(ctx: Ctx, a: str, b: str, c: str, d: str, e: str) -> None:
    names = key_names(ctx.workspace)
    assert {a, b, c, d, e} <= set(names)
    assert {a, b, c, d, e} == {harness_key_name(agent) for agent in HARNESS_AGENTS}
    assert len(names) == len(set(names))


@then("they still hold a key for each role and a tool key for each agent")
def the_others(ctx: Ctx) -> None:
    names = set(key_names(ctx.workspace))
    assert {model_key_name(role) for role in ctx.workspace.models.roles} <= names
    assert {tool_key_name(agent.id) for agent in ctx.workspace.agents} <= names
    # The harness's five keys, and the intake key of the `adapters` server (note 163 §7).
    assert len(names) == len(ctx.workspace.models.roles) + len(ctx.workspace.agents) + 5 + 1


@given(parsers.parse('the generated keys lack "{name}"'))
def lacking(ctx: Ctx, name: str) -> None:
    del ctx.keys[name]


@when("the gateway plan is built with the harness servers named")
def build_with(ctx: Ctx) -> None:
    ctx.result = build(ctx, SERVERS)


@when(parsers.parse('the gateway plan is built with the harness servers "{named}"'))
def build_named(ctx: Ctx, named: str) -> None:
    servers = dict(item.split("=", 1) for item in named.split(","))
    ctx.result = build(ctx, servers)


@when("the gateway plan is built with the harness servers named and no credential file for them")
def build_without_credential(ctx: Ctx) -> None:
    ctx.result = build(ctx, SERVERS, harness_token=None)


@then(parsers.parse('it is refused: "{message}"'))
def refused(ctx: Ctx, message: str) -> None:
    assert isinstance(ctx.result, tuple), ctx.result
    assert any(message in problem.message for problem in ctx.result), ctx.result


@then("the pinned gateway's schema accepts it")
def schema_accepts(ctx: Ctx) -> None:
    jsonschema.validate(ctx.config, SCHEMA)


@then(
    parsers.parse(
        'it holds a gateway "{name}" on port {port:d} beside the model listener\'s and the '
        "departments'"
    )
)
def gateway_of_its_own(ctx: Ctx, name: str, port: int) -> None:
    assert ctx.config["gateways"] == {
        "llm": {"port": 4000},
        "mcp": {"port": 3000},
        name: {"port": port},
    }
    assert ctx.config["mcp"]["gateways"] == "mcp"
    assert ctx.config["llm"]["gateways"] == "llm"


@then(
    parsers.parse(
        'one route is attached to it, which answers at "{path}" with a stateless MCP backend '
        "that always prefixes"
    )
)
def one_route(ctx: Ctx, path: str) -> None:
    found = route(ctx)
    assert found["gateways"] == "harness"
    assert found["matches"] == [{"path": {"exact": path}}]
    assert backend(ctx)["statefulMode"] == "stateless" == mcp(ctx)["statefulMode"]
    assert backend(ctx)["prefixMode"] == "always" == mcp(ctx)["prefixMode"]
    # `failClosed` is the default on both: neither names another.
    assert "failureMode" not in backend(ctx)
    assert "failureMode" not in mcp(ctx)


@then(
    "the route's expiry, canary and judging rules and its caller header are the departments' "
    "listener's"
)
def same_policies(ctx: Ctx) -> None:
    mine, theirs = route(ctx)["policies"], mcp(ctx)["policies"]
    assert set(mine) == set(theirs) == {
        "apiKey", "authorization", "transformations", "mcpAuthorization",
    }  # fmt: skip
    assert len(theirs["authorization"]["rules"]) == 3
    assert JUDGING in json.dumps(theirs["authorization"])
    assert mine["authorization"] == theirs["authorization"]
    assert mine["transformations"] == theirs["transformations"]
    assert mine["transformations"] == {"request": {"set": {AGENT_HEADER: "apiKey.role"}}}
    for policy in (mine["apiKey"], theirs["apiKey"]):
        assert policy["mode"] == "strict"
        assert policy["location"] == {"header": {"name": "authorization", "prefix": "Bearer "}}


@then(
    "the departments' listener holds the departments' targets, the agents' tool keys and the "
    "canary, and the departments' rules alone"
)
def departments_alone(ctx: Ctx) -> None:
    without = json.loads(rendered(ctx, None))
    assert mcp(ctx) == without["mcp"]
    departments = sorted(d.id.replace("_", "-") for d in ctx.workspace.org.departments)
    assert [t["name"] for t in mcp(ctx)["targets"]] == departments
    names = {k["metadata"]["name"] for k in mcp(ctx)["policies"]["apiKey"]["keys"]}
    assert names == {*(tool_key_name(a.id) for a in ctx.workspace.agents), "canary"}
    assert not any(is_harness_rule(r) for r in mcp(ctx)["policies"]["mcpAuthorization"]["rules"])
    assert "harness" not in json.dumps(mcp(ctx))


@then("the harness listener's targets are:")
def targets_hold(ctx: Ctx, datatable: list[list[str]]) -> None:
    wanted = [(target, host) for target, host in datatable[1:]]
    assert [(t["name"], t["mcp"]["host"]) for t in backend(ctx)["targets"]] == wanted
    assert {name for name, _ in wanted} == harness_names()


@then(
    "each harness target sends the harness's credential file in the gateway's header and "
    "never the env runtime's"
)
def backend_auth(ctx: Ctx) -> None:
    found = backend(ctx)["targets"]
    assert len(found) == 8
    for target in found:
        assert target["policies"] == credential(HARNESS_TOKEN_FILE)
    assert TOKEN_FILE not in json.dumps(ctx.config["routes"])


@then("each department's target sends the env runtime's credential file and never the harness's")
def department_auth(ctx: Ctx) -> None:
    assert mcp(ctx)["targets"]
    for target in mcp(ctx)["targets"]:
        assert target["policies"] == credential(TOKEN_FILE)
    assert HARNESS_TOKEN_FILE not in json.dumps(mcp(ctx))


@then(
    "the harness listener holds a key entry for each of the five harness keys, by its hash, "
    "and the canary's"
)
def five_entries(ctx: Ctx) -> None:
    entries = {e["metadata"]["name"]: e for e in harness_entries(ctx)}
    assert set(entries) == {harness_key_name(agent) for agent in HARNESS_AGENTS}
    every = route(ctx)["policies"]["apiKey"]["keys"]
    (canary,) = [k for k in every if k not in entries.values()]
    assert canary["metadata"]["canary"] == "true"
    assert canary in mcp(ctx)["policies"]["apiKey"]["keys"]
    for name, entry in entries.items():
        digest = hashlib.sha256(ctx.keys[name].encode()).hexdigest()
        assert entry["keyHash"] == f"sha256:{digest}"
        assert "allowedModels" not in entry
        assert "budgets" not in entry


@then('each has its role "harness.<agent>", no badge, the run and the run\'s expiry')
def entry_metadata(ctx: Ctx) -> None:
    for agent in HARNESS_AGENTS:
        (entry,) = [
            e for e in harness_entries(ctx) if e["metadata"]["name"] == harness_key_name(agent)
        ]
        assert entry["metadata"] == {
            "name": harness_key_name(agent),
            "role": f"harness.{agent}",
            "badges": ",",
            "run": "run-1",
            "expiresAt": EXPIRES,
        }


@then("the model listener and the departments' listener hold none of them")
def not_on_the_model_listener(ctx: Ctx) -> None:
    for listener in ("llm", "mcp"):
        keys = ctx.config[listener]["policies"]["apiKey"]["keys"]
        assert keys
        assert not any(k["metadata"]["role"].startswith("harness.") for k in keys)


@then("no key's value is in the configuration")
def no_key_value(ctx: Ctx) -> None:
    assert not any(value in ctx.text for value in ctx.keys.values())


@then("the harness rules are:")
def harness_rules(ctx: Ctx, datatable: list[list[str]]) -> None:
    wanted = [row[0].replace("\\|", "|") for row in datatable[1:]]
    rules = route(ctx)["policies"]["mcpAuthorization"]["rules"]
    assert [r["allow"] for r in rules] == wanted
    assert all(set(r) == {"allow"} and is_harness_rule(r) for r in rules)


@then("the departments' rules are the ones rendered without the harness")
def department_rules(ctx: Ctx) -> None:
    rules = mcp(ctx)["policies"]["mcpAuthorization"]["rules"]
    without = json.loads(rendered(ctx, None))["mcp"]["policies"]["mcpAuthorization"]["rules"]
    assert without
    assert rules == without


@then("the check allows exactly:")
def check_allows(datatable: list[list[str]]) -> None:
    table = {
        role: ({t.strip() for t in targets.split(",")}, {t.strip() for t in tools.split(",")})
        for role, targets, tools in datatable[1:]
    }
    assert set(table) == {f"harness.{agent}" for agent in HARNESS_AGENTS}
    for role, target, tool in product(table, EVERY_TARGET, TOOLS):
        targets, tools = table[role]
        wanted = target in targets and (tools == {"any"} or tool in tools)
        assert may_call_harness(role, target, tool) is wanted, (role, target, tool)


@then("it allows no department agent's role, no model role and no unknown role anything")
def others_denied(ctx: Ctx) -> None:
    roles = [
        *(f"agent.{agent.id}" for agent in ctx.workspace.agents),
        *ctx.workspace.models.roles,
        "harness.nobody", "harness.", "canary", "control", "tracker", "",
    ]  # fmt: skip
    for role, target, tool in product(roles, EVERY_TARGET, TOOLS):
        assert not may_call_harness(role, target, tool), (role, target, tool)


@then("a harness key may call no department's tool")
def no_department(ctx: Ctx) -> None:
    result = build(ctx, SERVERS)
    assert isinstance(result, GatewayPlan)
    assert len(result.harness_keys) == 5
    for key, department in product(result.harness_keys, result.departments):
        assert isinstance(key, KeyGrant)
        assert key.badges == ()
        assert not result.may_call(key, department)
    # And no department's rule can match a key without that department's badge.
    for department in result.departments:
        assert f",{department}," not in result.harness_keys[0].badges_metadata


@then(
    parsers.parse(
        'the target of "memory" is "memory-tracker" for "tracker", "memory-lab" for "lab" and '
        '"memory" for "diagnostic" and "performance"'
    )
)
def memory_targets() -> None:
    assert harness_target("tracker", "memory") == "memory-tracker"
    assert harness_target("lab", "memory") == "memory-lab"
    assert harness_target("diagnostic", "memory") == "memory"
    assert harness_target("performance", "memory") == "memory"
    assert harness_target("control", "memory") == "memory-tracker"


@then('the target of "interactions" is "interactions" for every agent and none for "control"')
def reading_targets() -> None:
    for agent in ("lab", "diagnostic", "performance", "tracker"):
        for server in ("interactions", "traces", "metrics"):
            assert harness_target(agent, server) == server
    assert harness_target("control", "interactions") is None


@then('the target of "workshop" is "workshop" for "performance" and none for every other caller')
def workshop_target() -> None:
    assert harness_target("performance", "workshop") == "workshop"
    for agent in ("lab", "diagnostic", "tracker", "control"):
        assert harness_target(agent, "workshop") is None


@then('the target of "lab" is "lab" for "lab" and none for every other caller')
def lab_target() -> None:
    """B160.52: the moves' server is the lab agent's alone."""
    assert harness_target("lab", "lab") == "lab"
    for agent in ("diagnostic", "performance", "tracker", "control"):
        assert harness_target(agent, "lab") is None


@then(
    "the tracing policy records the caller's role, the tool's arguments and result, and the "
    "environment as a constant"
)
def tracing(ctx: Ctx) -> None:
    attributes = ctx.config["frontendPolicies"]["tracing"]["attributes"]
    assert ctx.config["frontendPolicies"]["tracing"]["randomSampling"] == "true"
    assert attributes["habitat.role"] == "apiKey.role"
    assert attributes["gen_ai.tool.call.arguments"] == "mcp.tool.arguments"
    assert attributes["gen_ai.tool.call.result"] == "mcp.tool.result"
    assert attributes["habitat.environment"] == '"commerce-demo"'


@then("the access log records the caller's role")
def access_log(ctx: Ctx) -> None:
    assert ctx.config["frontendPolicies"]["accessLog"]["add"]["habitat.role"] == "apiKey.role"
