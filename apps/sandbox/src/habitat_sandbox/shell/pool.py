"""The `pool` backend (design note 074): pre-declared workers in compose, one call each.

Each worker serves one call on a Unix socket on its own volume, then exits, and Docker
restarts it. A call takes a worker no call holds and connects to it; a socket that refuses or
is missing belongs to a worker that is still restarting, so the next one is tried. The clock,
the sleep and the socket factory are parameters.

A session (design note 108 §5) binds one worker for a whole episode: `sessions` opens it with
the one-shot request `session`, then the worker serves the session's frames over that one
connection until it closes, and exits. A worker held by a session is busy for one-shot calls.

An agent's interpreter (design note 159, B159.44) is one more kind of session, served from a
second pool of workers reserved for it: `interpreter_sessions` is the registry over that pool.
"""

import contextlib
import json
import socket
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from habitat_core.problems import Problems

from habitat_sandbox.core import (
    Outcome,
    Runtime,
    SandboxResult,
    SessionUnavailableError,
    policy_hash,
    worker_request,
)
from habitat_sandbox.core.pool import busy_problem, outcome_of, pool_spec, read_header
from habitat_sandbox.interpreter import ENTRY as INTERPRETER_ENTRY
from habitat_sandbox.interpreter import LIFETIME_S as INTERPRETER_LIFETIME_S
from habitat_sandbox.interpreter import STEP_S as INTERPRETER_STEP_S
from habitat_sandbox.pool_worker import FrameError, encode, read_frame
from habitat_sandbox.session import ENTRY, FrameLink, LinkClosedError
from habitat_sandbox.shell.sessions import SessionRegistry

ACQUIRE_S = 30.0
MARGIN_S = 5.0
RETRY_S = 0.05
OPEN_S = 10.0
# An agent's run fails closed when neither interpreter worker is free this soon (B159.39).
INTERPRETER_ACQUIRE_S = 10.0
# Beside the step clock: a step past it is answered after its process is killed and replaced.
INTERPRETER_MARGIN_S = 15.0


def _connect(path: Path) -> socket.socket | None:
    """A connection to a fresh worker, or None while it is restarting."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(str(path))
    except OSError:
        connection.close()
        return None
    return connection


def _call_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class PoolSandbox:
    """The `Sandbox` port over the compose workers' sockets."""

    workers: Sequence[Path]
    runtime: Runtime = "runsc-uds"
    acquire_s: float = ACQUIRE_S
    wall_s: float = 20.0
    connect: Callable[[Path], socket.socket | None] = _connect
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    new_call_id: Callable[[], str] = _call_id
    busy: set[int] = field(default_factory=lambda: set[int]())
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_index: int = 0
    sessions: SessionRegistry = field(init=False)

    def __post_init__(self) -> None:
        self.sessions = SessionRegistry(opener=self.open_link, wall_s=self.wall_s)

    @property
    def policy(self) -> str:
        return policy_hash(pool_spec(self.runtime))

    def call(self, entrypoint: str, payload: bytes) -> SandboxResult:
        call_id = self.new_call_id()
        self.sessions.expire()
        began = self.clock()
        taken = self._acquire(began)
        if taken is None:
            return self._result(call_id, "refused", problems=(busy_problem(self.acquire_s),))
        index, connection = taken
        try:
            return self._exchange(call_id, connection, worker_request(entrypoint, payload))
        finally:
            connection.close()
            with self.lock:
                self.busy.discard(index)

    def open_link(self, session_id: str, plugins: Sequence[Mapping[str, Any]]) -> FrameLink:
        """A fresh worker bound to one session (B108.6: none free within `acquire_s` is
        `SessionUnavailableError`). Closing the link releases the worker, which then exits."""
        del session_id  # the worker needs no name: it serves this connection only
        return self.open_entry(ENTRY, {"plugins": list(plugins)})

    def open_entry(self, entry: str, first: Mapping[str, Any]) -> FrameLink:
        """A fresh worker bound to one session of the kind `entry` names, opened with `first`."""
        taken = self._acquire(self.clock())
        if taken is None:
            raise SessionUnavailableError(busy_problem(self.acquire_s).message)
        index, connection = taken

        def release() -> None:
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            connection.close()
            with self.lock:
                self.busy.discard(index)

        opened: dict[str, Any] | None = None
        link = FrameLink(connection.recv, connection.sendall, release)
        try:
            connection.settimeout(None)
            request = worker_request(entry, json.dumps(dict(first)).encode())
            connection.sendall(encode(request))
            opened = link.receive(OPEN_S)
        except (OSError, LinkClosedError):
            opened = None
        if opened != {"opened": True}:
            link.close()
            raise SessionUnavailableError("a sandbox pool worker did not open the session")
        return link

    def exec(self, argv: Sequence[str]) -> SandboxResult:  # noqa: ARG002 (the port's shape)
        """The pool serves entry points only; test runs use the `plugin` entry point."""
        return self._result(self.new_call_id(), "refused")

    def _acquire(self, began: float) -> tuple[int, socket.socket] | None:
        """A fresh worker no call holds, waiting for one up to `acquire_s` (B074.5)."""
        while self.clock() - began < self.acquire_s:
            for _ in range(len(self.workers)):
                with self.lock:
                    index = self.next_index % len(self.workers)
                    self.next_index += 1
                    if index in self.busy:
                        continue
                    self.busy.add(index)
                connection = self.connect(self.workers[index])
                if connection is not None:
                    return index, connection
                with self.lock:
                    self.busy.discard(index)
            self.sleep(RETRY_S)
        return None

    def _exchange(self, call_id: str, connection: socket.socket, request: bytes) -> SandboxResult:
        connection.settimeout(self.wall_s + MARGIN_S)
        try:
            connection.sendall(encode(request))
            answer = read_header(read_frame(connection.recv))
            stdout = read_frame(connection.recv) if answer is not None else b""
        except TimeoutError:
            return self._result(call_id, "timeout")
        except (FrameError, OSError):
            answer, stdout = None, b""
        outcome = outcome_of(answer)
        return SandboxResult(
            call_id=call_id,
            runtime=self.runtime,
            policy_hash=self.policy,
            outcome=outcome,
            exit_code=answer.exit_code if answer else None,
            stdout=stdout,
            stderr_tail=answer.stderr_tail if answer else "the worker closed without answering",
            problems=(),
            wall_ms=answer.wall_ms if answer else 0.0,
        )

    def _result(self, call_id: str, outcome: Outcome, problems: Problems = ()) -> SandboxResult:
        return SandboxResult(
            call_id=call_id,
            runtime=self.runtime,
            policy_hash=self.policy,
            outcome=outcome,
            exit_code=None,
            stdout=b"",
            stderr_tail="",
            problems=problems,
            wall_ms=0.0,
        )


def interpreter_sessions(
    pool: PoolSandbox,
    *,
    step_s: float = INTERPRETER_STEP_S,
    lifetime_s: float = INTERPRETER_LIFETIME_S,
) -> SessionRegistry:
    """The registry of agents' interpreter sessions over a pool reserved for them (B159.44):
    each session holds one of `pool`'s workers until it closes or its lifetime runs out."""

    def opener(session_id: str, plugins: Sequence[Mapping[str, Any]]) -> FrameLink:
        del session_id, plugins  # an interpreter opens with nothing
        return pool.open_entry(INTERPRETER_ENTRY, {})

    return SessionRegistry(
        opener=opener,
        wall_s=step_s,
        margin_s=INTERPRETER_MARGIN_S,
        lifetime_s=lifetime_s,
        clock=pool.clock,
    )
