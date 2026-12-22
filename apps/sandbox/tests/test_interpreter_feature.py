"""Step definitions for features/interpreter.feature (design note 159, B159.38 to B159.44).

Offline, two ways: the interpreter server runs in a thread on a socket pair and the test is the
dispatcher's side of the link; or a pool worker runs as a subprocess on a short socket directory
and the dispatcher's HTTP API drives it. B159.38 under the `docker` marker: the server as
process 1 of a hardened one-off container (`interpreter.py --serve`), under the runtime
`HABITAT_SANDBOX_RUNTIME` names (gVisor unless `runc` is configured).
"""

import json
import os
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sandbox.api import (
    INTERPRETERS_ENV,
    POOL_ENV,
    create_app,
    interpreters_from_environ,
    spec_from_environ,
)
from habitat_sandbox.interpreter import ANSWER_LIMIT, run_interpreter
from habitat_sandbox.session import FrameLink
from habitat_sandbox.shell.docker import DockerSandbox, docker_sessions
from habitat_sandbox.shell.pool import PoolSandbox, interpreter_sessions
from habitat_sandbox.shell.sessions import SessionRegistry

from .v2_support import PoolWorker, session_plugin, v2_plugin

scenarios("interpreter.feature")

Frame = dict[str, Any]
CATCH = """
try:
    found = search(text="refund")
except Exception as error:
    found = "caught " + type(error).__name__ + ": " + str(error)
print(found)
"""
THREADS = """
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(4) as pool:
    got = list(pool.map(lambda n: search(n=n), range(4)))
print(sorted(got))
"""
COUNTER = """
def on_call(event, state):
    return {"state": {"seen": state.get("seen", 0) + 1}}
"""


class Direct:
    """The interpreter server on one end of a socket pair, the test on the other."""

    def __init__(self, step_s: float = 10.0, lifetime_s: float = 120.0) -> None:
        self.ends = socket.socketpair()
        ours, theirs = self.ends
        self.link = FrameLink(ours.recv, ours.sendall)
        server = FrameLink(theirs.recv, theirs.sendall)
        self.thread = threading.Thread(
            target=run_interpreter,
            args=(server, {}),
            kwargs={"step_s": step_s, "lifetime_s": lifetime_s, "contained": False},
            daemon=True,
        )
        self.thread.start()
        assert self.link.receive(10) == {"opened": True}

    def call(self, code: str, tools: tuple[str, ...] = (), fields: tuple[str, ...] = ()) -> Frame:
        request = {"code": code, "variables": {}, "tools": list(tools), "fields": list(fields)}
        self.link.send({"op": "call", **request})
        return self.next()

    def answer(self, result: Any) -> Frame:
        self.link.send({"op": "answer", "result": result})
        return self.next()

    def next(self, timeout: float = 20.0) -> Frame:
        found = self.link.receive(timeout)
        assert found is not None, "the interpreter answered nothing"
        return found

    def close(self) -> None:
        self.link.send({"op": "close"})
        assert self.link.receive(10) == {"closed": True}
        self.thread.join(timeout=10)
        for end in self.ends:
            end.close()


@dataclass
class Ctx:
    direct: Direct | None = None
    frames: list[Frame] = field(default_factory=lambda: list[Frame]())
    workers: list[PoolWorker] = field(default_factory=lambda: list[PoolWorker]())
    agents: list[PoolWorker] = field(default_factory=lambda: list[PoolWorker]())
    client: TestClient | None = None
    sessions: list[str] = field(default_factory=lambda: list[str]())
    registry: SessionRegistry | None = None
    secret: str = ""
    planted: Path | None = None
    waited: float = 0.0


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    context = Ctx()
    yield context
    if context.direct is not None:
        context.direct.close()
    if context.client is not None:
        for session in context.sessions:
            context.client.delete(f"/interpreters/{session}")
    if context.registry is not None:
        for session in list(context.registry.sessions):
            context.registry.close(session)
    for worker in (*context.workers, *context.agents):
        worker.stop()
    if context.planted is not None:
        context.planted.unlink(missing_ok=True)


def session(ctx: Ctx) -> Direct:
    assert ctx.direct is not None
    return ctx.direct


def done(frame: Frame) -> Frame:
    assert set(frame) == {"done"}, frame
    return frame["done"]


# --- On a socket pair ------------------------------------------------------------------------


@given("an interpreter session")
def direct_session(ctx: Ctx) -> None:
    ctx.direct = Direct()


@given(parsers.parse("an interpreter session with a step clock of {seconds:d} second"))
def clocked_session(ctx: Ctx, seconds: int) -> None:
    ctx.direct = Direct(step_s=float(seconds))


@when(parsers.parse('a step calls "{called}" and was given only "{given_tool}"'))
def calls_ungiven(ctx: Ctx, called: str, given_tool: str) -> None:
    ctx.frames.append(session(ctx).call(f'{called}(text="refund")', tools=(given_tool,)))


@then(parsers.parse('the step answers an error naming "{name}"'))
def error_names(ctx: Ctx, name: str) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "error", answer
    assert f"NameError: name '{name}' is not defined" in answer["error"]


@then("no request left the sandbox")
def no_request(ctx: Ctx) -> None:
    # The step's first and only frame was its end: no broker frame was sent before it, and
    # none comes after.
    assert [set(frame) for frame in ctx.frames] == [{"done"}]
    assert session(ctx).link.receive(0.3) is None


@when(parsers.parse('a step calls "{tool}" and catches what it gets'))
def calls_and_catches(ctx: Ctx, tool: str) -> None:
    frame = session(ctx).call(CATCH, tools=(tool,))
    assert frame == {"broker": {"tool": tool, "arguments": {"text": "refund"}, "positional": []}}


@when("the tool's answer is larger than 1 MiB")
def answer_too_large(ctx: Ctx) -> None:
    ctx.frames.append(session(ctx).answer({"value": "x" * (ANSWER_LIMIT + 1)}))


@when("the tool's answer is malformed")
def answer_malformed(ctx: Ctx) -> None:
    ctx.frames.append(session(ctx).answer({"content": "neither a value nor an error"}))


@then(parsers.parse('the code caught an error saying "{text}"'))
def code_caught(ctx: Ctx, text: str) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "result", answer
    assert answer["output"].startswith("caught RuntimeError: ")
    assert text in answer["output"]


@given(parsers.parse('a step that set the variable "{name}"'))
def set_variable(ctx: Ctx, name: str) -> None:
    assert done(session(ctx).call(f"{name} = 7\nprint({name})"))["output"] == "7\n"


@when("a step loops forever")
def loops_forever(ctx: Ctx) -> None:
    began = time.monotonic()
    ctx.frames.append(session(ctx).call("while True:\n    pass"))
    ctx.waited = time.monotonic() - began


@then(parsers.parse('the step answers "restarted" and says the variables are gone'))
def restarted(ctx: Ctx) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "restarted", answer
    assert "computed for more than 1 s" in answer["error"]
    assert "Every variable, import and function of the earlier steps is gone" in answer["error"]
    assert 1.0 <= ctx.waited < 8.0


@then(parsers.parse('in the next step "{name}" is not defined'))
def goes_on(ctx: Ctx, name: str) -> None:
    answer = done(session(ctx).call(f"print(1 + 1)\n{name}"))
    assert answer["kind"] == "error", answer
    assert answer["output"] == "2\n"
    assert f"NameError: name '{name}' is not defined" in answer["error"]


@when("a step sets a variable, imports a module and defines a function")
def defines(ctx: Ctx) -> None:
    code = "import math\nbase = 4\ndef root(n):\n    return math.sqrt(n) + base"
    first = done(session(ctx).call(code))
    assert (first["kind"], first["output"]) == ("result", "")
    ctx.frames.append(session(ctx).call("total = root(9)"))


@then("a later step uses all three and prints the result")
def uses_all(ctx: Ctx) -> None:
    assert done(ctx.frames[-1])["kind"] == "result"
    answer = done(session(ctx).call("print(total, math.floor(root(16)), base)"))
    assert answer["kind"] == "result", answer
    assert answer["output"] == "7.0 8 4\n"


@when(
    parsers.parse(
        'a step calls "{tool}" with a positional and a keyword argument and prints its result'
    )
)
def calls_tool(ctx: Ctx, tool: str) -> None:
    code = f'found = {tool}("refund", limit=2)\nprint(found["rows"][0]["case"])\nfound["count"]'
    ctx.frames.append(session(ctx).call(code, tools=(tool,)))


@then("the request names the tool and both arguments")
def request_shape(ctx: Ctx) -> None:
    request = {"tool": "search", "arguments": {"limit": 2}, "positional": ["refund"]}
    assert ctx.frames[-1] == {"broker": request}


@then("after the answer the step's output is the tool's result")
def result_returns(ctx: Ctx) -> None:
    value = {"rows": [{"case": "case-1"}], "count": 1}
    answer = done(session(ctx).answer({"value": value}))
    assert answer["kind"] == "result", answer
    # What the code printed, then its last expression, as at a prompt.
    assert answer["output"] == "case-1\n1\n"


@when(parsers.parse('a step calls "{tool}" from four threads at once'))
def from_threads(ctx: Ctx, tool: str) -> None:
    ctx.frames.append(session(ctx).call(THREADS, tools=(tool,)))


@then("each request arrives only after the one before it was answered")
def one_at_a_time(ctx: Ctx) -> None:
    seen: list[int] = []
    for _ in range(4):
        frame = ctx.frames[-1]
        assert set(frame) == {"broker"}, frame
        number = frame["broker"]["arguments"]["n"]
        seen.append(number)
        # The other threads have called by now, yet no second request comes unanswered.
        assert session(ctx).link.receive(0.2) is None
        ctx.frames.append(session(ctx).answer({"value": number * 10}))
    assert sorted(seen) == [0, 1, 2, 3]


@then("the step prints the four results")
def four_results(ctx: Ctx) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "result", answer
    assert answer["output"] == "[0, 10, 20, 30]\n"


@when("a step prints, calls SUBMIT with its two fields, and has more code after it")
def submits(ctx: Ctx) -> None:
    code = 'print("before")\nSUBMIT(diagnoses=[{"lever": "context"}], covers=3)\nprint("after")'
    ctx.frames.append(session(ctx).call(code, fields=("diagnoses", "covers")))


@then("the step answers final with the two fields and nothing after SUBMIT ran")
def final(ctx: Ctx) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "final", answer
    assert answer["fields"] == {"diagnoses": [{"lever": "context"}], "covers": 3}
    assert answer["output"] == "before\n"


@then("a SUBMIT without one of the fields is an error in the code")
def submit_wrong(ctx: Ctx) -> None:
    answer = done(session(ctx).call("SUBMIT(covers=3)", fields=("diagnoses", "covers")))
    assert answer["kind"] == "error", answer
    assert "TypeError: SUBMIT takes diagnoses, covers" in answer["error"]
    positional = done(session(ctx).call("SUBMIT([], 3)", fields=("diagnoses", "covers")))
    assert positional["kind"] == "final"
    assert positional["fields"] == {"diagnoses": [], "covers": 3}


# --- Through the dispatcher, on pool workers --------------------------------------------------


def dispatcher(
    ctx: Ctx, plugins: int, agents: int, lifetime_s: float = 120.0, acquire_s: float = 1.0
) -> None:
    extra = ("--interpreter-lifetime", str(lifetime_s))
    ctx.workers = [PoolWorker() for _ in range(plugins)]
    ctx.agents = [PoolWorker(extra=extra) for _ in range(agents)]
    for worker in (*ctx.workers, *ctx.agents):
        worker.start()
    pool = PoolSandbox(workers=tuple(w.path for w in ctx.workers), runtime="runc", acquire_s=1.0)
    reserved = PoolSandbox(
        workers=tuple(w.path for w in ctx.agents), runtime="runc", acquire_s=acquire_s
    )
    ctx.client = TestClient(
        create_app(
            pool,
            "runc",
            sessions=pool.sessions,
            workers=plugins,
            interpreters=interpreter_sessions(reserved, lifetime_s=lifetime_s),
        )
    )


def client(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@given(
    parsers.re(
        r"a dispatcher over (?P<plugins>\d) plugin workers? "
        r"and (?P<agents>\d) interpreter workers?"
    )
)
def a_dispatcher(ctx: Ctx, plugins: str, agents: str) -> None:
    dispatcher(ctx, int(plugins), int(agents))


@given(parsers.parse("a dispatcher whose interpreter sessions live {seconds:d} second"))
def short_lived(ctx: Ctx, seconds: int) -> None:
    dispatcher(ctx, 1, 1, lifetime_s=float(seconds))


@given("an interpreter session opened through it")
def opened_through(ctx: Ctx) -> None:
    response = client(ctx).post("/interpreters")
    assert response.status_code == 201, response.text
    ctx.sessions.append(response.json()["interpreter"])


def step(ctx: Ctx, code: str, tools: tuple[str, ...] = ()) -> Any:
    body = {"code": code, "variables": {}, "tools": list(tools), "fields": []}
    return client(ctx).post(f"/interpreters/{ctx.sessions[0]}/call", json=body)


@when(parsers.parse('a step calls "{tool}" and catches what it gets, through the dispatcher'))
def catches_through(ctx: Ctx, tool: str) -> None:
    response = step(ctx, CATCH, (tool,))
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"broker"}


@when("the tool's answer holds a NaN")
def answer_nan(ctx: Ctx) -> None:
    response = client(ctx).post(
        f"/interpreters/{ctx.sessions[0]}/answer",
        content=b'{"result": {"value": NaN}}',
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    ctx.frames.append(response.json())


@then(parsers.parse('the dispatcher\'s step printed an error saying "{text}"'))
def printed_error(ctx: Ctx, text: str) -> None:
    code_caught(ctx, text)


@when("the lifetime has passed")
def lifetime_passes(ctx: Ctx) -> None:
    time.sleep(1.2)


@then("a step through the dispatcher answers 410")
def answers_gone(ctx: Ctx) -> None:
    assert step(ctx, "print(1)").status_code == 410
    # Its worker ended the session on its own clock too, and exits.
    process = ctx.agents[0].process
    assert process is not None
    assert process.wait(timeout=10) == 0
    ctx.sessions.clear()


@when("two steps run through the dispatcher and the session is closed")
def two_steps(ctx: Ctx) -> None:
    for code in ("kept = 5", "print(kept + 1)"):
        response = step(ctx, code)
        assert response.status_code == 200, response.text
        ctx.frames.append(response.json())
    assert not ctx.agents[0].path.exists(), "the worker closed its listener on its one connection"
    assert client(ctx).delete(f"/interpreters/{ctx.sessions[0]}").status_code == 204


@then("the second step saw the first step's variable")
def saw_variable(ctx: Ctx) -> None:
    answer = done(ctx.frames[-1])
    assert answer["kind"] == "result", answer
    assert answer["output"] == "6\n"


@then("the interpreter worker has exited and the session is gone")
def worker_exited(ctx: Ctx) -> None:
    process = ctx.agents[0].process
    assert process is not None
    assert process.wait(timeout=10) == 0
    assert step(ctx, "print(kept)").status_code == 410
    assert client(ctx).delete(f"/interpreters/{ctx.sessions[0]}").status_code == 410
    ctx.sessions.clear()
    # No worker is left for a second run until the engine has restarted this one.
    assert client(ctx).post("/interpreters").status_code == 503


@when("two interpreter sessions are opened")
def two_sessions(ctx: Ctx) -> None:
    for _ in range(2):
        opened_through(ctx)


@then("each holds an interpreter worker and the plugin worker is untouched")
def holds_own(ctx: Ctx) -> None:
    assert len(set(ctx.sessions)) == 2
    assert all(not worker.path.exists() for worker in ctx.agents), "both were connected to"
    assert all(worker.path.exists() for worker in ctx.workers), "no plugin worker was taken"
    for index, name in enumerate(ctx.sessions):
        body = {"code": f"mine = {index}\nprint(mine)", "variables": {}, "tools": [], "fields": []}
        response = client(ctx).post(f"/interpreters/{name}/call", json=body)
        assert done(response.json())["output"] == f"{index}\n"


@then("a third is refused with 503 within the wait")
def third_refused(ctx: Ctx) -> None:
    began = time.monotonic()
    response = client(ctx).post("/interpreters")
    assert response.status_code == 503, response.text
    assert "busy" in response.json()["detail"]
    assert time.monotonic() - began < 5.0
    assert all(worker.path.exists() for worker in ctx.workers), "nor did the third take one"


@then("a plugin session opens on the plugin worker")
def plugin_session(ctx: Ctx) -> None:
    request = v2_plugin("counter", COUNTER, {"kind": "prerequisite_guard", "state_bytes": 1024})
    response = client(ctx).post("/sessions", json={"plugins": [session_plugin(request)]})
    assert response.status_code == 201, response.text
    assert not ctx.workers[0].path.exists()
    assert client(ctx).delete(f"/sessions/{response.json()['session']}").status_code == 204
    # With the plugin pool's one worker spent, a plugin session takes no interpreter worker:
    # both are held, and a spent one is not the plugin pool's to wait for.
    again = client(ctx).post("/sessions", json={"plugins": [session_plugin(request)]})
    assert again.status_code == 503


@then("an environment naming one socket for both pools is refused")
def shared_socket() -> None:
    environ = {POOL_ENV: "/pool/1/worker.sock", INTERPRETERS_ENV: "/pool/1/worker.sock"}
    with pytest.raises(RuntimeError, match=r"both name /pool/1/worker\.sock"):
        interpreters_from_environ(environ)
    separate = interpreters_from_environ({**environ, INTERPRETERS_ENV: "/agent/1/worker.sock"})
    assert separate is not None
    assert separate.workers == (Path("/agent/1/worker.sock"),)
    assert separate.acquire_s == 10.0
    assert interpreters_from_environ({POOL_ENV: "/pool/1/worker.sock"}) is None


@then("a dispatcher without interpreter workers answers 503 on the interpreter routes")
def no_interpreters() -> None:
    bare = TestClient(create_app())
    body = {"code": "print(1)", "variables": {}, "tools": [], "fields": []}
    assert bare.post("/interpreters").status_code == 503
    assert bare.post("/interpreters/x/call", json=body).status_code == 503
    assert bare.post("/interpreters/x/answer", json={"result": {"value": 1}}).status_code == 503
    assert bare.delete("/interpreters/x").status_code == 503


# --- B159.38 under docker --------------------------------------------------------------------

INTERPRETER_COMMAND = ("python", "-I", "/opt/habitat/interpreter.py", "--serve")
PROBE = r"""
import json, os, socket

def tcp(host, port):
    try:
        socket.create_connection((host, port), timeout=2).close()
        return "connected"
    except Exception as error:
        return "blocked: " + type(error).__name__

def read(path):
    try:
        with open(path, "rb") as file:
            return file.read().decode(errors="replace")
    except OSError as error:
        return "none: " + type(error).__name__

network = {
    "metadata 169.254.169.254:80": tcp("169.254.169.254", 80),
    "host.docker.internal:11434": tcp("host.docker.internal", 11434),
    "docker bridge gateway 172.17.0.1:11434": tcp("172.17.0.1", 11434),
    "public name pypi.org:443": tcp("pypi.org", 443),
}
proc = [read(f"/proc/{pid}/{name}") for pid in os.listdir("/proc") if pid.isdigit()
        for name in ("environ", "cmdline")]
print(json.dumps({
    "network": network,
    "environ": dict(os.environ),
    "proc": proc,
    "file": read(PLANTED),
    "socket": read("/var/run/docker.sock"),
}))
"""


@given(
    "an interpreter session in a hardened container, with a fake key and a file on the "
    "caller's side"
)
def docker_interpreter(
    ctx: Ctx, test_image: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx.secret = "sk-habitatcanary" + secrets.token_hex(12)
    monkeypatch.setenv("HABITAT_CANARY_API_KEY", ctx.secret)
    ctx.planted = tmp_path / "learn-service.env"
    ctx.planted.write_text(f"GATEWAY_KEY={ctx.secret}\n", encoding="utf-8")
    spec = spec_from_environ(os.environ)
    sandbox = DockerSandbox(spec=spec, allow_runc=spec.runtime == "runc")
    ctx.registry = docker_sessions(sandbox, command=INTERPRETER_COMMAND)
    ctx.sessions.append(ctx.registry.open([]))
    ctx.sessions.clear()  # closed through the registry, not the HTTP client


@when("a step opens connections, dumps its environment and /proc, and reads the caller's file")
def probes(ctx: Ctx) -> None:
    assert ctx.registry is not None
    assert ctx.planted is not None
    (name,) = ctx.registry.sessions
    request = {"code": PROBE, "variables": {"PLANTED": str(ctx.planted)}, "tools": [], "fields": []}
    ctx.frames.append(ctx.registry.call(name, request))
    # The namespace is kept in the container too.
    kept = ctx.registry.call(name, {"code": "print(sorted(network)[0])", "tools": [], "fields": []})
    assert done(kept)["output"].startswith("docker bridge gateway")


@then("every connection fails")
def connections_fail(ctx: Ctx) -> None:
    answer = done(ctx.frames[0])
    assert answer["kind"] == "result", answer
    found = json.loads(answer["output"])
    assert len(found["network"]) == 4
    assert all(v.startswith("blocked") for v in found["network"].values()), found["network"]


@then("the fake key and the file's content appear nowhere in what the step returns")
def nothing_of_the_caller(ctx: Ctx) -> None:
    answer = done(ctx.frames[0])
    found = json.loads(answer["output"])
    assert "PATH" in found["environ"], "the dump did read the environment"
    # Nothing of the caller's environment: only the sandbox's allow-list and the image's own.
    assert "HABITAT_CANARY_API_KEY" not in found["environ"]
    assert {n for n in found["environ"] if n.startswith("HABITAT_")} <= {"HABITAT_CALL_ID"}
    assert found["file"].startswith("none: "), found["file"]
    assert found["socket"].startswith("none: "), found["socket"]
    assert ctx.secret not in json.dumps(answer)
