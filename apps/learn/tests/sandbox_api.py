"""Stand-ins of the sandbox's interpreter API for the learn service's tests (design note 159).

`ScriptedSandbox` answers each request from a script and records what it was asked.
`ServerSandbox` serves the same routes from the sandbox's own interpreter server
(`apps/sandbox/src/habitat_sandbox/interpreter.py`, standard library only, loaded by path as
the sandbox's containers load it), one server thread and child process per session, over a
socket pair. Both are `httpx` transports: no port is opened.
"""

import importlib.util
import json
import socket
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[3]
SERVER = ROOT / "apps" / "sandbox" / "src" / "habitat_sandbox" / "interpreter.py"
BUSY = "every sandbox pool worker stayed busy or restarting for 10 s"

Frame = dict[str, Any]
Answer = Callable[[httpx.Request], httpx.Response]


def frame(found: Frame) -> httpx.Response:
    return httpx.Response(200, json=found)


def result(output: str) -> Frame:
    return {"done": {"kind": "result", "output": output, "seconds": 0.0}}


def gone(request: httpx.Request) -> httpx.Response:
    return httpx.Response(410, json={"detail": "no session: unknown, closed or lost"})


def unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("the sandbox is not there", request=request)


@dataclass
class ScriptedSandbox:
    """`steps[n]` answers the nth request of a step (a call or an answer); a frame is sent as
    it is, a callable decides. Past the script the session is gone."""

    steps: list[Frame | Answer] = field(default_factory=lambda: list[Frame | Answer]())
    held: bool = False
    requests: list[tuple[str, str, Any]] = field(
        default_factory=lambda: list[tuple[str, str, Any]]()
    )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path == "/interpreters":
            if self.held:
                return httpx.Response(503, json={"detail": BUSY})
            return httpx.Response(201, json={"interpreter": "abc"})
        asked = sum(1 for _, path, _ in self.requests if path.endswith(("/call", "/answer")))
        if asked > len(self.steps):
            return gone(request)
        step = self.steps[asked - 1]
        return step(request) if callable(step) else frame(step)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def posted(self, kind: str) -> list[Any]:
        return [body for _, path, body in self.requests if path.endswith(f"/{kind}")]

    def closed(self) -> bool:
        return ("DELETE", "/interpreters/abc", None) in self.requests


def load_server() -> Any:
    """The sandbox's interpreter module from its file, or None where the sandbox's source is
    not beside this project (the learn image's test stage)."""
    if not SERVER.is_file():
        return None
    name = "habitat_sandbox_interpreter_for_learn_tests"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SERVER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@dataclass
class _Session:
    link: Any
    ends: tuple[socket.socket, socket.socket]
    thread: threading.Thread


@dataclass
class ServerSandbox:
    """The interpreter routes over the sandbox's own server: `workers` sessions at once, each
    with its own child process, as the dispatcher serves them from its interpreter workers."""

    module: Any
    workers: int = 2
    step_s: float = 20.0
    sessions: dict[str, _Session] = field(default_factory=lambda: dict[str, _Session]())
    opened: int = 0
    log: list[tuple[str, str]] = field(default_factory=lambda: list[tuple[str, str]]())

    def _open(self) -> httpx.Response:
        if len(self.sessions) >= self.workers:
            return httpx.Response(503, json={"detail": BUSY})
        frames = self.module._session()  # the framing the sandbox's files share
        ours, theirs = socket.socketpair()
        server = frames.FrameLink(theirs.recv, theirs.sendall)
        thread = threading.Thread(
            target=self.module.run_interpreter,
            args=(server, {}),
            kwargs={"step_s": self.step_s, "contained": False},
            daemon=True,
        )
        thread.start()
        link = frames.FrameLink(ours.recv, ours.sendall)
        assert link.receive(10) == {"opened": True}
        self.opened += 1
        name = f"s{self.opened}"
        self.sessions[name] = _Session(link, (ours, theirs), thread)
        return httpx.Response(201, json={"interpreter": name})

    def _close(self, name: str) -> None:
        session = self.sessions.pop(name)
        session.link.send({"op": "close"})
        session.link.receive(10)
        session.thread.join(timeout=10)
        for end in session.ends:
            end.close()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        self.log.append((request.method, request.url.path))
        if parts == ["interpreters"]:
            return self._open()
        name = parts[1]
        if name not in self.sessions:
            return gone(request)
        if request.method == "DELETE":
            self._close(name)
            return httpx.Response(204)
        body = json.loads(request.content)
        op = {"call": {"op": "call", **body}, "answer": {"op": "answer", **body}}[parts[2]]
        link = self.sessions[name].link
        link.send(op)
        found = link.receive(self.step_s + 15)
        if found is None:
            self._close(name)
            return gone(request)
        return frame(found)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def stop(self) -> None:
        for name in list(self.sessions):
            self._close(name)
