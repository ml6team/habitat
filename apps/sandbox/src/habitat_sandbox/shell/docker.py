"""The `docker` backend: a fresh container per call, started host-side through the CLI.

Runs where the Docker API is legitimately available (development, tests, the
host-side runner), never inside a container: no container gets the Docker socket
(ADR sandboxing). Effects (the process runner, call ids, the clock, the caller's
environment) are parameters, so the logic is testable without an engine.

A session (design note 108 §5) is one `docker run -i` container for a whole episode, hardened
as every call's container, serving the session's frames over its standard input and output
(`session.py --serve`); closing it removes the container.
"""

import contextlib
import json
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from habitat_core.problems import Problems

from habitat_sandbox.core import (
    SandboxResult,
    SandboxSpec,
    SessionUnavailableError,
    classify,
    cli_env,
    container_name,
    docker_argv,
    policy_hash,
    runtime_problems,
    validate,
    worker_request,
)
from habitat_sandbox.session import WALL_S, FrameLink, LinkClosedError
from habitat_sandbox.shell.sessions import SessionRegistry

STDERR_TAIL_BYTES = 2_000
ENGINE_TIMEOUT_S = 30.0
# The session server mounted beside the worker (`api.SIBLINGS`).
SESSION_COMMAND = ("python", "-I", "/opt/habitat/session.py", "--serve")


@dataclass(frozen=True, slots=True)
class Completed:
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool


class Runner(Protocol):
    def __call__(
        self, argv: Sequence[str], *, stdin: bytes, timeout_s: float | None, env: Mapping[str, str]
    ) -> Completed: ...


def subprocess_runner(
    argv: Sequence[str], *, stdin: bytes, timeout_s: float | None, env: Mapping[str, str]
) -> Completed:
    """Runs a command; on timeout the command (the docker CLI, not the container) is killed."""
    try:
        done = subprocess.run(
            list(argv),
            input=stdin,
            capture_output=True,
            timeout=timeout_s,
            env=dict(env),
            check=False,
        )
    except subprocess.TimeoutExpired as expired:
        return Completed(None, _as_bytes(expired.stdout), _as_bytes(expired.stderr), True)
    return Completed(done.returncode, done.stdout, done.stderr, False)


def _as_bytes(output: bytes | str | None) -> bytes:
    if output is None:
        return b""
    return output.encode() if isinstance(output, str) else output


def engine_runtimes(runner: Runner, env: Mapping[str, str]) -> frozenset[str] | None:
    """The runtimes the engine has registered, or None when it cannot be asked."""
    done = runner(
        ("docker", "info", "--format", "{{json .Runtimes}}"),
        stdin=b"",
        timeout_s=ENGINE_TIMEOUT_S,
        env=env,
    )
    if done.exit_code != 0:
        return None
    try:
        runtimes: object = json.loads(done.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(runtimes, dict):
        return None
    return frozenset(str(name) for name in cast("dict[object, object]", runtimes))


def _new_call_id() -> str:
    return uuid.uuid4().hex[:12]


def _environ() -> Mapping[str, str]:
    return dict(os.environ)


@dataclass(frozen=True, slots=True)
class DockerSandbox:
    """The `Sandbox` port on a local engine: one fresh container per call."""

    spec: SandboxSpec
    allow_runc: bool = False
    runner: Runner = subprocess_runner
    new_call_id: Callable[[], str] = _new_call_id
    clock: Callable[[], float] = time.monotonic
    environ: Mapping[str, str] = field(default_factory=_environ)

    def call(self, entrypoint: str, payload: bytes) -> SandboxResult:
        return self._run(self.spec.worker_command, worker_request(entrypoint, payload))

    def exec(self, argv: Sequence[str]) -> SandboxResult:
        return self._run(tuple(argv), b"")

    def _refused(self, call_id: str, problems: Problems) -> SandboxResult:
        return SandboxResult(
            call_id=call_id,
            runtime=self.spec.runtime,
            policy_hash=policy_hash(self.spec),
            outcome="refused",
            exit_code=None,
            stdout=b"",
            stderr_tail="",
            problems=problems,
            wall_ms=0.0,
        )

    def _run(self, command: Sequence[str], stdin: bytes) -> SandboxResult:
        call_id = self.new_call_id()
        problems = validate(self.spec, allow_runc=self.allow_runc)
        if problems:
            return self._refused(call_id, problems)
        env = cli_env(self.environ)
        problems = runtime_problems(self.spec, engine_runtimes(self.runner, env))
        if problems:
            return self._refused(call_id, problems)

        started = self.clock()
        done = self.runner(
            docker_argv(self.spec, call_id, command),
            stdin=stdin,
            timeout_s=self.spec.wall_s,
            env=env,
        )
        if done.timed_out:
            # Killing the CLI leaves the container running; remove it explicitly.
            self.runner(
                ("docker", "rm", "--force", container_name(call_id)),
                stdin=b"",
                timeout_s=ENGINE_TIMEOUT_S,
                env=env,
            )
        wall_ms = (self.clock() - started) * 1000
        return SandboxResult(
            call_id=call_id,
            runtime=self.spec.runtime,
            policy_hash=policy_hash(self.spec),
            outcome=classify(done.exit_code, timed_out=done.timed_out),
            exit_code=done.exit_code,
            stdout=done.stdout,
            stderr_tail=done.stderr[-STDERR_TAIL_BYTES:].decode("utf-8", errors="replace"),
            problems=(),
            wall_ms=wall_ms,
        )


# --- Sessions --------------------------------------------------------------------------------


class Popener(Protocol):
    def __call__(
        self, argv: Sequence[str], env: Mapping[str, str]
    ) -> "subprocess.Popen[bytes]": ...


def popen_attached(argv: Sequence[str], env: Mapping[str, str]) -> "subprocess.Popen[bytes]":
    return subprocess.Popen(
        list(argv),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(env),
    )


def _drain(stream: Any, into: list[bytes]) -> None:
    with contextlib.suppress(OSError, ValueError):
        while chunk := stream.read(4096):
            into.append(chunk)
            del into[:-4]


def docker_sessions(
    sandbox: DockerSandbox,
    *,
    popen: Popener = popen_attached,
    command: Sequence[str] = SESSION_COMMAND,
    open_s: float = ENGINE_TIMEOUT_S,
) -> SessionRegistry:
    """Sessions on a local engine: one hardened container per session, named after it, fail
    closed like a call (an invalid spec or a missing runtime starts nothing)."""

    def opener(session_id: str, plugins: Sequence[Mapping[str, Any]]) -> FrameLink:
        spec = sandbox.spec
        env = cli_env(sandbox.environ)
        problems = validate(spec, allow_runc=sandbox.allow_runc) or runtime_problems(
            spec, engine_runtimes(sandbox.runner, env)
        )
        if problems:
            raise SessionUnavailableError("; ".join(problem.render() for problem in problems))
        name = container_name(session_id)
        try:
            process = popen(docker_argv(spec, session_id, tuple(command)), env)
        except OSError as error:
            raise SessionUnavailableError(f"the docker CLI did not start: {error}") from error
        stdin, stdout = process.stdin, process.stdout
        assert stdin is not None
        assert stdout is not None
        stderr: list[bytes] = []
        threading.Thread(target=_drain, args=(process.stderr, stderr), daemon=True).start()

        def write(data: bytes) -> None:
            stdin.write(data)
            stdin.flush()

        def close() -> None:
            with contextlib.suppress(OSError, ValueError):
                stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            # The CLI's exit does not always remove the container: remove it by name.
            sandbox.runner(
                ("docker", "rm", "--force", name), stdin=b"", timeout_s=ENGINE_TIMEOUT_S, env=env
            )

        link = FrameLink(lambda size: os.read(stdout.fileno(), size), write, close)
        try:
            link.send({"op": "open", "plugins": list(plugins)})
            opened = link.receive(open_s)
        except LinkClosedError:
            opened = None
        if opened != {"opened": True}:
            link.close()
            tail = b"".join(stderr)[-500:].decode("utf-8", errors="replace").strip()
            raise SessionUnavailableError(f"the session's container did not open it: {tail}")
        return link

    return SessionRegistry(opener=opener, wall_s=WALL_S)
