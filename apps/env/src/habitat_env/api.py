"""HTTP surface of the environment runtime: sessions over REST, tools over MCP (note 013)."""

import contextlib
import importlib.util
import os
from collections.abc import AsyncGenerator, Mapping
from pathlib import Path
from typing import Literal

import anyio.to_thread
from fastapi import FastAPI, Header, HTTPException, Query
from habitat_core.domain import CustomerBrief, TaskRef, ToolSpec
from habitat_core.episode_code import source_digest
from habitat_core.episodes import EpisodeRecord, Termination
from habitat_core.journeys import Journey
from habitat_core.triage import Process
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict
from starlette.routing import Route

from habitat_env import __version__
from habitat_env.core.pools import PoolListing, listing
from habitat_env.core.shape import state_shape
from habitat_env.core.team import Seat
from habitat_env.shell.components import host_from_environ
from habitat_env.shell.config import load_runtime
from habitat_env.shell.logs import quieten_tau
from habitat_env.shell.mcp import department_server
from habitat_env.shell.runtime import (
    CustomerInput,
    EndedError,
    Exchange,
    ForbiddenError,
    InvalidVariantError,
    NotFoundError,
    Offer,
    Runtime,
    SeatRequest,
    SessionOpened,
    SessionRequest,
    department_processes,
)

NAME = "habitat-env"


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


class DepartmentInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    domain: str
    pack: str
    tools: tuple[ToolSpec, ...]
    policy: str = ""
    # Design note 044: the labels triage chooses from; none when the pack declares none.
    processes: tuple[Process, ...] = ()


class Capabilities(BaseModel):
    """What this runtime lets variants do (design notes 026 and 028)."""

    model_config = ConfigDict(frozen=True)

    components: bool
    exposed: bool


class StateSchema(BaseModel):
    model_config = ConfigDict(frozen=True)

    department: str
    task_id: str
    shape: str


class TaskList(BaseModel):
    model_config = ConfigDict(frozen=True)

    tasks: tuple[TaskRef, ...]


class Say(BaseModel):
    model_config = ConfigDict(frozen=True)

    content: str


class Close(BaseModel):
    model_config = ConfigDict(frozen=True)

    reason: Termination = "agent_closed"


def _http(error: Exception) -> HTTPException:
    match error:
        case NotFoundError():
            return HTTPException(status_code=404, detail=str(error))
        case ForbiddenError():
            return HTTPException(status_code=403, detail=str(error))
        case EndedError():
            return HTTPException(status_code=409, detail=str(error))
        case InvalidVariantError():
            return HTTPException(status_code=422, detail=str(error))
        case _:
            raise error


# Design note 069: pack code (resets, tool steps, the customer's model) runs in worker
# threads, and 32 episodes at once need more than anyio's default 40.
THREADS_ENV = "HABITAT_ENV_THREADS"
DEFAULT_THREADS = 64


def threads_from(environ: Mapping[str, str]) -> int:
    value = environ.get(THREADS_ENV, "").strip()
    return max(1, int(value)) if value else DEFAULT_THREADS


def create_app(runtime: Runtime | None = None, threads: int = DEFAULT_THREADS) -> FastAPI:
    servers = {d: department_server(runtime, d) for d in runtime.departments} if runtime else {}
    # The env runtime is not browser-facing: callers are the rollout worker, the gateway and
    # the control plane, so DNS-rebinding protection would only block the gateway's Host.
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp_apps = {
        d: s.streamable_http_app(
            streamable_http_path=f"/mcp/{d}",
            stateless_http=True,
            json_response=True,
            transport_security=security,
        )
        for d, s in servers.items()
    }

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        anyio.to_thread.current_default_thread_limiter().total_tokens = threads
        async with contextlib.AsyncExitStack() as stack:
            for server in servers.values():
                await stack.enter_async_context(server.session_manager.run())
            yield

    app = FastAPI(title="Habitat env", version=__version__, lifespan=lifespan)
    for mcp_app in mcp_apps.values():
        app.router.routes.extend(r for r in mcp_app.routes if isinstance(r, Route))

    code = source_digest(installed_sources("habitat_env", "habitat_core", "habitat_pack_tau"))

    @app.get("/healthz")
    def healthz() -> Health:
        return Health(name=NAME, version=__version__, code=code)

    if runtime is None:
        return app

    @app.get("/capabilities")
    def capabilities() -> Capabilities:
        return Capabilities(
            components=runtime.components is not None, exposed=runtime.allow_exposed
        )

    @app.get("/departments")
    def departments() -> tuple[DepartmentInfo, ...]:
        return tuple(
            DepartmentInfo(
                id=d.id,
                domain=d.domain,
                pack=d.pack,
                tools=runtime.agent_tool_specs(d.id, None),
                policy=d.environment.policy(),
                processes=department_processes(d),
            )
            for d in runtime.departments.values()
        )

    @app.get("/departments/{department}/offer")
    def offer(department: str, retrieval: str | None = None) -> Offer:
        """What the department's sessions offer the agent under a retrieval choice: what a
        harness profile's tool names and retrieval are checked against (note 065)."""
        try:
            return runtime.offer(department, retrieval)
        except (NotFoundError, InvalidVariantError) as error:
            raise _http(error) from error

    @app.get("/departments/{department}/schema")
    def schema(department: str, task_id: str) -> StateSchema:
        """The shape of a train task's start state, for the environment designer (note 027)."""
        try:
            found = runtime.department(department)
            if runtime.task_ref(found, task_id).split != "train":
                raise ForbiddenError("the state's shape is served for train tasks only")
        except (NotFoundError, ForbiddenError) as error:
            raise _http(error) from error
        content = found.environment.reset(task_id, 0).content
        return StateSchema(department=department, task_id=task_id, shape=state_shape(content))

    @app.get("/departments/{department}/tasks")
    def tasks(department: str, split: Literal["train", "validation", "test"] = "train") -> TaskList:
        if split == "test":
            raise HTTPException(
                status_code=403, detail="sealed tasks are listed only by the grader"
            )
        try:
            return TaskList(tasks=runtime.tasks(department, split))
        except NotFoundError as error:
            raise _http(error) from error

    @app.get("/departments/{department}/pools/{task_set}")
    def pool(department: str, task_set: str) -> PoolListing:
        """A task set's tasks outside the catalogue with their case types, never their
        content; 404 naming the set when the department's pack has none (note 104)."""
        try:
            return runtime.pool(department, task_set)
        except NotFoundError as error:
            raise _http(error) from error

    @app.get("/departments/{department}/journeys/listing")
    async def journey_listing(
        department: str,
        company: str | None = None,
        form: Literal["journey", "base", "principal"] = "journey",
        layout: str | None = None,
    ) -> PoolListing:
        """Note 119 amendment of 21 Oct 2026: what a journeys source draws from; design note
        143 §2: one layout's journeys only."""
        try:
            found = await anyio.to_thread.run_sync(
                runtime.journey_listing, department, company, form, layout
            )
        except NotFoundError as error:
            raise _http(error) from error
        name = f"journeys:{company}:{form}" if company is not None else "journeys"
        name = f"{name}@{layout}" if layout is not None else name
        return listing(department, name, found)

    @app.get("/departments/{department}/journeys/{task_id}")
    async def journey(department: str, task_id: str) -> Journey:
        """Design note 127: a journey's visits, in order, for control to play."""
        try:
            return await anyio.to_thread.run_sync(runtime.journey, department, task_id)
        except NotFoundError as error:
            raise _http(error) from error

    @app.post("/departments/{department}/seat")
    async def team_seat(department: str, request: SeatRequest) -> Seat:
        """Design note 143 (B143.6): one seat of the department's team as a session would seat
        it (its policy, tools and the processes its triage offers), without a session."""
        try:
            return await anyio.to_thread.run_sync(runtime.seat_view, department, request)
        except (NotFoundError, InvalidVariantError) as error:
            raise _http(error) from error

    @app.get("/departments/{department}/tasks/{task_id}/brief")
    def brief(department: str, task_id: str) -> CustomerBrief:
        """What a person playing the customer is told; train tasks only (note 034)."""
        try:
            return runtime.brief(department, task_id)
        except (NotFoundError, ForbiddenError) as error:
            raise _http(error) from error

    @app.post("/sessions", status_code=201)
    async def open_session(
        request: SessionRequest, habitat_sealed_token: str | None = Header(default=None)
    ) -> SessionOpened:
        try:
            return await runtime.open(request, habitat_sealed_token)
        except (NotFoundError, ForbiddenError, InvalidVariantError) as error:
            raise _http(error) from error

    @app.get("/sessions/{session_id}/seat")
    def seat(session_id: str) -> SessionOpened:
        """Design note 133: the seated role's view of a team session."""
        try:
            return runtime.seat(session_id)
        except NotFoundError as error:
            raise _http(error) from error

    @app.post("/sessions/{session_id}/say")
    async def say(session_id: str, body: Say, wait: float = Query(default=600, gt=0)) -> Exchange:
        try:
            return await runtime.say(session_id, body.content, wait)
        except (NotFoundError, EndedError) as error:
            raise _http(error) from error

    @app.post("/sessions/{session_id}/listen")
    async def listen(
        session_id: str,
        after: int = Query(default=0, ge=0),
        wait: float = Query(default=600, gt=0),
    ) -> Exchange:
        try:
            return await runtime.listen(session_id, after, wait)
        except NotFoundError as error:
            raise _http(error) from error

    @app.post("/sessions/{session_id}/customer")
    async def customer(session_id: str, body: CustomerInput) -> Exchange:
        try:
            return await runtime.customer(session_id, body)
        except (NotFoundError, ForbiddenError, EndedError) as error:
            raise _http(error) from error

    @app.get("/sessions/{session_id}/customer-tools")
    def customer_tools(session_id: str) -> tuple[ToolSpec, ...]:
        try:
            return runtime.customer_tool_specs(session_id)
        except NotFoundError as error:
            raise _http(error) from error

    @app.get("/sessions/{session_id}/turns")
    async def turns(
        session_id: str, after: int = Query(default=0, ge=0), wait: float = Query(default=0, ge=0)
    ) -> Exchange:
        try:
            return await runtime.turns(session_id, after, wait)
        except NotFoundError as error:
            raise _http(error) from error

    @app.post("/sessions/{session_id}/close")
    async def close(session_id: str, body: Close) -> EpisodeRecord:
        try:
            return await runtime.close(session_id, body.reason)
        except NotFoundError as error:
            raise _http(error) from error

    return app


def sealed_token_from(environ: Mapping[str, str]) -> str | None:
    """The sealed-session token: from `HABITAT_SEALED_TOKEN_FILE` (a compose secret, note
    038) or `HABITAT_SEALED_TOKEN` (`habitat up`)."""
    path = environ.get("HABITAT_SEALED_TOKEN_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return environ.get("HABITAT_SEALED_TOKEN")


def gateway_token_from(environ: Mapping[str, str]) -> str | None:
    """The gateway's credential (design note 076): from `HABITAT_GATEWAY_TOKEN_FILE`, a
    compose secret the gateway reads too. Without it, no session binds to an agent."""
    path = environ.get("HABITAT_GATEWAY_TOKEN_FILE")
    if not path:
        return None
    return Path(path).read_text(encoding="utf-8").strip() or None


def create_app_from_environ() -> FastAPI:
    """For `uvicorn --factory`: workspace, sealed token and the gateway's credential come
    from the environment."""
    quieten_tau(os.environ)
    workspace = os.environ.get("HABITAT_WORKSPACE")
    if not workspace:
        return create_app()  # no workspace mounted: the health check only
    runtime = load_runtime(
        Path(workspace).resolve(),
        sealed_token_from(os.environ),
        components=host_from_environ(os.environ),
        allow_exposed=os.environ.get("HABITAT_ENV_ALLOW_EXPOSED") == "1",
        gateway_token=gateway_token_from(os.environ),
    )
    if isinstance(runtime, tuple):
        raise RuntimeError("; ".join(p.render() for p in runtime))
    return create_app(runtime, threads=threads_from(os.environ))


app = create_app()
