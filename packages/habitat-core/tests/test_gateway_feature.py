"""Step definitions for features/gateway_config.feature (design note 003)."""

import hashlib
import json
import subprocess
import time
import uuid
from collections.abc import Iterator

import httpx
import jsonschema
import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.gateway import (
    EXPIRY_RULE,
    PAYLOAD_ATTRIBUTES,
    TRACE_ATTRIBUTES,
    BackendEndpoint,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
    render,
    resolve_routes,
    to_verify,
)
from habitat_core.problems import Problem
from habitat_core.workspace import (
    BudgetsManifest,
    ModelsManifest,
    RawFile,
    Route,
    Workspace,
    validate_workspace,
)

from .workspaces import (
    REFERENCE,
    REPO,
    example_tool_lock,
    example_workspace,
    raw_reference,
    reference_tool_lock,
    reference_workspace,
)

SCHEMA = json.loads((REPO / "gateway" / "schema" / "config-v1.5.0.json").read_text())
# Far in the future, so the live scenario (B003.9) never meets an expired key.
EXPIRES = "2099-01-01T00:00:00Z"
ENDPOINTS = {
    "ollama": BackendEndpoint(base_url="http://host.docker.internal:11434/v1"),
    "fake": BackendEndpoint(base_url="http://fake-llm:8080/v1"),
    # Design note 124 §6: the workstation's llama-server processes on the host.
    **{
        name: BackendEndpoint(base_url=f"http://host.docker.internal:{port}/v1")
        for name, port in (
            ("llama_agent", 8081),
            ("llama_customer", 8082),
            ("llama_q2b", 8083),
            ("llama_q4b", 8084),
            ("llama_q9b", 8085),
            ("llama_q122b", 8086),
            # Design note 124, amendment: the workstation_fast profile's vLLM servers, through
            # the tunnel.
            ("ws_q4b", 8191),
            ("ws_e4b", 8192),
            ("ws_q2b", 8193),
            ("ws_e2b", 8194),
        )
    },
    # Design note 070: the project id is not a credential; agentgateway authenticates with
    # application default credentials in its own container.
    "vertex_eu": BackendEndpoint(project="habitat-fast-test", region="eu"),
}
TARGETS = GatewayTargets(env_url="http://env:8080", collector="otel-collector:4317")
SECRET_VALUES = ("sk-provider-should-never-appear", "AIzaProviderKeyShouldNeverAppear0000")

scenarios("gateway_config.feature")


def fake_keys(workspace: Workspace) -> dict[str, str]:
    return {
        name: f"hab-test-{hashlib.sha256(name.encode()).hexdigest()[:24]}"
        for name in key_names(workspace)
    }


class Ctx:
    def __init__(self) -> None:
        self.workspace = reference_workspace()
        self.profile = "local"
        self.result: GatewayPlan | tuple[Problem, ...] | None = None
        self.rendered: dict[str, str] = {}
        self.agent = "ava"
        self.raw_models: dict[str, object] = {}
        self.loaded: Workspace | tuple[Problem, ...] | None = None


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
        targets=TARGETS,
        tools=reference_tool_lock(),
    )


def built(ctx: Ctx) -> GatewayPlan:
    assert isinstance(ctx.result, GatewayPlan), ctx.result
    return ctx.result


def config(text: str) -> dict:  # type: ignore[type-arg]
    return json.loads(text)


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    assert ctx.workspace.models.roles


@when("the gateway configuration is rendered for every profile")
def render_all(ctx: Ctx) -> None:
    for profile in ctx.workspace.models.profiles:
        result = build(ctx, profile)
        assert isinstance(result, GatewayPlan), result
        ctx.rendered[profile] = render(result)


@then("no rendered configuration contains a credential value")
def no_credentials(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = fake_keys(ctx.workspace)
    for text in ctx.rendered.values():
        assert not any(value in text for value in SECRET_VALUES)
        assert not any(key in text for key in keys.values()), "plaintext virtual key rendered"
        jsonschema.validate(config(text), SCHEMA)


@then("every backend credential is a reference to an environment variable name")
def no_api_key_params(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        assert all(
            "apiKey" not in model.get("params", {}) for model in config(text)["llm"]["models"]
        )


@given("an agent without the bank badge")
def agent_without_bank(ctx: Ctx) -> None:
    ava = next(a for a in ctx.workspace.agents if a.id == "ava")
    assert "banking_knowledge" not in ava.badges


@when("the gateway plan is built for the local profile")
def build_local(ctx: Ctx) -> None:
    ctx.result = build(ctx)


@then("that agent may call no banking_knowledge tool")
def no_bank_tools(ctx: Ctx) -> None:
    key = next(k for k in built(ctx).tool_keys if k.role == "agent.ava")
    assert not built(ctx).may_call(key, "banking_knowledge")
    assert built(ctx).may_call(key, "retail")


@then("the rendered authorization rule denies it")
def rule_denies(ctx: Ctx) -> None:
    rules = config(render(built(ctx)))["mcp"]["policies"]["mcpAuthorization"]["rules"]
    bank = [r["allow"] for r in rules if '"banking-knowledge"' in r["allow"]]
    # Note 076: the rule also names the department's locked tools, one by one, and note 133
    # Habitat's own `hand_over`, which the env runtime takes only in a team session.
    locked = (*reference_tool_lock().departments["banking_knowledge"], "hand_over")
    names = ", ".join(f'"{t}"' for t in locked)
    assert names
    assert bank == [
        'mcp.tool.target == "banking-knowledge" '
        f"&& mcp.tool.name in [{names}] "
        '&& apiKey.badges.contains(",banking_knowledge,")'
    ]
    ava = next(k for k in built(ctx).tool_keys if k.role == "agent.ava")
    assert ",banking_knowledge," not in ava.badges_metadata


def profile_options(ctx: Ctx) -> tuple[str, ...]:
    """The local profile's model options (note 099), read from the manifest."""
    return tuple(sorted(ctx.workspace.models.options.get("local", {})))


@then(
    "the plan routes exactly the declared roles, each agent role's options, each customer "
    "role's simulators and each lab role's reachable lab runners"
)
def routes_exact(ctx: Ctx) -> None:
    # Note 099 amends B003.3: beside the declared roles, one route per agent role and option;
    # note 122 §2: one per customer role and simulator of the profile.
    options = profile_options(ctx)
    assert options
    simulators = sorted(ctx.workspace.models.simulators.get(ctx.profile, {}))
    assert simulators
    optioned = [
        f"{role}@{option}"
        for role in ctx.workspace.models.roles
        if role.startswith("agent.")
        for option in options
    ]
    pooled = [
        f"{role}@{member}"
        for role in ctx.workspace.models.roles
        if role.startswith("customer.")
        for member in simulators
    ]
    # Design note 142 amends B003.3: one route per lab role (`reflect.*`, `design.*`) and lab
    # runner whose backend the stack can reach (the bridge's address is unset here).
    models = ctx.workspace.models
    reachable = sorted(
        name
        for name, route in models.lab_runners.get(ctx.profile, {}).items()
        if models.backends[route.backend].kind == "anthropic" or route.backend in ENDPOINTS
    )
    lab = [
        f"{role}@{name}"
        for role in models.roles
        if role.startswith(("reflect.", "design."))
        for name in reachable
    ]
    assert tuple(sorted(r.role for r in built(ctx).routes)) == tuple(
        sorted((*models.roles, *optioned, *pooled, *lab))
    )


@given("a declared role that no route in the fast profile matches")
def fast_profile_gap(ctx: Ctx) -> None:
    models = ctx.workspace.models
    fast = {"agent.*": Route(backend="ollama", model="gemma4:e2b")}
    ctx.workspace = ctx.workspace.model_copy(
        update={
            "models": ModelsManifest.model_validate(
                {**models.model_dump(), "profiles": {**models.profiles, "fast": fast}}
            )
        }
    )


@when("the gateway plan is built for the fast profile")
def build_fast(ctx: Ctx) -> None:
    ctx.result = build(ctx, "fast")


@then("it is refused, naming the role and the profile")
def refused_role(ctx: Ctx) -> None:
    assert isinstance(ctx.result, tuple)
    assert any("customer.retail" in p.message and "fast" in p.message for p in ctx.result)


@then(parsers.parse('the keys of agent "{agent}" allow only that agent\'s own roles'))
def own_roles(ctx: Ctx, agent: str) -> None:
    keys = [k for k in built(ctx).model_keys if k.role.startswith(f"agent.{agent}.")]
    # Every declared role of the agent (its modules and, since Phase 4, its planning role).
    declared = {r for r in ctx.workspace.models.roles if r.startswith(f"agent.{agent}.")}
    assert {k.role for k in keys} == declared
    assert len(declared) == 3
    # Note 099: and the role's own options, served as `<role>@<option>`; no other model.
    options = profile_options(ctx)
    assert all(
        k.allowed_models == (k.role, *(f"{k.role}@{option}" for option in options)) for k in keys
    )


@then("none of those keys allows another agent's role or a judge role")
def no_other_roles(ctx: Ctx) -> None:
    for key in built(ctx).model_keys:
        if key.role.startswith("agent.ava."):
            assert not any(m.startswith(("agent.ben.", "judge.")) for m in key.allowed_models)


@given("a constitution without a default budget and without a budget for one caller")
def no_budget(ctx: Ctx) -> None:
    agent_budget = ctx.workspace.budgets.default
    assert agent_budget is not None
    budgets = BudgetsManifest(version=0, default=None, callers={"agent.*": agent_budget})
    ctx.workspace = ctx.workspace.model_copy(update={"budgets": budgets})


@then("it is refused, naming the caller")
def refused_caller(ctx: Ctx) -> None:
    assert isinstance(ctx.result, tuple)
    assert any(p.code == "no_budget" and "judge.tone" in p.message for p in ctx.result)


@when("the gateway configuration is rendered twice with the same keys")
def render_twice(ctx: Ctx) -> None:
    first, second = build(ctx), build(ctx)
    assert isinstance(first, GatewayPlan)
    assert isinstance(second, GatewayPlan)
    ctx.rendered = {"first": render(first), "second": render(second)}


@then("the two outputs are byte-identical")
def identical(ctx: Ctx) -> None:
    assert ctx.rendered["first"] == ctx.rendered["second"]


@given(parsers.parse('the local profile routes "{wide}" and also "{exact}" exactly'))
def exact_route(ctx: Ctx, wide: str, exact: str) -> None:
    models = ctx.workspace.models
    local = {**models.profiles["local"], exact: Route(backend="fake", model="exact-model")}
    ctx.workspace = ctx.workspace.model_copy(
        update={
            "models": models.model_copy(update={"profiles": {**models.profiles, "local": local}})
        }
    )


@when("routes are resolved")
def resolve(ctx: Ctx) -> None:
    ctx.result = build(ctx)


@then(parsers.parse('"{role}" uses its exact route'))
def uses_exact(ctx: Ctx, role: str) -> None:
    route = next(r for r in built(ctx).routes if r.role == role)
    assert route.model == "exact-model"


@then(parsers.parse('every other agent role uses the "{pattern}" route'))
def uses_wide(ctx: Ctx, pattern: str) -> None:
    routes = resolve_routes(ctx.workspace.models, "local")
    assert isinstance(routes, dict)
    assert all(
        p == pattern
        for role, p in routes.items()
        if role.startswith("agent.") and role != "agent.ava.triage"
    )


@then("each tracing policy samples every request")
def full_sampling(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        assert config(text)["frontendPolicies"]["tracing"]["randomSampling"] == "true"


@then("it records tool-call arguments and results, prompts and completions, and the caller's role")
def payload_attributes(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        attributes = config(text)["frontendPolicies"]["tracing"]["attributes"]
        # Note 067 adds the sealed mark beside the payload attributes.
        assert attributes == dict(TRACE_ATTRIBUTES)
        assert all(attributes[name] == cel for name, cel in PAYLOAD_ATTRIBUTES)
        assert attributes["gen_ai.tool.call.arguments"] == "mcp.tool.arguments"
        assert attributes["gen_ai.tool.call.result"] == "mcp.tool.result"
        assert attributes["habitat.role"] == "apiKey.role"


@when("the gateway configuration is rendered with keys that expire at the end of the run")
def render_expiring(ctx: Ctx) -> None:
    result = build(ctx)
    assert isinstance(result, GatewayPlan)
    ctx.rendered = {"local": render(result)}


@then("every key carries that expiry")
def keys_expire(ctx: Ctx) -> None:
    rendered = config(ctx.rendered["local"])
    keys = (
        rendered["llm"]["policies"]["apiKey"]["keys"]
        + rendered["mcp"]["policies"]["apiKey"]["keys"]
    )
    assert keys
    assert all(k["metadata"]["expiresAt"] == EXPIRES for k in keys)


@then("an authorization rule refuses expired keys")
def expiry_rule(ctx: Ctx) -> None:
    rendered = config(ctx.rendered["local"])
    for section in ("llm", "mcp"):
        rules = rendered[section]["policies"]["authorization"]["rules"]
        assert {"require": EXPIRY_RULE} in rules


@then("the admin interface listens only on loopback")
def admin_loopback(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        assert config(text)["config"]["adminAddr"].startswith("127.0.0.1:")


@then("every key appears only as a SHA-256 hash")
def hashed_keys(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        rendered = config(text)
        for key in (
            rendered["llm"]["policies"]["apiKey"]["keys"]
            + rendered["mcp"]["policies"]["apiKey"]["keys"]
        ):
            assert set(key) >= {"keyHash"}
            assert "key" not in key
            assert key["keyHash"].startswith("sha256:")


AGENTGATEWAY_IMAGE = (
    "cr.agentgateway.dev/agentgateway:v1.5.0"
    "@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896"
)


@when(
    "the configuration for the local profile is loaded by the pinned agentgateway",
    target_fixture="gateway",
)
def gateway(ctx: Ctx, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    result = build(ctx)
    assert isinstance(result, GatewayPlan)
    ctx.result = result
    config_file = tmp_path_factory.mktemp("gateway") / "config.yaml"
    config_file.write_text(render(result))
    name = f"habitat-test-gateway-{uuid.uuid4().hex[:8]}"
    # docker cp rather than a bind mount: the Docker VM may not share the host's temp folder.
    docker = ["docker", "create", "--name", name, "--tmpfs", "/data:uid=65532,gid=65532"]
    ports = ["-p", "127.0.0.1::4000", "-p", "127.0.0.1::15021"]
    subprocess.run(
        [*docker, *ports, AGENTGATEWAY_IMAGE, "-f", "/config.yaml"], check=True, capture_output=True
    )
    subprocess.run(["docker", "cp", str(config_file), f"{name}:/config.yaml"], check=True)
    subprocess.run(["docker", "start", name], check=True, capture_output=True)
    try:
        yield name
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def _port(name: str, container_port: int) -> int:
    out = subprocess.run(
        ["docker", "port", name, str(container_port)], capture_output=True, text=True, check=True
    )
    return int(out.stdout.strip().splitlines()[0].rsplit(":", 1)[1])


@then("the gateway starts")
def gateway_starts(gateway: str) -> None:
    url = f"http://127.0.0.1:{_port(gateway, 15021)}/healthz/ready"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    logs = subprocess.run(["docker", "logs", gateway], capture_output=True, text=True).stdout
    pytest.fail(f"gateway not ready: {logs[-2000:]}")


@then("it lists one model per declared role")
def lists_models(ctx: Ctx, gateway: str) -> None:
    keys = fake_keys(ctx.workspace)
    base = f"http://127.0.0.1:{_port(gateway, 4000)}/v1/models"
    for role in ctx.workspace.models.roles:
        response = httpx.get(base, headers={"authorization": f"Bearer {keys[role]}"}, timeout=5)
        assert response.status_code == 200, (role, response.text)
        assert role in {m["id"] for m in response.json()["data"]}, role
    assert httpx.get(base, headers={"authorization": "Bearer wrong"}, timeout=5).status_code == 401


# --- Design note 070: the stub and Fast profiles ---------------------------------------------


def entries(text: str) -> dict[str, dict]:  # type: ignore[type-arg]
    return {m["name"]: m for m in config(text)["llm"]["models"]}


@when(parsers.parse("the gateway configuration is rendered for the {profile} profile"))
def render_profile(ctx: Ctx, profile: str) -> None:
    result = build(ctx, profile)
    assert isinstance(result, GatewayPlan), result
    ctx.result = result
    ctx.rendered = {profile: render(result)}


FLAWED_MODELS = {
    ("backend", "an api_key field with a value"): ("backends", "vertex_eu", "api_key"),
    ("route", "a key-shaped model name"): ("profiles", "fast", "agent.*"),
}


@given(parsers.parse("a models file whose fast {place} carries {secret}"))
def flawed_models(ctx: Ctx, place: str, secret: str) -> None:
    data = yaml.safe_load((REFERENCE / "models.yaml").read_text())
    if place == "backend":
        data["backends"]["vertex_eu"]["api_key"] = "AIzaSyThisLooksLikeAKey000000000"
    else:
        data["profiles"]["fast"]["agent.*"]["model"] = "sk-thisLooksLikeAProviderKey00000"
    ctx.raw_models = data


@when("the workspace is loaded")
def load_flawed(ctx: Ctx) -> None:
    raw = raw_reference().model_copy(
        update={"models": RawFile(name="models.yaml", data=ctx.raw_models)}
    )
    ctx.loaded = validate_workspace(raw)


def plan_for(
    workspace: Workspace, profile: str, endpoints: dict[str, BackendEndpoint] = ENDPOINTS
) -> GatewayPlan | tuple[Problem, ...]:
    """Notes 070's plans of any workspace and endpoints, built in one place."""
    return plan(
        workspace, profile=profile, run="run-1", expires_at=EXPIRES, keys=fake_keys(workspace),
        endpoints=endpoints, targets=TARGETS, tools=example_tool_lock(workspace.habitat.name),
    )  # fmt: skip


@when("the gateway plan is built for the fast profile without GOOGLE_CLOUD_PROJECT")
def fast_without_project(ctx: Ctx) -> None:
    ctx.result = plan_for(
        ctx.workspace, "fast", {**ENDPOINTS, "vertex_eu": BackendEndpoint(region="eu")}
    )


@then(parsers.parse('it is refused naming "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    """A workspace refused for a field (B070.1), or a plan refused for a variable (B070.3)."""
    if ctx.loaded is not None:
        assert isinstance(ctx.loaded, tuple), ctx.loaded
        assert any(p.path == name for p in ctx.loaded), [p.path for p in ctx.loaded]
        assert any(p.code == "credential_in_manifest" for p in ctx.loaded)
        return
    assert isinstance(ctx.result, tuple)
    assert any(name in p.message for p in ctx.result)


@then(
    parsers.parse(
        'every model entry uses the vertex provider in region "{region}" with the project '
        "from the environment"
    )
)
def vertex_everywhere(ctx: Ctx, region: str) -> None:
    for entry in entries(ctx.rendered["fast"]).values():
        assert entry["provider"] == "vertex"
        assert entry["params"]["vertexRegion"] == region
        assert entry["params"]["vertexProject"] == "habitat-fast-test"


@then(parsers.parse('no model entry names "{region}"'))
def no_region(ctx: Ctx, region: str) -> None:
    assert region not in ctx.rendered["fast"]


def _settings(entry: dict, place: str) -> dict:  # type: ignore[type-arg]
    return entry.get(place) or {}


@then(parsers.parse('"{role}" runs "{model}" with reasoning effort "{effort}" as a {place}'))
def runs_with_effort(ctx: Ctx, role: str, model: str, effort: str, place: str) -> None:
    entry = entries(next(iter(ctx.rendered.values())))[role]
    assert entry["params"]["model"] == model
    assert (
        _settings(entry, "defaults" if place == "default" else "overrides")["reasoning_effort"]
        == effort
    )


@then(parsers.parse('"{role}" runs "{model}" with temperature {value:g} as an override'))
def runs_with_temperature(ctx: Ctx, role: str, model: str, value: float) -> None:
    entry = entries(next(iter(ctx.rendered.values())))[role]
    assert entry["params"]["model"] == model
    assert entry["overrides"]["temperature"] == value


@then(parsers.parse('"{role}" runs "{model}"'))
def runs(ctx: Ctx, role: str, model: str) -> None:
    assert entries(next(iter(ctx.rendered.values())))[role]["params"]["model"] == model


@then(parsers.parse('"{first}" and "{second}" are marked to verify'))
def marked(ctx: Ctx, first: str, second: str) -> None:
    # Note 122 §3: each persona runs on its own role, both on the partner model to verify.
    found = dict(to_verify(built(ctx)))
    assert set(found) == {first, second}
    assert all("eu endpoint" in found[role] for role in (first, second))


@given(parsers.parse('the fast profile routes "{pattern}" with reasoning effort "{effort}"'))
def fast_effort(ctx: Ctx, pattern: str, effort: str) -> None:
    models = ctx.workspace.models
    fast = models.profiles["fast"]
    changed = {**fast, pattern: fast[pattern].model_copy(update={"reasoning_effort": effort})}
    ctx.workspace = ctx.workspace.model_copy(
        update={
            "models": models.model_copy(update={"profiles": {**models.profiles, "fast": changed}})
        }
    )


@then(parsers.parse('"{role}" runs with reasoning effort "{effort}" as a default'))
def effort_default(ctx: Ctx, role: str, effort: str) -> None:
    entry = entries(ctx.rendered["fast"])[role]
    assert entry["defaults"]["reasoning_effort"] == effort


@then("no model entry sets a reasoning effort")
def no_effort(ctx: Ctx) -> None:
    for entry in entries(ctx.rendered["local_fast"]).values():
        assert "reasoning_effort" not in _settings(entry, "defaults")
        assert "reasoning_effort" not in _settings(entry, "overrides")


@when("the gateway plan is built for the stub profile")
def build_stub(ctx: Ctx) -> None:
    ctx.result = build(ctx, "stub")


@then(parsers.parse('every route uses the "{backend}" backend'))
def every_route(ctx: Ctx, backend: str) -> None:
    assert {r.backend for r in built(ctx).routes} == {backend}
    assert {r.model for r in built(ctx).routes} >= {"stub-agent", "stub-customer", "stub-text"}


@when("every profile of both workspaces is rendered")
def render_both(ctx: Ctx) -> None:
    for name in ("commerce-demo", "library-desk"):
        workspace = example_workspace(name)
        for profile in workspace.models.profiles:
            result = plan_for(workspace, profile)
            assert isinstance(result, GatewayPlan), (name, profile, result)
            ctx.rendered[f"{name}/{profile}"] = render(result)


@then("each configuration validates against the pinned agentgateway schema")
def schema_valid(ctx: Ctx) -> None:
    # Both workspaces, every profile (note 122 added local_smoke; note 124 the reference
    # workspace's workstation and, in its amendment, workstation_fast; note 145 the
    # calibration ladder's larger rungs, workstation_9b and workstation_35b).
    profiles = ("local", "local_fast", "local_smoke", "test", "stub", "fast")
    expected = {f"{w}/{p}" for w in ("commerce-demo", "library-desk") for p in profiles}
    expected |= {"commerce-demo/workstation", "commerce-demo/workstation_fast"}
    expected |= {"commerce-demo/workstation_9b", "commerce-demo/workstation_35b"}
    assert set(ctx.rendered) == expected
    for text in ctx.rendered.values():
        jsonschema.validate(config(text), SCHEMA)


# --- Design note 097: the grader's route to the judges ----------------------------------------

JUDGING_RULE = '!cidr("{cidr}").containsIP(source.address) || apiKey.role.startsWith("judge.")'
NO_TOOLS_RULE = '!cidr("{cidr}").containsIP(source.address)'


def build_judging(ctx: Ctx, judging: str | None, profile: str = "local") -> object:
    return plan(
        ctx.workspace,
        profile=profile,
        run="run-1",
        expires_at=EXPIRES,
        keys=fake_keys(ctx.workspace),
        endpoints=ENDPOINTS,
        targets=GatewayTargets(
            env_url="http://env:8080", collector="otel-collector:4317", judging=judging
        ),
        tools=reference_tool_lock(),
    )


def rules(text: str, listener: str) -> list[dict[str, str]]:
    return config(text)[listener]["policies"]["authorization"]["rules"]


@when(
    parsers.parse(
        "the gateway configuration is rendered for the local profile with the judging network "
        '"{cidr}"'
    )
)
def render_judging(ctx: Ctx, cidr: str) -> None:
    result = build_judging(ctx, cidr)
    assert isinstance(result, GatewayPlan), result
    ctx.rendered["local"] = render(result)


@then(
    parsers.parse(
        'the model listener requires that a call from "{cidr}" carries a judge role\'s key'
    )
)
def judges_only(ctx: Ctx, cidr: str) -> None:
    found = rules(ctx.rendered["local"], "llm")
    assert {"require": JUDGING_RULE.format(cidr=cidr)} in found, found
    assert {"require": EXPIRY_RULE} in found, "the judging rule adds to the others"


@then(parsers.parse('the tools listener refuses every call from "{cidr}"'))
def no_tools(ctx: Ctx, cidr: str) -> None:
    found = rules(ctx.rendered["local"], "mcp")
    assert {"require": NO_TOOLS_RULE.format(cidr=cidr)} in found, found
    assert {"require": JUDGING_RULE.format(cidr=cidr)} not in found


@when(
    parsers.parse(
        'the gateway plan is built for the local profile with the judging network "{value}"'
    )
)
def plan_judging(ctx: Ctx, value: str) -> None:
    ctx.result = build_judging(ctx, value)  # type: ignore[assignment]


@then(parsers.parse('it is refused, naming the judging network "{value}"'))
def judging_refused(ctx: Ctx, value: str) -> None:
    assert isinstance(ctx.result, tuple), ctx.result
    assert any(p.code == "judging_network" and value in p.message for p in ctx.result), ctx.result


@when("the gateway configuration is rendered for the local profile without a judging network")
def render_without_judging(ctx: Ctx) -> None:
    result = build_judging(ctx, None)
    assert isinstance(result, GatewayPlan), result
    ctx.rendered["local"] = render(result)


@then("it equals the rendering with no judging field and holds no judging rule")
def unchanged_without_judging(ctx: Ctx) -> None:
    before = build(ctx)
    assert isinstance(before, GatewayPlan), before
    assert ctx.rendered["local"] == render(before)
    assert "source.address" not in ctx.rendered["local"]
    for listener in ("llm", "mcp"):
        assert all("cidr" not in str(r) for r in rules(ctx.rendered["local"], listener))


@then(
    parsers.parse(
        'with the judging network "{cidr}" every profile still passes the gateway\'s schema'
    )
)
def judging_schema(ctx: Ctx, cidr: str) -> None:
    for profile in ctx.workspace.models.profiles:
        result = build_judging(ctx, cidr, profile)
        assert isinstance(result, GatewayPlan), (profile, result)
        jsonschema.validate(config(render(result)), SCHEMA)


# B097.12, with Docker: a client container on the judging network and one on another.

CLIENT_IMAGE = (
    "python:3.12-slim@sha256:05cda9777409a9c3ffddd94a4c476b79f0769a0b4857f0c7ed9226b6800b0d6f"
)
# Outside the stack's default 10.231.1.0 to 10.231.7.0 subnets.
LIVE_JUDGING_SUBNET = "10.231.250.0/24"
CLIENT = """
import sys, time, urllib.error, urllib.request
url, key, body = sys.argv[1], sys.argv[2], sys.argv[3].encode()
headers = {"authorization": "Bearer " + key, "content-type": "application/json",
           "accept": "application/json, text/event-stream"}
deadline = time.monotonic() + 30
while True:
    try:
        print(urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=20).status)
    except urllib.error.HTTPError as error:
        print(error.code)
    except OSError:
        if time.monotonic() < deadline:
            time.sleep(0.5)
            continue
        print("unreachable")
    break
"""


class JudgingLive:
    def __init__(self, gateway: str, judging: str, other: str, keys: dict[str, str]) -> None:
        self.gateway = gateway
        self.judging = judging
        self.other = other
        self.keys = keys
        self.statuses: dict[tuple[str, str], str] = {}


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


@given(
    "the pinned gateway on a configuration rendered for a judging network, a client on that "
    "network and a client on another",
    target_fixture="judging_live",
)
def judging_gateway(ctx: Ctx, tmp_path_factory: pytest.TempPathFactory) -> Iterator[JudgingLive]:
    for image in (AGENTGATEWAY_IMAGE, CLIENT_IMAGE):
        if _docker("image", "inspect", image).returncode != 0:
            pytest.skip(f"{image} is not pulled")
    result = build_judging(ctx, LIVE_JUDGING_SUBNET)
    assert isinstance(result, GatewayPlan), result
    config_file = tmp_path_factory.mktemp("gateway") / "config.yaml"
    config_file.write_text(render(result))
    suffix = uuid.uuid4().hex[:8]
    judging, other = f"habitat-judging-{suffix}", f"habitat-other-{suffix}"
    gateway = f"habitat-judging-gw-{suffix}"
    made = _docker("network", "create", "--internal", "--subnet", LIVE_JUDGING_SUBNET, judging)
    assert made.returncode == 0, made.stderr
    try:
        assert _docker("network", "create", "--internal", other).returncode == 0
        created = _docker(
            "create", "--name", gateway, "--network", judging,
            "--tmpfs", "/data:uid=65532,gid=65532", AGENTGATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        assert created.returncode == 0, created.stderr
        assert _docker("network", "connect", other, gateway).returncode == 0
        # docker cp rather than a bind mount: the Docker VM may not share the host's temp folder.
        assert _docker("cp", str(config_file), f"{gateway}:/config.yaml").returncode == 0
        assert _docker("start", gateway).returncode == 0
        yield JudgingLive(gateway, judging, other, fake_keys(ctx.workspace))
    finally:
        _docker("rm", "-f", gateway)
        _docker("network", "rm", judging, other)


def _status(live: JudgingLive, network: str, port: int, path: str, key: str, body: str) -> str:
    ran = _docker(
        "run", "--rm", "--network", network, CLIENT_IMAGE, "python", "-I", "-c", CLIENT,
        f"http://{live.gateway}:{port}{path}", key, body,
    )  # fmt: skip
    assert ran.returncode == 0, ran.stderr
    return ran.stdout.strip().splitlines()[-1]


@when(
    parsers.parse(
        'the judging client calls "{judge}", "{agent}" and the tools listener, and the other '
        'client calls "{other}"'
    )
)
def judging_calls(judging_live: JudgingLive, judge: str, agent: str, other: str) -> None:
    live = judging_live

    def chat(role: str) -> str:
        return json.dumps({"model": role, "messages": [{"role": "user", "content": "hello"}]})

    tools = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tool_key = next(v for k, v in live.keys.items() if k.startswith("tools."))
    path = "/v1/chat/completions"
    live.statuses = {
        ("judging", judge): _status(live, live.judging, 4000, path, live.keys[judge], chat(judge)),
        ("judging", agent): _status(live, live.judging, 4000, path, live.keys[agent], chat(agent)),
        ("judging", "tools"): _status(live, live.judging, 3000, "/mcp", tool_key, tools),
        ("other", other): _status(live, live.other, 4000, path, live.keys[other], chat(other)),
    }


@then(
    parsers.parse(
        "the judging client's \"{judge}\" call and the other client's call pass authorization"
    )
)
def judging_passes(judging_live: JudgingLive, judge: str) -> None:
    found = judging_live.statuses
    assert found[("judging", judge)] not in ("401", "403", "unreachable"), found
    other = next(v for (where, _), v in found.items() if where == "other")
    assert other not in ("401", "403", "unreachable"), found


@then(parsers.parse('the judging client\'s "{agent}" call and its tools call are refused with 403'))
def judging_refuses(judging_live: JudgingLive, agent: str) -> None:
    found = judging_live.statuses
    assert found[("judging", agent)] == "403", found
    assert found[("judging", "tools")] == "403", found
