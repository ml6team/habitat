"""The host-side runner as a service (design notes 006 and 026).

Callers such as the env runtime (rules) and the rollout (plugin hooks) post one payload per
call; the runner starts a fresh, hardened gVisor container for it, runs the worker's built-in
entry point and answers with the worker's response. Only the built-ins are reachable:
`module:function` names stay a library feature, never an HTTP one. The runner listens on
127.0.0.1 and runs on the host, where the Docker CLI is; no container holds the engine's
socket.

Sessions (design note 108 §5): `POST /sessions` binds one sandbox (a pool worker, or a native
container) to an episode's version 2 plugins; `POST /sessions/{id}/call` runs one hook in a
fresh interpreter inside it and answers `{"done": ...}` or a broker request `{"broker": ...}`,
which `POST /sessions/{id}/answer` answers; `DELETE /sessions/{id}` ends it. No free sandbox
within 30 s is 503, an unknown or lost session 410: the caller fails the episode as
infrastructure (note 108 §6).

Interpreters (design note 159, B159.38 to B159.44): `POST /interpreters` binds one worker of the
pool reserved for the agents' code to one agent's run; `POST /interpreters/{id}/call` runs one
step's code in the session's one namespace and answers `{"done": ...}` or a tool request
`{"broker": ...}`, which `POST /interpreters/{id}/answer` answers; `DELETE /interpreters/{id}`
ends it. No free interpreter worker within 10 s is 503, an unknown or lost session 410: the
caller ends the agent's run with that error.
"""

import importlib.util
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from habitat_core import plugin_rules
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from habitat_sandbox import __version__
from habitat_sandbox.core import (
    Frame,
    Mount,
    Runtime,
    Sandbox,
    SandboxSpec,
    SessionLostError,
    SessionMisuseError,
    Sessions,
    SessionUnavailableError,
)
from habitat_sandbox.core.pool import BUSY
from habitat_sandbox.shell.docker import DockerSandbox, docker_sessions
from habitat_sandbox.shell.pool import INTERPRETER_ACQUIRE_S, PoolSandbox, interpreter_sessions

NAME = "habitat-sandbox"
ENTRY_POINTS = frozenset({"rules", "plugin", "adapter", "echo", "sha256"})
# The worker runs from a read-only mount in a pinned Python image (note 006, spike 03).
DEFAULT_IMAGE = (
    "python:3.12-slim@sha256:05cda9777409a9c3ffddd94a4c476b79f0769a0b4857f0c7ed9226b6800b0d6f"
)
WORKER_TARGET = "/opt/habitat/worker.py"
CALL_WALL_S = 20.0
# Design notes 051, 052, 108 and 109: the plugin host, the suite runners, the ladder's rungs,
# the session server and its framing, and the shared rules beside the worker, which loads them
# by path; the adapter host with the adapter rules and the kit (note 163 §6); the workspace's
# plugin suites, read-only, when given.
SIBLINGS = {
    "habitat_sandbox.plugin_host": "/opt/habitat/plugin_host.py",
    "habitat_sandbox.plugin_suite": "/opt/habitat/plugin_suite.py",
    "habitat_sandbox.plugin_suite_v2": "/opt/habitat/plugin_suite_v2.py",
    "habitat_sandbox.plugin_ladder": "/opt/habitat/plugin_ladder.py",
    "habitat_sandbox.session": "/opt/habitat/session.py",
    "habitat_sandbox.interpreter": "/opt/habitat/interpreter.py",
    "habitat_sandbox.pool_worker": "/opt/habitat/pool_worker.py",
    "habitat_core.plugin_rules": "/opt/habitat/plugin_rules.py",
    "habitat_sandbox.adapter_host": "/opt/habitat/adapter_host.py",
    "habitat_core.adapter_rules": "/opt/habitat/adapter_rules.py",
    "habitat_core.adapter_kit": "/opt/habitat/adapter_kit.py",
}
SUITES_TARGET = "/opt/habitat/suites"
SUITES_ENV = "HABITAT_SANDBOX_SUITES"


class Health(BaseModel):
    name: str
    version: str
    runtime: Runtime | None
    # Design note 154 §7 (B154.11): a pool names how many sandboxes it has, so a caller can
    # ask no more at once; a single sandbox names none.
    workers: int | None = None


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


PluginName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Hook = Annotated[str, Field(pattern="^(" + "|".join(plugin_rules.HOOKS_V2) + ")$")]


class SessionPlugin(Body):
    # Fields beyond the contract's (an artefact's id or protocol) are ignored, never run.
    model_config = ConfigDict(extra="ignore", strict=True)

    name: PluginName
    source: str
    hooks: list[Hook]
    manifest: dict[str, Any]


class SessionOpen(Body):
    plugins: list[SessionPlugin]


class SessionCall(Body):
    plugin: str
    hook: str
    event: dict[str, Any]
    state: dict[str, Any]


class BrokerResult(Body):
    content: str
    error: bool


class BrokerRefusal(Body):
    refused: str


class SessionAnswer(Body):
    result: BrokerResult | BrokerRefusal


Identifier = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")]


class InterpreterCall(Body):
    code: str
    variables: dict[str, Any] = Field(default_factory=dict[str, Any])
    tools: list[Identifier] = Field(default_factory=list[str])
    fields: list[Identifier] = Field(default_factory=list[str])


class InterpreterAnswer(Body):
    # `{"value": ...}` or `{"error": "..."}`; anything else reaches the code as an error.
    result: dict[str, Any]


def _json_result(result: dict[str, Any]) -> dict[str, Any]:
    """A tool's answer that is not JSON (a NaN) reaches the code as an error (B159.40)."""
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return {"error": "the tool's answer is not JSON"}
    return result


def _session_error(error: Exception) -> HTTPException:
    """503: no sandbox for the session; 410: unknown or lost; 409: a request out of turn."""
    if isinstance(error, SessionUnavailableError):
        status = 503
    elif isinstance(error, SessionLostError):
        status = 410
    else:
        status = 409
    return HTTPException(status_code=status, detail=str(error))


def module_file(name: str) -> str:
    spec = importlib.util.find_spec(name)
    if spec is None or spec.origin is None:
        raise RuntimeError(f"{name} is not installed")
    return spec.origin


def worker_file() -> str:
    return module_file("habitat_sandbox.worker")


def worker_mounts(suites: str | None = None) -> tuple[Mount, ...]:
    """The worker and the files it loads beside it, and the suites when the directory exists."""
    mounts = [
        Mount(source=worker_file(), target=WORKER_TARGET),
        *(Mount(source=module_file(name), target=target) for name, target in SIBLINGS.items()),
    ]
    if suites and Path(suites).is_dir():
        mounts.append(Mount(source=str(Path(suites).resolve()), target=SUITES_TARGET))
    return tuple(mounts)


def spec_from_environ(environ: Mapping[str, str]) -> SandboxSpec:
    """gVisor unless a profile allows `runc` explicitly (ADR sandboxing)."""
    runtime: Runtime = "runc" if environ.get("HABITAT_SANDBOX_RUNTIME") == "runc" else "runsc"
    return SandboxSpec(
        image=environ.get("HABITAT_SANDBOX_IMAGE", DEFAULT_IMAGE),
        runtime=runtime,
        wall_s=CALL_WALL_S,
        ro_mounts=worker_mounts(environ.get(SUITES_ENV)),
        worker_command=("python", "-I", WORKER_TARGET),
    )


def create_app(
    sandbox: Sandbox | None = None,
    runtime: Runtime | None = None,
    sessions: Sessions | None = None,
    workers: int | None = None,
    interpreters: Sessions | None = None,
) -> FastAPI:
    app = FastAPI(title=NAME, version=__version__)

    @app.get("/healthz", response_model_exclude_none=True)
    def healthz() -> Health:  # pyright: ignore[reportUnusedFunction]
        return Health(name=NAME, version=__version__, runtime=runtime, workers=workers)

    @app.post("/call/{entrypoint}")
    async def call(entrypoint: str, request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        if entrypoint not in ENTRY_POINTS:
            raise HTTPException(status_code=404, detail=f"no entry point {entrypoint!r}")
        if sandbox is None:
            raise HTTPException(status_code=503, detail="this runner has no sandbox")
        # Off the event loop: a call may wait up to 30 s for a free pool worker, and sessions'
        # requests must not wait behind it.
        result = await run_in_threadpool(sandbox.call, entrypoint, await request.body())
        if any(problem.code == BUSY for problem in result.problems):
            # Design note 074 (B074.5): every pool worker busy or restarting past the deadline.
            raise HTTPException(status_code=503, detail=result.problems[0].message)
        headers = {
            "habitat-sandbox-outcome": result.outcome,
            "habitat-sandbox-runtime": result.runtime,
            "habitat-sandbox-policy": result.policy_hash,
        }
        if result.outcome == "ok":
            return Response(result.stdout, media_type="application/octet-stream", headers=headers)
        return JSONResponse(
            status_code=502,
            headers=headers,
            content={
                "outcome": result.outcome,
                "problems": [p.message for p in result.problems],
                "stderr": result.stderr_tail[-500:],
            },
        )

    def live() -> Sessions:
        if sessions is None:
            raise HTTPException(status_code=503, detail="this runner has no sandbox sessions")
        return sessions

    @app.post("/sessions", status_code=201)
    def open_session(body: SessionOpen) -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        try:
            return {"session": live().open([p.model_dump() for p in body.plugins])}
        except (SessionUnavailableError, SessionLostError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.post("/sessions/{session_id}/call")
    def session_call(session_id: str, body: SessionCall) -> Frame:  # pyright: ignore[reportUnusedFunction]
        try:
            return live().call(session_id, body.model_dump())
        except (SessionLostError, SessionMisuseError) as error:
            raise _session_error(error) from error

    @app.post("/sessions/{session_id}/answer")
    def session_answer(session_id: str, body: SessionAnswer) -> Frame:  # pyright: ignore[reportUnusedFunction]
        try:
            return live().answer(session_id, body.result.model_dump())
        except (SessionLostError, SessionMisuseError) as error:
            raise _session_error(error) from error

    @app.delete("/sessions/{session_id}", status_code=204)
    def close_session(session_id: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        try:
            live().close(session_id)
        except SessionLostError as error:
            raise _session_error(error) from error
        return Response(status_code=204)

    def agents() -> Sessions:
        if interpreters is None:
            raise HTTPException(status_code=503, detail="this runner has no interpreter workers")
        return interpreters

    @app.post("/interpreters", status_code=201)
    def open_interpreter() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        try:
            return {"interpreter": agents().open([])}
        except (SessionUnavailableError, SessionLostError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.post("/interpreters/{interpreter_id}/call")
    def interpreter_call(interpreter_id: str, body: InterpreterCall) -> Frame:  # pyright: ignore[reportUnusedFunction]
        try:
            return agents().call(interpreter_id, body.model_dump())
        except (SessionLostError, SessionMisuseError) as error:
            raise _session_error(error) from error

    @app.post("/interpreters/{interpreter_id}/answer")
    def interpreter_answer(interpreter_id: str, body: InterpreterAnswer) -> Frame:  # pyright: ignore[reportUnusedFunction]
        try:
            return agents().answer(interpreter_id, _json_result(body.result))
        except (SessionLostError, SessionMisuseError) as error:
            raise _session_error(error) from error

    @app.delete("/interpreters/{interpreter_id}", status_code=204)
    def close_interpreter(interpreter_id: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        try:
            agents().close(interpreter_id)
        except SessionLostError as error:
            raise _session_error(error) from error
        return Response(status_code=204)

    return app


def create_app_from_environ() -> FastAPI:
    """For `uvicorn --factory`: the image and runtime come from the environment."""
    spec = spec_from_environ(os.environ)
    sandbox = DockerSandbox(spec=spec)
    return create_app(sandbox, spec.runtime, sessions=docker_sessions(sandbox))


POOL_ENV = "HABITAT_SANDBOX_POOL"
INTERPRETERS_ENV = "HABITAT_SANDBOX_INTERPRETERS"


def _sockets(environ: Mapping[str, str], name: str) -> tuple[Path, ...]:
    return tuple(Path(p.strip()) for p in environ.get(name, "").split(",") if p.strip())


def pool_from_environ(environ: Mapping[str, str]) -> PoolSandbox:
    """The pool's worker sockets (`HABITAT_SANDBOX_POOL`, comma-separated) and the runtime the
    workers were declared with: `runsc-uds`, or `runc` when a person asked for it (note 074)."""
    sockets = _sockets(environ, POOL_ENV)
    if not sockets:
        raise RuntimeError(f"{POOL_ENV} names no worker socket")
    runtime: Runtime = "runc" if environ.get("HABITAT_SANDBOX_RUNTIME") == "runc" else "runsc-uds"
    return PoolSandbox(workers=sockets, runtime=runtime)


def interpreters_from_environ(environ: Mapping[str, str]) -> PoolSandbox | None:
    """The workers reserved for the agents' interpreters (`HABITAT_SANDBOX_INTERPRETERS`,
    comma-separated), or None when the variable names none. A socket of the plugin pool is
    refused: an interpreter never takes a plugin's worker, nor a plugin an interpreter's
    (B159.44)."""
    sockets = _sockets(environ, INTERPRETERS_ENV)
    if not sockets:
        return None
    shared = set(sockets) & set(_sockets(environ, POOL_ENV))
    if shared:
        names = ", ".join(sorted(map(str, shared)))
        raise RuntimeError(f"{INTERPRETERS_ENV} and {POOL_ENV} both name {names}")
    runtime: Runtime = "runc" if environ.get("HABITAT_SANDBOX_RUNTIME") == "runc" else "runsc-uds"
    return PoolSandbox(workers=sockets, runtime=runtime, acquire_s=INTERPRETER_ACQUIRE_S)


def create_pool_app(environ: Mapping[str, str]) -> FastAPI:
    """The dispatcher over the pool's workers, its health naming how many (B154.11), and over
    the interpreter workers when the environment names them."""
    pool = pool_from_environ(environ)
    reserved = interpreters_from_environ(environ)
    return create_app(
        pool,
        pool.runtime,
        sessions=pool.sessions,
        workers=len(pool.workers),
        interpreters=None if reserved is None else interpreter_sessions(reserved),
    )


def create_pool_app_from_environ() -> FastAPI:
    """For `uvicorn --factory` in compose: the dispatcher over the pool's workers."""
    return create_pool_app(os.environ)
