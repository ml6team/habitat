"""The agentgateway configuration as a pure function of the workspace (design note 003).

`plan` turns a workspace, a profile, generated keys, resolved non-secret backend settings
and the constitution's tool lock into a `GatewayPlan` value; `render` turns the plan into
agentgateway v1.5.0 configuration. The output is JSON, which agentgateway's YAML loader
reads. Since note 076 tools are granted by name, the tools route names the verified caller
to the runtime, and the access log carries no payloads; note 078 adds the key canary. Note
099 adds model options: one route per agent role and option, which the role's key may call.
Note 160 adds the learning harness's servers as targets, with a key an agent of the harness
and a rule a target; since its stage B they are served by a listener of their own (a gateway
and one route with an MCP backend), with a credential of their own.
"""

import hashlib
import ipaddress
import json
import re
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from .canonical import canonical_json
from .episodes import HAND_OVER
from .problems import Problem, Problems
from .roles import resolve
from .tool_grants import ToolLock, lock_problems
from .traces import (
    CASE_ATTRIBUTE,
    CASE_HEADER,
    ENVIRONMENT_ATTRIBUTE,
    EPISODE_ATTRIBUTE,
    EPISODE_HEADER,
    METER_ATTRIBUTE,
    METER_HEADER,
    RUN_ATTRIBUTE,
    RUN_HEADER,
    SEALED_ATTRIBUTE,
    SEALED_HEADER,
)
from .workspace import Backend, Budget, ModelsManifest, Route, Workspace

AGENTGATEWAY_VERSION = "v1.5.0"
ADMIN_ADDR = "127.0.0.1:15000"
READINESS_ADDR = "0.0.0.0:15021"
STATS_ADDR = "0.0.0.0:15020"
LLM_PORT = 4000
MCP_PORT = 3000
# Design note 160, stage B: the harness's targets are served on a listener of their own, so
# a department agent's listing asks no server of the harness.
HARNESS_PORT = 3001
HARNESS_GATEWAY = "harness"
MCP_PATH = "/mcp"
BUDGET_DB = "/data/agentgateway.db"
EXPIRY_RULE = "!has(apiKey.expiresAt) || timestamp(apiKey.expiresAt) > timestamp(request.startTime)"
# Note 078: the key canary is known by its hash and refused by this rule on both listeners,
# so its use is logged with the key's metadata (a `model_not_allowed` refusal carries none).
CANARY_RULE = "!has(apiKey.canary)"
CANARY_ROLE = "canary"
# Note 097: from the judging network, only a judge role's key on the model listener, and
# nothing on the tools listener. `{network}` is a canonical IP network, never raw text.
JUDGES_ONLY_RULE = (
    '!cidr("{network}").containsIP(source.address) || apiKey.role.startsWith("judge.")'
)
NO_TOOLS_RULE = '!cidr("{network}").containsIP(source.address)'
# Note 076: the tools route names the verified caller to the runtime in this header, set
# from the key (a client's own value is overwritten), and each target authenticates to the
# runtime with the gateway's credential in the other.
AGENT_HEADER = "habitat-agent"
GATEWAY_HEADER = "habitat-gateway"
# Note 077: the session a tool call names, as the runtime reads it; witness 1 joins on it.
SESSION_ATTRIBUTE = "habitat.session"
SESSION_EXPRESSION = 'json(request.body).params._meta["habitat/session"]'

# The grader replays from these span attributes (spike 01) and joins them to the runtime's
# log on the session (note 077). Removing one removes its witness.
PAYLOAD_ATTRIBUTES: tuple[tuple[str, str], ...] = (
    ("gen_ai.input.messages", "llm.prompt"),
    ("gen_ai.output.messages", "llm.completion"),
    ("gen_ai.tool.call.arguments", "mcp.tool.arguments"),
    ("gen_ai.tool.call.result", "mcp.tool.result"),
    ("habitat.role", "apiKey.role"),
    (SESSION_ATTRIBUTE, SESSION_EXPRESSION),
)
# Design note 067: the grader's sealed mark on a call, recorded on every span, so the
# collector keeps sealed spans out of every advisory platform.
TRACE_ATTRIBUTES: tuple[tuple[str, str], ...] = (
    *PAYLOAD_ATTRIBUTES,
    (SEALED_ATTRIBUTE, f'request.headers["{SEALED_HEADER}"]'),
    # Design note 103: who pays for a model call and for what, read by the usage stream.
    (METER_ATTRIBUTE, f'request.headers["{METER_HEADER}"]'),
    # Design note 150 §4: the run, the case and the episode of an open episode's call, on both
    # listeners (the list is the tracing policy's, which applies to model and tool spans
    # alike). The episode's trace context needs no attribute: the gateway joins the trace a
    # request's `traceparent` names. A sealed call sends none of the three.
    (RUN_ATTRIBUTE, f'request.headers["{RUN_HEADER}"]'),
    (CASE_ATTRIBUTE, f'request.headers["{CASE_HEADER}"]'),
    (EPISODE_ATTRIBUTE, f'request.headers["{EPISODE_HEADER}"]'),
)
# Design note 103: agentgateway answers a key past its budget with 429 and a body that names
# the exceeded budget. Throttling is also 429; the body tells them apart. Checked against the
# pinned v1.5.0 in Docker (B103.14, 15 Oct 2026): `{"error": {"message": "Budget exceeded",
# "type": "rate_limit_error", "code": "budget_exceeded"}}`; one change here if it moves.
GATEWAY_BUDGET_MARKER = "budget"
GATEWAY_BUDGET_STATUS = 429


def gateway_budget_spent(status: int | None, text: str) -> bool:
    """B103.5: the answer of a key past its budget, never throttling."""
    lowered = text.lower()
    return (
        status == GATEWAY_BUDGET_STATUS and GATEWAY_BUDGET_MARKER in lowered and "exceed" in lowered
    )


# Note 076: the access log carries routing facts and the caller's role, never a payload;
# note 078: it marks the canary's use.
ACCESS_LOG_ATTRIBUTES: tuple[tuple[str, str], ...] = (
    ("habitat.role", "apiKey.role"),
    ("habitat.canary", "apiKey.canary"),
)
SCORE_CHANGING_FAMILIES = ("customer.", "judge.")
# Design note 070: Habitat's reasoning effort as Gemini 3's thinking level on Vertex routes.
# Gemini 3 models cannot switch thinking off, so "none" asks for the least. To verify in M2b.
THINKING_LEVELS: dict[str, str] = {
    "none": "minimal",
    "low": "low",
    "medium": "medium",
    "high": "high",
}
# Design note 099: model options are served for agent roles only, as `<role>@<option>`; the
# judges and reflection never change within an experiment. Note 122 §2: the customer
# simulator's pool members are served the same way, as `customer.<department>@<member>`.
OPTION_FAMILY = "agent."
SIMULATOR_FAMILY = "customer."
OPTION_SEPARATOR = "@"


class Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- Design note 160: the learning harness's servers behind the gateway --------------------------

_HARNESS_ADDRESS = re.compile(r"https?://[A-Za-z0-9.\-]+(:[0-9]{1,5})?")
# Who calls the harness's servers: the four agents (note 159 §3) and control itself.
HARNESS_AGENTS: tuple[str, ...] = ("lab", "diagnostic", "performance", "tracker", "control")
HARNESS_FAMILY = "harness."
# The servers whose addresses a render names (`GatewayTargets.harness`); `memory` serves three
# targets, one an address. `workshop` and `lab` are the learn service's (stages B and C).
HARNESS_SERVERS: tuple[str, ...] = (
    "interactions",
    "traces",
    "metrics",
    "memory",
    "workshop",
    "lab",
)


class HarnessTarget(Value):
    """One target of the harness at the gateway: its name, the server and the path that
    answer for it, and who may call it. A caller with no tool named may call every tool the
    target lists; with tools named, those alone."""

    name: str
    server: str
    path: str
    callers: tuple[tuple[str, tuple[str, ...]], ...]

    def tools_of(self, agent: str) -> tuple[str, ...] | None:
        """The tools `agent` is narrowed to here (empty: every tool); none: not a caller."""
        return next((tools for caller, tools in self.callers if caller == agent), None)


def _callers(*agents: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple((agent, ()) for agent in agents)


_READERS = _callers("lab", "diagnostic", "performance", "tracker")
# Note 160 §2's table. The rendered rules and `may_call_harness` both read it.
HARNESS_TARGETS: tuple[HarnessTarget, ...] = (
    HarnessTarget(name="interactions", server="interactions", path="/mcp", callers=_READERS),
    HarnessTarget(name="traces", server="traces", path="/mcp", callers=_READERS),
    HarnessTarget(name="metrics", server="metrics", path="/mcp", callers=_READERS),
    HarnessTarget(
        name="memory", server="memory", path="/mcp", callers=_callers("diagnostic", "performance")
    ),
    HarnessTarget(
        name="memory-tracker",
        server="memory",
        path="/mcp/tracker",
        callers=(("tracker", ()), ("control", ("edit", "index", "remember"))),
    ),
    HarnessTarget(name="memory-lab", server="memory", path="/mcp/lab", callers=_callers("lab")),
    HarnessTarget(
        name="workshop", server="workshop", path="/mcp/workshop", callers=_callers("performance")
    ),
    HarnessTarget(name="lab", server="lab", path="/mcp/lab", callers=_callers("lab")),
)


# Design note 163 §7: the `adapters` server, granted to the intake role alone. No harness agent
# holds that role and the intake key reaches no harness server, since a staged source holds
# held-out cases. Rendered only where its address is named.
INTAKE = "intake"
INTAKE_SERVER = "adapters"
INTAKE_TARGET = HarnessTarget(
    name="adapters", server=INTAKE_SERVER, path="/mcp", callers=_callers(INTAKE)
)


def harness_targets(harness: Mapping[str, str] | None = None) -> tuple[HarnessTarget, ...]:
    """The targets a render holds: the harness's, and `adapters` where its address is named."""
    with_intake = harness is not None and INTAKE_SERVER in harness
    return (*HARNESS_TARGETS, INTAKE_TARGET) if with_intake else HARNESS_TARGETS


def harness_key_name(agent: str) -> str:
    return f"tools.harness.{agent}"


def harness_role(agent: str) -> str:
    return f"{HARNESS_FAMILY}{agent}"


def harness_target(agent: str, server: str) -> str | None:
    """The target that serves `server` for `agent` (B160.11): `memory-tracker` for the
    tracker's `memory`, `memory-lab` for the lab agent's; none when it is granted none."""
    return next(
        (
            target.name
            for target in HARNESS_TARGETS
            if target.server == server and target.tools_of(agent) is not None
        ),
        None,
    )


def may_call_harness(role: str, target: str, tool: str) -> bool:
    """The policy the rendered harness rules enforce (note 160 §2), evaluated in Python."""
    if not role.startswith(HARNESS_FAMILY):
        return False
    agent = role.removeprefix(HARNESS_FAMILY)
    every = (*HARNESS_TARGETS, INTAKE_TARGET)
    tools = next((t.tools_of(agent) for t in every if t.name == target), None)
    return tools is not None and (not tools or tool in tools)


def harness_rule(target: HarnessTarget) -> str:
    """The rule that grants a harness target to its callers' roles; a caller narrowed to some
    tools is granted those by name."""
    whole = ", ".join(f'"{harness_role(agent)}"' for agent, tools in target.callers if not tools)
    grants = [f"apiKey.role in [{whole}]"] if whole else []
    for agent, tools in target.callers:
        if tools:
            names = ", ".join(f'"{tool}"' for tool in sorted(tools))
            grants.append(f'(apiKey.role == "{harness_role(agent)}" && mcp.tool.name in [{names}])')
    granted = grants[0] if len(grants) == 1 else "(" + " || ".join(grants) + ")"
    return f'mcp.tool.target == "{target.name}" && {granted}'


class BackendEndpoint(Value):
    """Non-secret settings the shell resolves from the variables a backend names."""

    base_url: str | None = None
    project: str | None = None
    region: str | None = None


class GatewayTargets(Value):
    env_url: str
    collector: str
    # Note 076: where the gateway reads its credential for the env runtime (a compose secret).
    env_token_file: str | None = None
    # Note 097: the network from which the gateway serves `judge.*` keys only and no tool
    # call (the grader's route to the judges); none adds nothing.
    judging: str | None = None
    # Design note 159 §2a (B159.23): the environment this gateway serves, recorded on every
    # span as a constant; none records nothing.
    environment: str | None = None
    # Design note 160: the harness's servers, each name of `HARNESS_SERVERS` with its address
    # (`http://host:port`, no path); none renders no harness target, key or rule (B160.6).
    harness: dict[str, str] | None = None
    # Design note 160, stage B: where the gateway reads its credential for the harness's
    # servers, which is not the env runtime's; a render that names the servers names it.
    harness_token_file: str | None = None


class ModelRoute(Value):
    role: str
    pattern: str
    backend: str
    kind: Literal["ollama", "openai_compatible", "vertex_ai", "agent_harness", "anthropic"]
    model: str
    endpoint: BackendEndpoint
    temperature: float | None
    max_tokens: int | None
    # Design note 070: the route's reasoning effort, and what must be verified before use.
    reasoning_effort: str | None = None
    verify: str | None = None
    # Design note 099: the model option this route serves for its agent role, if any; note
    # 122 §2: the pool member it serves for its customer role.
    option: str | None = None


class KeyGrant(Value):
    name: str
    key_hash: str
    role: str
    badges: tuple[str, ...]
    allowed_models: tuple[str, ...]
    budget: Budget | None
    canary: bool = False

    @property
    def badges_metadata(self) -> str:
        return "," + ",".join(sorted(self.badges)) + "," if self.badges else ","


class GatewayPlan(Value):
    run: str
    profile: str
    expires_at: str
    routes: tuple[ModelRoute, ...]
    model_keys: tuple[KeyGrant, ...]
    tool_keys: tuple[KeyGrant, ...]
    departments: tuple[str, ...]
    targets: GatewayTargets
    tools: ToolLock
    canary: KeyGrant | None = None
    # Design note 160: the harness's keys, one an agent; empty when no harness server is named.
    harness_keys: tuple[KeyGrant, ...] = ()

    def may_call(self, key: KeyGrant, department: str, tool: str | None = None) -> bool:
        """The policy the rendered CEL rules enforce, evaluated in Python for tests and the UI:
        `tool`, or with none any tool, of the department (note 076)."""
        granted = self.tools.departments.get(department, ())
        return (
            department in self.departments
            and f",{department}," in key.badges_metadata
            and not key.canary
            and (tool in granted if tool is not None else bool(granted))
        )


def target_name(department: str) -> str:
    """agentgateway reserves `_` in MCP target names; department ids have no `-`, so this is 1:1."""
    return department.replace("_", "-")


def model_key_name(role: str) -> str:
    return role


def tool_key_name(agent: str) -> str:
    return f"tools.agent.{agent}"


def key_names(workspace: Workspace) -> tuple[str, ...]:
    """Every key the shell must generate before `plan`: one per role, one tool key per agent,
    and one per caller of the harness's servers (B160.7). A model option has no key of its
    own: its role's key calls it (note 099)."""
    roles = tuple(model_key_name(role) for role in sorted(workspace.models.roles))
    tools = tuple(tool_key_name(agent.id) for agent in workspace.agents)
    harness = tuple(harness_key_name(agent) for agent in (*HARNESS_AGENTS, INTAKE))
    return roles + tools + harness


def harness_problems(harness: Mapping[str, str] | None, token_file: str | None = None) -> Problems:
    """Why the harness's servers as named cannot be rendered: one is missing, unknown, or its
    address is not `http://host:port`, or no credential file is named for them (B160.28: a
    target without one is a target its server refuses)."""
    if harness is None:
        return ()
    found = [
        Problem(code="harness_servers", message=f"no address for the harness server {name!r}")
        for name in HARNESS_SERVERS
        if name not in harness
    ]
    if not token_file:
        found.append(
            Problem(
                code="harness_servers",
                message="the harness's servers are named and no credential file for them",
            )
        )
    found.extend(
        Problem(
            code="harness_servers",
            message=f"{name!r} is not a server of the harness: {', '.join(HARNESS_SERVERS)}",
        )
        for name in sorted(harness)
        if name not in HARNESS_SERVERS and name != INTAKE_SERVER
    )
    found.extend(
        Problem(
            code="harness_servers",
            message=f"the address of the harness server {name!r} is http://host:port, no path",
        )
        for name, url in sorted(harness.items())
        if (name in HARNESS_SERVERS or name == INTAKE_SERVER)
        and not _HARNESS_ADDRESS.fullmatch(url)
    )
    return tuple(found)


def option_role(role: str, option: str) -> str:
    """The route that serves `role` on a model option (note 099): `<role>@<option>`."""
    return f"{role}{OPTION_SEPARATOR}{option}"


def split_option(role: str) -> tuple[str, str | None]:
    """A route's role and its model option (note 099); none for the role's own route."""
    base, separator, option = role.partition(OPTION_SEPARATOR)
    return (base, option) if separator and option else (role, None)


def option_routes(models: ModelsManifest, profile: str) -> dict[str, Route]:
    """Every option route `profile` serves (note 099): `<role>@<option>` for each declared
    agent role and each of the profile's options, in name order, to the option's route."""
    options = models.options.get(profile, {})
    return {
        option_role(role, name): options[name]
        for role in sorted(models.roles)
        if role.startswith(OPTION_FAMILY)
        for name in sorted(options)
    }


def simulator_routes(models: ModelsManifest, profile: str) -> dict[str, Route]:
    """Every simulator route `profile` serves (note 122 §2): `customer.<department>@<member>`
    for each declared customer role and each of the profile's simulators, in name order."""
    members = models.simulators.get(profile, {})
    return {
        option_role(role, name): members[name]
        for role in sorted(models.roles)
        if role.startswith(SIMULATOR_FAMILY)
        for name in sorted(members)
    }


# Design note 142: the lab's own roles, which a lab runner model serves.
LAB_RUNNER_FAMILIES: tuple[str, ...] = ("reflect.", "design.")


def lab_runner_routes(models: ModelsManifest, profile: str) -> dict[str, Route]:
    """Every lab runner route `profile` serves (B142.7): `<role>@<name>` for each declared
    `reflect.*` and `design.*` role and each of the profile's lab runners, in name order."""
    runners = models.lab_runners.get(profile, {})
    return {
        option_role(role, name): runners[name]
        for role in sorted(models.roles)
        if role.startswith(LAB_RUNNER_FAMILIES)
        for name in sorted(runners)
    }


def served_routes(models: ModelsManifest, profile: str) -> dict[str, Route]:
    """Every `<role>@<name>` route `profile` serves: agent options, simulator members and the
    lab runner models."""
    return {
        **option_routes(models, profile),
        **simulator_routes(models, profile),
        **lab_runner_routes(models, profile),
    }


def resolve_routes(models: ModelsManifest, profile: str) -> dict[str, str] | Problems:
    """The winning route pattern per declared role, or a problem per unroutable role."""
    routes = models.profiles.get(profile)
    if routes is None:
        return (
            Problem(
                code="unknown_profile",
                message=f"profile {profile!r} is not declared",
                file="models.yaml",
            ),
        )
    patterns = tuple(routes)
    resolved = {role: resolve(role, patterns) for role in models.roles}
    problems = tuple(
        Problem(
            code="unrouted_role",
            message=f"role {role!r} has no route in profile {profile!r}",
            file="models.yaml",
            path=f"profiles.{profile}",
        )
        for role, pattern in sorted(resolved.items())
        if pattern is None
    )
    if problems:
        return problems
    return {role: pattern for role, pattern in resolved.items() if pattern is not None}


def _badges_for_role(workspace: Workspace, role: str) -> tuple[str, ...]:
    family, _, rest = role.partition(".")
    if family in ("agent", "plan"):
        agent = rest.split(".")[0]
        return next((a.badges for a in workspace.agents if a.id == agent), ())
    if family == "customer":
        return (rest,)
    return ()


def _budget(workspace: Workspace, role: str) -> Budget | None:
    budgets = workspace.budgets
    pattern = resolve(role, tuple(budgets.callers))
    return budgets.callers[pattern] if pattern is not None else budgets.default


def budget_window(workspace: Workspace, role: str) -> str | None:
    """The rolling window of the gateway budget of `role`'s key (`budgets.yaml`), which a
    spent budget's message names (design note 103 §6); an option's role uses its role's key."""
    found = _budget(workspace, role.split(OPTION_SEPARATOR, 1)[0])
    return found.window if found is not None else None


def _key_hash(secret: str) -> str:
    return "sha256:" + hashlib.sha256(secret.encode("utf-8")).hexdigest()


def judging_network(value: str | None) -> str | Problem | None:
    """The judging network in canonical form (note 097), or why it is refused: it must be an
    IP network without host bits, since it is written into an authorization rule."""
    if value is None:
        return None
    try:
        return str(ipaddress.ip_network(value, strict=True))
    except ValueError as error:
        return Problem(
            code="judging_network",
            message=f"the judging network {value!r} is not an IP network: {error}",
        )


def _endpoint_problems(
    backend_id: str, backend: Backend, endpoint: BackendEndpoint | None, profile: str
) -> Problems:
    needs_url = backend.kind in ("ollama", "openai_compatible", "agent_harness")
    if backend.kind == "anthropic":
        # Design note 142: the provider's own address; its key is the gateway's environment's.
        return ()
    missing = (
        endpoint is None
        or (needs_url and not endpoint.base_url)
        or (backend.kind == "vertex_ai" and not (endpoint.project and endpoint.region))
    )
    if not missing:
        return ()
    variable = backend.base_url_env if needs_url else backend.project_env
    return (
        Problem(
            code="unresolved_backend",
            message=f"backend {backend_id!r} in profile {profile!r} needs {variable} to be set",
            file="models.yaml",
            path=f"backends.{backend_id}",
        ),
    )


def plan(
    workspace: Workspace,
    *,
    profile: str,
    run: str,
    expires_at: str,
    keys: Mapping[str, str],
    endpoints: Mapping[str, BackendEndpoint],
    targets: GatewayTargets,
    tools: ToolLock,
    canary: str | None = None,
) -> GatewayPlan | Problems:
    """`tools` is the constitution's tool lock (note 076); `canary` the planted key's value,
    which the plan keeps only as a hash (note 078)."""
    resolved = resolve_routes(workspace.models, profile)
    if isinstance(resolved, tuple):
        return resolved
    profile_routes = workspace.models.profiles[profile]
    options = served_routes(workspace.models, profile)
    # Design note 142, on his behalf: a lab runner whose backend this stack cannot reach (the
    # harness bridge's address unset) is not served; a spec that names it is refused when it
    # is submitted. The models under test keep the strict check.
    lab = lab_runner_routes(workspace.models, profile)
    unreachable = {
        served
        for served, route in lab.items()
        if _endpoint_problems(
            route.backend,
            workspace.models.backends[route.backend],
            endpoints.get(route.backend),
            profile,
        )
    }
    options = {k: v for k, v in options.items() if k not in unreachable}
    problems: list[Problem] = list(lock_problems(tools, (d.id for d in workspace.org.departments)))

    used_backends = sorted(
        {profile_routes[pattern].backend for pattern in resolved.values()}
        | {route.backend for route in options.values()}
    )
    for backend_id in used_backends:
        backend = workspace.models.backends[backend_id]
        problems.extend(_endpoint_problems(backend_id, backend, endpoints.get(backend_id), profile))

    judging = judging_network(targets.judging)
    if isinstance(judging, Problem):
        problems.append(judging)
    problems.extend(harness_problems(targets.harness, targets.harness_token_file))

    missing_keys = [name for name in key_names(workspace) if name not in keys]
    problems.extend(
        Problem(code="missing_key", message=f"no generated key for {name!r}")
        for name in missing_keys
    )
    unbudgeted = [
        role for role in sorted(workspace.models.roles) if _budget(workspace, role) is None
    ]
    problems.extend(
        Problem(
            code="no_budget",
            message=f"role {role!r} has no budget and the constitution sets no default",
            file="constitution/budgets.yaml",
        )
        for role in unbudgeted
    )
    if problems:
        return tuple(problems)

    own = (
        _route(role, pattern, profile_routes[pattern], workspace, endpoints)
        for role, pattern in resolved.items()
    )
    # Note 099: an option route keeps its role's pattern and takes the option's route.
    optioned = (
        _route(served, resolved[role], route, workspace, endpoints, option)
        for served, route in options.items()
        for role, option in (split_option(served),)
    )
    routes = tuple(sorted((*own, *optioned), key=lambda r: r.role))
    model_keys = tuple(
        KeyGrant(
            name=model_key_name(role),
            key_hash=_key_hash(keys[model_key_name(role)]),
            role=role,
            badges=_badges_for_role(workspace, role),
            # Note 099: an agent role's key may call its options, under the role's budget;
            # note 122 §2: a customer role's key its simulators.
            allowed_models=(role, *(s for s in options if split_option(s)[0] == role)),
            budget=_budget(workspace, role),
        )
        for role in sorted(workspace.models.roles)
    )
    tool_keys = tuple(
        KeyGrant(
            name=tool_key_name(agent.id),
            key_hash=_key_hash(keys[tool_key_name(agent.id)]),
            role=f"agent.{agent.id}",
            badges=tuple(sorted(agent.badges)),
            allowed_models=(),
            budget=None,
        )
        for agent in workspace.agents
    )
    return GatewayPlan(
        run=run,
        profile=profile,
        expires_at=expires_at,
        routes=routes,
        model_keys=model_keys,
        tool_keys=tool_keys,
        departments=tuple(sorted(d.id for d in workspace.org.departments)),
        targets=targets.model_copy(update={"judging": judging}),
        tools=tools,
        canary=_canary_grant(canary),
        harness_keys=_harness_keys(keys, targets.harness) if targets.harness is not None else (),
    )


def _harness_keys(keys: Mapping[str, str], harness: Mapping[str, str]) -> tuple[KeyGrant, ...]:
    """A key a caller of the harness's servers (note 160 §2): its role, no badge, no model;
    the intake key too where the `adapters` server is named (note 163 §7)."""
    callers = (*HARNESS_AGENTS, INTAKE) if INTAKE_SERVER in harness else HARNESS_AGENTS
    return tuple(
        KeyGrant(
            name=harness_key_name(agent),
            key_hash=_key_hash(keys[harness_key_name(agent)]),
            role=harness_role(agent),
            badges=(),
            allowed_models=(),
            budget=None,
        )
        for agent in callers
    )


def _canary_grant(canary: str | None) -> KeyGrant | None:
    """The planted key (note 078): no badge, no model, no budget, and the canary mark."""
    if canary is None:
        return None
    return KeyGrant(
        name=CANARY_ROLE,
        key_hash=_key_hash(canary),
        role=CANARY_ROLE,
        badges=(),
        allowed_models=(),
        budget=None,
        canary=True,
    )


def _route(
    role: str,
    pattern: str,
    route: Route,
    workspace: Workspace,
    endpoints: Mapping[str, BackendEndpoint],
    option: str | None = None,
) -> ModelRoute:
    backend = workspace.models.backends[route.backend]
    return ModelRoute(
        role=role,
        pattern=pattern,
        backend=route.backend,
        kind=backend.kind,
        model=route.model,
        endpoint=endpoints.get(route.backend, BackendEndpoint()),
        temperature=route.temperature,
        max_tokens=route.max_tokens,
        reasoning_effort=route.reasoning_effort,
        verify=route.verify,
        option=option,
    )


def thinking_level(reasoning_effort: str) -> str:
    return THINKING_LEVELS.get(reasoning_effort, reasoning_effort)


def to_verify(plan_: "GatewayPlan") -> tuple[tuple[str, str], ...]:
    """The routes marked to verify before use (note 070): each role and why."""
    return tuple((r.role, r.verify) for r in plan_.routes if r.verify is not None)


def _model_entry(route: ModelRoute) -> dict[str, JsonValue]:
    params: dict[str, JsonValue] = {"model": route.model}
    match route.kind:
        case "ollama":
            provider: JsonValue = "ollama"
            params["baseUrl"] = route.endpoint.base_url
        case "openai_compatible" | "agent_harness":
            # Design note 142 §3: the harness bridge answers as an OpenAI-compatible server.
            provider = "openAI"
            params["baseUrl"] = route.endpoint.base_url
        case "anthropic":
            # B142.7: the key is the gateway's own ANTHROPIC_API_KEY, never written here.
            provider = "anthropic"
            if route.endpoint.base_url:
                params["baseUrl"] = route.endpoint.base_url
        case "vertex_ai":
            provider = "vertex"
            params["vertexProject"] = route.endpoint.project
            params["vertexRegion"] = route.endpoint.region
    settings: dict[str, JsonValue] = {}
    if route.temperature is not None:
        settings["temperature"] = route.temperature
    if route.max_tokens is not None:
        settings["max_tokens"] = route.max_tokens
    if route.kind == "vertex_ai" and route.reasoning_effort is not None:
        # Note 070: other backends' clients send it themselves; Vertex's level is fixed here.
        settings["reasoning_effort"] = thinking_level(route.reasoning_effort)
    entry: dict[str, JsonValue] = {"name": route.role, "provider": provider, "params": params}
    if settings:
        # Customer and judge settings change scores, so callers cannot override them.
        fixed = route.role.startswith(SCORE_CHANGING_FAMILIES)
        entry["overrides" if fixed else "defaults"] = settings
    return entry


def _budgets(budget: Budget | None) -> list[JsonValue]:
    if budget is None:
        return []
    limits = (("Tokens", budget.tokens), ("USD", budget.usd))
    return [
        {
            "name": f"run-{unit.lower()}",
            "limit": {"unit": unit, "amount": amount},
            "window": {"rolling": budget.window},
            "onBudgetExceeded": "Block",
        }
        for unit, amount in limits
        if amount is not None
    ]


def _key_entry(key: KeyGrant, plan_: GatewayPlan, *, llm: bool) -> dict[str, JsonValue]:
    metadata: dict[str, JsonValue] = {
        "name": key.name,
        "role": key.role,
        "badges": key.badges_metadata,
        "run": plan_.run,
        "expiresAt": plan_.expires_at,
    }
    if key.canary:
        metadata["canary"] = "true"
    entry: dict[str, JsonValue] = {"keyHash": key.key_hash, "metadata": metadata}
    if llm:
        entry["allowedModels"] = list(key.allowed_models)
        entry["budgets"] = _budgets(key.budget)
    return entry


def _api_key_policy(entries: list[JsonValue]) -> dict[str, JsonValue]:
    return {
        "mode": "strict",
        "location": {"header": {"name": "authorization", "prefix": "Bearer "}},
        "keys": entries,
    }


def tool_rule(department: str, tools: tuple[str, ...]) -> str:
    """The rule that grants a department's locked tools to its badge holders (note 076)."""
    names = ", ".join(f'"{t}"' for t in tools)
    return (
        f'mcp.tool.target == "{target_name(department)}" && mcp.tool.name in [{names}] '
        f'&& apiKey.badges.contains(",{department},")'
    )


def _target(plan_: GatewayPlan, department: str) -> dict[str, JsonValue]:
    # Note 076: the runtime trusts the caller header only beside the gateway's credential.
    return _mcp_target(
        target_name(department),
        f"{plan_.targets.env_url}/mcp/{department}",
        plan_.targets.env_token_file,
    )


def _harness_targets(plan_: GatewayPlan, harness: Mapping[str, str]) -> list[JsonValue]:
    """Note 160 §1: a target for each of the harness's addresses, each sent the harness's
    own credential (stage B), without which its server answers no request (§3)."""
    return [
        _mcp_target(
            target.name,
            f"{harness[target.server]}{target.path}",
            plan_.targets.harness_token_file,
        )
        for target in harness_targets(harness)
    ]


def _mcp_target(name: str, host: str, token: str | None) -> dict[str, JsonValue]:
    target: dict[str, JsonValue] = {"name": name, "mcp": {"host": host}}
    if token is not None:
        target["policies"] = {
            "backendAuth": {
                "key": {"value": {"file": token}, "location": {"header": {"name": GATEWAY_HEADER}}}
            }
        }
    return target


def trace_attributes(environment: str | None) -> dict[str, JsonValue]:
    """The tracing policy's attributes: `TRACE_ATTRIBUTES`, and for a gateway that serves a
    named environment `habitat.environment` as a string literal of the expression language, so
    every span it emits carries it whatever the request sent (design note 159 §2a, B159.23)."""
    found: dict[str, JsonValue] = dict(TRACE_ATTRIBUTES)
    if environment is not None:
        found[ENVIRONMENT_ATTRIBUTE] = json.dumps(environment)
    return found


def render_value(plan_: GatewayPlan) -> dict[str, JsonValue]:
    # Design note 133: Habitat's own `hand_over` beside each department's locked tools; the
    # env runtime takes it only in a team session.
    tool_rules: list[JsonValue] = [
        {"allow": tool_rule(d, (*plan_.tools.departments[d], HAND_OVER))}
        for d in plan_.departments
        if plan_.tools.departments.get(d)
    ]
    canary = (plan_.canary,) if plan_.canary is not None else ()
    judging = plan_.targets.judging

    def authorization(extra: str) -> dict[str, JsonValue]:
        """Note 097: the judging network's rule, only when compose names the network."""
        found: list[JsonValue] = [{"require": EXPIRY_RULE}, {"require": CANARY_RULE}]
        if judging is not None:
            found.append({"require": extra.format(network=judging)})
        return {"rules": found}

    def tools_policies(keys: tuple[KeyGrant, ...], rules: list[JsonValue]) -> dict[str, JsonValue]:
        """What both tools listeners hold: their own keys and rules, and the same expiry,
        canary and judging rules and caller header."""
        return {
            "apiKey": _api_key_policy([_key_entry(k, plan_, llm=False) for k in (*keys, *canary)]),
            "authorization": authorization(NO_TOOLS_RULE),
            "transformations": {"request": {"set": {AGENT_HEADER: "apiKey.role"}}},
            "mcpAuthorization": {"rules": rules},
        }

    gateways: dict[str, JsonValue] = {"llm": {"port": LLM_PORT}, "mcp": {"port": MCP_PORT}}
    harness: dict[str, JsonValue] = {}
    if plan_.targets.harness is not None:
        # Note 160, stage B: the harness's targets on a listener of their own, which knows
        # the harness's keys alone; the departments' listener below holds nothing of them.
        gateways[HARNESS_GATEWAY] = {"port": HARNESS_PORT}
        harness["routes"] = [
            {
                "gateways": HARNESS_GATEWAY,
                "name": HARNESS_GATEWAY,
                "matches": [{"path": {"exact": MCP_PATH}}],
                "policies": tools_policies(
                    plan_.harness_keys,
                    [{"allow": harness_rule(t)} for t in harness_targets(plan_.targets.harness)],
                ),
                "backends": [
                    {
                        "mcp": {
                            "statefulMode": "stateless",
                            "prefixMode": "always",
                            "targets": _harness_targets(plan_, plan_.targets.harness),
                        }
                    }
                ],
            }
        ]

    return {
        **harness,
        "config": {
            "adminAddr": ADMIN_ADDR,
            "readinessAddr": READINESS_ADDR,
            "statsAddr": STATS_ADDR,
            "database": {"url": BUDGET_DB},
            "storage": {"mode": "hybrid"},
        },
        "gateways": gateways,
        "frontendPolicies": {
            "tracing": {
                "host": plan_.targets.collector,
                "protocol": "grpc",
                "randomSampling": "true",
                "attributes": trace_attributes(plan_.targets.environment),
            },
            "accessLog": {
                "add": dict(ACCESS_LOG_ATTRIBUTES),
                "otlp": {"host": plan_.targets.collector, "protocol": "grpc"},
            },
        },
        "llm": {
            "gateways": "llm",
            "policies": {
                "apiKey": _api_key_policy(
                    [_key_entry(k, plan_, llm=True) for k in (*plan_.model_keys, *canary)]
                ),
                "authorization": authorization(JUDGES_ONLY_RULE),
            },
            "models": [_model_entry(route) for route in plan_.routes],
        },
        "mcp": {
            "gateways": "mcp",
            "statefulMode": "stateless",
            "prefixMode": "always",
            "targets": [_target(plan_, d) for d in plan_.departments],
            "policies": tools_policies(plan_.tool_keys, tool_rules),
        },
    }


def render(plan_: GatewayPlan) -> str:
    """Canonical JSON: byte-identical for equal plans, and valid YAML for agentgateway."""
    return canonical_json(render_value(plan_)) + "\n"
