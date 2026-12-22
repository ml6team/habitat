"""HTTP surface of the rollout worker: run one episode on a session (design notes 015, 041,
051, 107, 108), and ask one decision again on a recorded prefix (design note 141)."""

import asyncio
import importlib.util
import os
from collections.abc import AsyncGenerator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import cast

import httpx
from fastapi import FastAPI, HTTPException
from habitat_core.context import module_problems, ownership_problems
from habitat_core.domain import ModelEndpoint, ToolSpec, Turn, Value
from habitat_core.episode_code import source_digest
from habitat_core.episodes import GATEWAY_BUDGET_ERROR, EpisodeSummary
from habitat_core.floor_types import PlanReply, PlanView
from habitat_core.harness import HarnessSettings
from habitat_core.harness import ownership_problems as profile_problems
from habitat_core.screen import StepAnswer
from habitat_core.traces import SEALED_HEADER, EpisodeTrace, headers_of
from habitat_core.triage import Process, TriageReply, TriageRequest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from pydantic import BaseModel, ConfigDict, Field

from habitat_rollout import __version__
from habitat_rollout.core.harness import offered_tools
from habitat_rollout.core.plugins import plugin_problems, provided_specs
from habitat_rollout.shell.calls import GatewayBudgetError
from habitat_rollout.shell.episode import (
    HARNESS,
    AgentSpec,
    Opening,
    decide_step,
    run_episode,
)
from habitat_rollout.shell.modules import (
    DecideFn,
    default_instructions,
    language_model,
    make_resolve,
    make_sub_agents,
    optional_instructions,
)
from habitat_rollout.shell.planner import LmFactory, make_plan
from habitat_rollout.shell.plugins import (
    SANDBOX_ENV,
    PluginHost,
    SandboxSessions,
    SandboxUnavailableError,
    host_from_environ,
    sessions_from_environ,
)
from habitat_rollout.shell.ports import Desk, HttpDesk, McpTools, Tools
from habitat_rollout.shell.triage import Complete, dspy_complete, make_triage, triage_once


class Health(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    # Design note 130 §7: the digest of the code this service runs.
    code: str


def installed_sources(*packages: str) -> dict[str, bytes]:
    """The Python sources of installed packages by package-relative path (design note 130
    §7); a package not installed adds nothing."""
    files: dict[str, bytes] = {}
    for name in packages:
        spec = importlib.util.find_spec(name)
        for root in (spec.submodule_search_locations or []) if spec else []:
            base = Path(root)
            for path in sorted(base.rglob("*.py")):
                files[f"{name}/{path.relative_to(base).as_posix()}"] = path.read_bytes()
    return files


class HarnessInfo(BaseModel):
    """A harness's modules and their default instructions, the seed context (note 020); its
    default profile, the seed harness (note 041); and the optional modules' default
    instructions, which a context round fills into a parent that lacks them (note 107 §7)."""

    model_config = ConfigDict(frozen=True)

    name: str
    modules: dict[str, str]
    profile: HarnessSettings = Field(default_factory=HarnessSettings)
    optional: dict[str, str] = Field(default_factory=dict[str, str])


class EpisodeRequest(Value):
    """`mcp_key` and `tool_prefix` are set when tools go through agentgateway. `sealed` is set
    by the grader alone, for a sealed episode (design note 095)."""

    session_id: str
    env_url: str
    mcp_url: str
    mcp_key: str | None = Field(default=None, repr=False)
    tool_prefix: str = ""
    agent: AgentSpec
    opening: Opening
    models: dict[str, ModelEndpoint]
    sealed: bool = False
    # Design note 150 §4: an open episode's run, case, episode and trace context, which the
    # tool client sends as default headers. A request without it plays as before; a sealed
    # episode never carries it (B150.12).
    trace: EpisodeTrace | None = Field(default=None, exclude_if=lambda value: value is None)


class DecisionRequest(Value):
    """Design note 141 §2 (B141.6): one decision asked again on a recorded prefix, as a seated
    role: what `/episodes` carries without the session (the seat's agent with its context,
    profile and plugins; the opening's policy, tools, department and processes; the models),
    the prefix (the recorded transcript up to the decision) and the label triage gave the
    episode, so the delivered playbook items and exemplars are the episode's."""

    agent: AgentSpec
    policy: str
    tools: tuple[ToolSpec, ...]
    department: str | None = None
    processes: tuple[Process, ...] = ()
    models: dict[str, ModelEndpoint]
    prefix: tuple[Turn, ...]
    intent: str | None = None


class PlanRequestBody(Value):
    """A plan request from the town engine (note 033): what the agent knows, and its role."""

    view: PlanView
    role_card: str
    model: ModelEndpoint


# Design note 069: model calls run in worker threads, and 32 episodes at once need more than
# asyncio's default pool (cores + 4, 14 on a 10-core machine).
THREADS_ENV = "HABITAT_ROLLOUT_THREADS"
DEFAULT_THREADS = 64


def threads_from(environ: Mapping[str, str]) -> int:
    value = environ.get(THREADS_ENV, "").strip()
    return max(1, int(value)) if value else DEFAULT_THREADS


# How a request's session is reached (the desk and the tools), and how resolve is built: the
# defaults open HTTP and MCP and call the model; tests pass in-memory fakes.
Opener = Callable[["EpisodeRequest"], AbstractAsyncContextManager[tuple[Desk, Tools]]]
ResolveFactory = Callable[..., DecideFn]


def tool_headers(request: "EpisodeRequest") -> dict[str, str]:
    """What every request to the department's tools carries: the tool key through the gateway;
    the sealed mark on a sealed episode, which the gateway records on the tool span so the
    collector keeps it out of every advisory platform (design note 095); and an open
    episode's run, case, episode and trace context (design note 150 §4), which the gateway
    records on its spans and joins the episode's trace by. They are the tool client's default
    headers, so listing and discovery calls carry them too. A sealed episode sends the mark
    as before and nothing of a trace, whatever its request names (B150.12)."""
    traced = headers_of(request.trace) if request.trace is not None and not request.sealed else {}
    return {
        **({"authorization": f"Bearer {request.mcp_key}"} if request.mcp_key else {}),
        **({SEALED_HEADER: "true"} if request.sealed else {}),
        **traced,
    }


@asynccontextmanager
async def open_session(request: "EpisodeRequest") -> AsyncGenerator[tuple[Desk, Tools]]:
    timeout = httpx.Timeout(connect=10, read=900, write=60, pool=10)
    tools_http = create_mcp_http_client(headers=tool_headers(request))
    transport = streamable_http_client(request.mcp_url, http_client=tools_http)
    async with (
        httpx.AsyncClient(timeout=timeout) as http,
        tools_http,
        Client(transport) as mcp,  # type: ignore[arg-type]
    ):
        yield (
            HttpDesk(http, request.env_url, request.session_id),
            McpTools(mcp, request.session_id, request.tool_prefix),
        )


def checked_agent(
    agent: AgentSpec, plugin_host: PluginHost | None, sessions: SandboxSessions | None
) -> HarnessSettings:
    """The agent's harness settings, or 422 for a harness, context, profile or plugin set this
    rollout will not run (notes 020, 041, 051 and 108)."""
    if agent.harness != HARNESS:
        raise HTTPException(status_code=422, detail=f"unknown harness {agent.harness!r}")
    context = agent.context
    if context is not None:
        misfit = (
            *ownership_problems(context, agent.id, agent.harness),
            *module_problems(context, agent.modules),
        )
        if misfit:
            raise HTTPException(status_code=422, detail="; ".join(misfit))
    profile = agent.profile
    if profile is not None:
        misfit = profile_problems(profile, agent.id, agent.harness)
        if misfit:
            raise HTTPException(status_code=422, detail="; ".join(misfit))
    settings = profile.settings if profile else HarnessSettings()
    if settings.plugins or agent.plugins:
        # Design note 051: the profile's plugins, exactly, and only through the sandbox.
        misfit = plugin_problems(settings, agent.plugins)
        if misfit:
            raise HTTPException(status_code=422, detail="; ".join(misfit))
        # Version 1 plugins run one container a call (note 051), version 2 ones in a session
        # for the episode (note 108 §5): both only in the sandbox runner.
        versions = {plugin.version for plugin in agent.plugins}
        if (1 in versions and plugin_host is None) or (2 in versions and sessions is None):
            raise HTTPException(
                status_code=422,
                detail="the profile names plugins, and plugins run only in the sandbox runner: "
                f"this rollout has none ({SANDBOX_ENV} is not set)",
            )
    return settings


def resolve_for(
    agent: AgentSpec,
    settings: HarnessSettings,
    tools: tuple[ToolSpec, ...],
    models: Mapping[str, ModelEndpoint],
    resolver: ResolveFactory,
) -> tuple[DecideFn, ModelEndpoint]:
    """Resolve's decision on the offered tools, and its model; 422 without one."""
    context = agent.context
    instructions = context.instructions if context else {}
    resolve = models.get("resolve")
    if resolve is None:
        raise HTTPException(status_code=422, detail="the resolve module needs a model")
    # Design note 107 §3: a context's guide joins its tool's description, in place of the
    # profile's note for that tool.
    guides = context.tool_guides if context else {}
    offered = offered_tools(tools, settings, guides)
    # Design note 108 §3: a version 2 plugin's provided tools are offered beside the
    # department's, as its manifest declares them; one that shadows a department's tool is
    # not, and the episode reports its plugin's error.
    provided = provided_specs(agent.plugins, (t.name for t in tools))
    decide = resolver(
        resolve, (*offered, *provided), instructions.get("resolve"), settings.instructions_at
    )
    return decide, resolve


async def serve_episode(
    request: EpisodeRequest,
    complete: Complete,
    plugin_host: PluginHost | None = None,
    opener: Opener = open_session,
    resolver: ResolveFactory = make_resolve,
    sessions: SandboxSessions | None = None,
) -> EpisodeSummary:
    settings = checked_agent(request.agent, plugin_host, sessions)
    context = request.agent.context
    instructions = context.instructions if context else {}
    decide, resolve = resolve_for(
        request.agent, settings, request.opening.tools, request.models, resolver
    )
    triage_model = request.models.get("triage")
    processes = request.opening.processes
    # Triage's prompt is the one the trainer trains on (note 044), so the profile's
    # placement moves resolve's instructions only (note 041).
    triage = (
        make_triage(triage_model, instructions.get("triage"), processes, complete)
        if triage_model is not None and processes
        else None
    )
    # The planner and the verifier run with the context's instructions for them, and the
    # verifier reads the department's digest (design note 107 §3).
    verify, planner = make_sub_agents(resolve, settings, context, request.opening.department)
    try:
        async with opener(request) as (desk, tools):
            return await run_episode(
                request.agent,
                request.opening,
                decide=decide,
                triage=triage,
                desk=desk,
                tools=tools,
                verify=verify,
                plan=planner,
                # Only the plugin artefacts and the hooks' inputs reach the sandbox: never the
                # request's model endpoints, tool key or session (B051.3, B108.7).
                plugin_host=plugin_host if request.agent.plugins else None,
                sessions=sessions if request.agent.plugins else None,
            )
    except (httpx.HTTPError, OSError, RuntimeError) as error:
        # A spent gateway budget is one too: the summary starts with its name, which control
        # neither grades nor retries (design note 103).
        return failed(request, error)
    except BaseExceptionGroup as group:
        # The MCP client's task group reports a dropped connection as a group (note 069):
        # the infrastructure's error, which control retries instead of grading.
        leaf = first_leaf(group)
        if isinstance(leaf, httpx.HTTPError | OSError | RuntimeError) or (
            type(leaf).__name__ in TRANSPORT_ERRORS
        ):
            return failed(request, leaf)
        if upstream_failure(leaf):
            # Found by L2's stub check: the gateway names a connection to its upstream (the
            # environment runtime) that dropped; the infrastructure's, reported under the
            # transport error's name so control retries it (note 102).
            return failed(request, leaf, name=UPSTREAM_DROPPED)
        raise


async def serve_step(
    request: DecisionRequest,
    plugin_host: PluginHost | None = None,
    resolver: ResolveFactory = make_resolve,
    sessions: SandboxSessions | None = None,
) -> StepAnswer:
    """B141.6: the next outward action on the prefix, through the decision path an episode
    runs; no tool runs, no env session opens and no episode plays. A model, a tool route or
    the sandbox that cannot be reached answers 503, which the caller may ask again."""
    settings = checked_agent(request.agent, plugin_host, sessions)
    decide, resolve = resolve_for(request.agent, settings, request.tools, request.models, resolver)
    verify, _ = make_sub_agents(resolve, settings, request.agent.context, request.department)
    opening = Opening(
        policy=request.policy,
        tools=request.tools,
        transcript=request.prefix,
        processes=request.processes,
        department=request.department,
    )
    try:
        return await decide_step(
            request.agent,
            opening,
            intent=request.intent,
            decide=decide,
            verify=verify,
            plugin_host=plugin_host if request.agent.plugins else None,
            sessions=sessions if request.agent.plugins else None,
        )
    except GatewayBudgetError as error:
        # Design note 103: a spent budget is neither retried nor the step's fault; the detail
        # starts with the error's name, as an episode's summary does.
        detail = f"{GATEWAY_BUDGET_ERROR}: {error}"[:500]
        raise HTTPException(status_code=409, detail=detail) from error
    except (httpx.HTTPError, OSError, RuntimeError, SandboxUnavailableError) as error:
        detail = f"{type(error).__name__}: {error}"[:500]
        raise HTTPException(status_code=503, detail=detail) from error


# What the MCP client's transport (its own HTTP stack) raises when a connection drops.
TRANSPORT_ERRORS = frozenset(
    {
        "ReadError", "WriteError", "ConnectError", "RemoteProtocolError", "ReadTimeout",
        "WriteTimeout", "ConnectTimeout", "PoolTimeout", "NetworkError", "TransportError",
    }
)  # fmt: skip


# How agentgateway reports a tool call it could not deliver to its upstream (spike 01).
UPSTREAM_MARKERS = ("http upstream error", "upstream call failed")


# The MCP client's own name for a dropped connection, which `transient_summary` reads.
UPSTREAM_DROPPED = "RemoteProtocolError"


def upstream_failure(error: BaseException) -> bool:
    """An MCP error in which the gateway names its upstream connection as what failed."""
    return type(error).__name__ == "MCPError" and any(
        marker in str(error) for marker in UPSTREAM_MARKERS
    )


def first_leaf(group: BaseExceptionGroup[BaseException]) -> BaseException:
    """The first error a group of groups holds."""
    found: BaseException = group.exceptions[0] if group.exceptions else group
    if isinstance(found, BaseExceptionGroup):
        return first_leaf(cast(BaseExceptionGroup[BaseException], found))
    return found


def failed(
    request: "EpisodeRequest", error: BaseException, name: str | None = None
) -> EpisodeSummary:
    return EpisodeSummary(
        agent=request.agent.id,
        harness=request.agent.harness,
        steps=0,
        tool_calls=0,
        termination="harness_error",
        error=f"{name or type(error).__name__}: {error}"[:500],
    )


def create_app(
    lm_for: LmFactory = language_model,
    complete: Complete | None = None,
    *,
    plugin_host: PluginHost | None = None,
    environ: Mapping[str, str] | None = None,
    opener: Opener = open_session,
    resolver: ResolveFactory = make_resolve,
    sessions: SandboxSessions | None = None,
) -> FastAPI:
    """`plugin_host` and `sessions`, or the sandbox runner at `HABITAT_SANDBOX_URL` (notes 051
    and 108); none refuses every profile that names a plugin. Model calls run on a pool of
    `HABITAT_ROLLOUT_THREADS` threads (note 069)."""
    found = os.environ if environ is None else environ

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        pool = ThreadPoolExecutor(max_workers=threads_from(found), thread_name_prefix="model")
        asyncio.get_running_loop().set_default_executor(pool)
        try:
            yield
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Habitat rollout", version=__version__, lifespan=lifespan)
    call = complete or dspy_complete(lm_for)
    host = plugin_host or host_from_environ(found)
    runner_sessions = sessions or sessions_from_environ(found)

    code = source_digest(installed_sources("habitat_rollout", "habitat_core"))

    @app.get("/healthz")
    def healthz() -> Health:
        return Health(name="habitat-rollout", version=__version__, code=code)

    @app.post("/episodes")
    async def episodes(request: EpisodeRequest) -> EpisodeSummary:
        return await serve_episode(request, call, host, opener, resolver, runner_sessions)

    @app.post("/step")
    async def step(request: DecisionRequest) -> StepAnswer:
        """One decision on a recorded prefix as a seated role (design note 141 §2)."""
        return await serve_step(request, host, resolver, runner_sessions)

    @app.post("/triage")
    async def triage(request: TriageRequest) -> TriageReply:
        """One triage decision on an opening: no session, no tools (design note 044)."""
        return await triage_once(request, call)

    @app.post("/plans")
    async def plans(request: PlanRequestBody) -> PlanReply:
        """The agent's day plan through its planning role; never invents blocks (B033.6)."""
        return await make_plan(request.view, request.role_card, request.model, lm_for)

    @app.get("/harness/{name}")
    def harness(name: str) -> HarnessInfo:
        if name != HARNESS:
            raise HTTPException(status_code=404, detail=f"unknown harness {name!r}")
        return HarnessInfo(
            name=HARNESS,
            modules=default_instructions(),
            profile=HarnessSettings(),
            optional=optional_instructions(),
        )

    return app


app = create_app()
