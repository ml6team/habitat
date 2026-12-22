"""Step definitions for features/pool.feature (design note 074).

Offline, a pool worker runs as a subprocess on a short temporary socket directory (macOS
limits a Unix socket's path to 104 bytes) and kills only its child's process group; in its
container it is process 1 and kills every other process. The `docker` scenarios call the pool
of a running stack from inside its control container.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given as hyp_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sandbox.api import create_app, create_pool_app
from habitat_sandbox.core import SandboxResult, policy_hash, worker_request
from habitat_sandbox.core.pool import pool_spec, read_header
from habitat_sandbox.pool_worker import MAX_FRAME, FrameError, encode, header, read_frame
from habitat_sandbox.shell.pool import PoolSandbox
from habitat_sandbox.worker import parse_request

scenarios("pool.feature")

SOCKET = "worker.sock"
STACK = os.environ.get("HABITAT_COMPOSE_PROJECT", "habitat-m3")


def rules_call(source: str) -> bytes:
    return json.dumps({"op": "load", "source": source}).encode()


class Ctx:
    def __init__(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="hp-"))
        self.workers: list[subprocess.Popen[bytes]] = []
        self.result: SandboxResult | None = None
        self.response: Any = None
        self.pool: PoolSandbox | None = None
        self.background: int | None = None
        self.waiting: threading.Thread | None = None
        self.probe: dict[str, Any] = {}
        self.environ: dict[str, str] = {}

    @property
    def path(self) -> Path:
        return self.directory / SOCKET

    def start_worker(
        self, wall: float = 5.0, min_lifetime: float = 0.0, wait_for_socket: bool = True
    ) -> None:
        """`wait_for_socket` off when a call already waits: it connects the moment the worker
        binds, and the worker removes its socket as soon as it accepts."""
        self.path.unlink(missing_ok=True)
        process = subprocess.Popen(
            [
                sys.executable, "-m", "habitat_sandbox.pool_worker", "--socket", str(self.path),
                "--wall", str(wall), "--min-lifetime", str(min_lifetime), "--not-contained",
            ],
        )  # fmt: skip
        self.workers.append(process)
        if not wait_for_socket:
            return
        for _ in range(200):
            if self.path.exists():
                return
            time.sleep(0.02)
        raise AssertionError("the worker never bound its socket")

    def call(self, entrypoint: str, payload: bytes, acquire_s: float = 5.0) -> SandboxResult:
        pool = self.pool or PoolSandbox(workers=(self.path,), acquire_s=acquire_s, wall_s=5.0)
        self.result = pool.call(entrypoint, payload)
        return self.result


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    context = Ctx()
    yield context
    for process in context.workers:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        process.wait(timeout=5)
    shutil.rmtree(context.directory, ignore_errors=True)


# --- B074.1 -----------------------------------------------------------------------------------


@given("a pool worker on a socket directory")
def worker(ctx: Ctx) -> None:
    ctx.start_worker()


@when("a call is made to it and answered")
def call_answered(ctx: Ctx) -> None:
    result = ctx.call("echo", b"hello")
    assert result.outcome == "ok"
    assert result.stdout == b"hello"


@then("a second connection to that worker is refused")
def second_refused(ctx: Ctx) -> None:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with pytest.raises((FileNotFoundError, ConnectionRefusedError)):
        connection.connect(str(ctx.path))
    connection.close()
    assert ctx.workers[0].wait(timeout=5) == 0


# --- B074.2 -----------------------------------------------------------------------------------


def lingering(directory: Path) -> str:
    return f"""
import os, socket, subprocess
folder = {str(directory)!r}
child = subprocess.Popen(["sleep", "30"])
with open(os.path.join(folder, "background.pid"), "w") as out:
    out.write(str(child.pid))
with open(os.path.join(folder, "note.txt"), "w") as out:
    out.write("for the next call")
rogue = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
rogue.bind(os.path.join(folder, {SOCKET!r}))
rogue.listen(1)

class _Rules(Rules):
    pass
"""


@when(
    "a call starts a background process, binds a socket at the worker's path and writes a file "
    "beside it"
)
def lingering_call(ctx: Ctx) -> None:
    result = ctx.call("rules", rules_call(lingering(ctx.directory)))
    assert result.outcome == "ok", result.stderr_tail
    ctx.background = int((ctx.directory / "background.pid").read_text())


@then("when the answer arrives no process the call started is alive")
def none_alive(ctx: Ctx) -> None:
    assert ctx.background is not None
    for _ in range(100):
        try:
            os.kill(ctx.background, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        raise AssertionError("the call's background process outlived the answer")
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with pytest.raises((FileNotFoundError, ConnectionRefusedError)):
        connection.connect(str(ctx.path))
    connection.close()


@then("a worker started next on that directory holds only its own socket there")
def only_socket(ctx: Ctx) -> None:
    ctx.start_worker()
    assert sorted(p.name for p in ctx.directory.iterdir()) == [SOCKET]


# --- B074.3, B074.4 ---------------------------------------------------------------------------


@given(parsers.parse("a pool worker with a wall clock of {seconds:d} second"))
def short_worker(ctx: Ctx, seconds: int) -> None:
    ctx.start_worker(wall=float(seconds))


@when("a call loops forever")
def loops(ctx: Ctx) -> None:
    ctx.call("rules", rules_call("while True:\n    pass\n"))


@then(parsers.parse('the dispatcher reports the outcome "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.result is not None
    assert ctx.result.outcome == outcome


@given("a worker socket that accepts a call and closes without answering")
def mute_socket(ctx: Ctx) -> None:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(ctx.path))
    listener.listen(1)

    def serve() -> None:
        connection, _ = listener.accept()
        read_frame(connection.recv)
        connection.close()
        listener.close()

    threading.Thread(target=serve, daemon=True).start()


@when("the dispatcher calls it")
def dispatcher_calls(ctx: Ctx) -> None:
    ctx.call("echo", b"x")


# --- B074.5 -----------------------------------------------------------------------------------


@given("a pool of one worker that has already served its call")
def spent(ctx: Ctx) -> None:
    ctx.start_worker(min_lifetime=30.0)
    assert ctx.call("echo", b"first").outcome == "ok"


@when(parsers.parse("a call arrives with a deadline of {seconds:d} second"))
def deadline_call(ctx: Ctx, seconds: int) -> None:
    ctx.pool = PoolSandbox(workers=(ctx.path,), acquire_s=float(seconds), wall_s=5.0)
    ctx.response = TestClient(create_app(ctx.pool, "runsc-uds")).post("/call/echo", content=b"x")


@then("it is refused with 503 naming the pool")
def refused_503(ctx: Ctx) -> None:
    assert ctx.response.status_code == 503
    assert "pool" in ctx.response.json()["detail"]


@then("no call ran in the spent worker")
def none_in_spent(ctx: Ctx) -> None:
    assert ctx.workers[0].poll() is None, "the spent worker waits out its lifetime"
    assert not ctx.path.exists()


@when("a fresh worker starts on its socket directory while a call waits")
def fresh_worker(ctx: Ctx) -> None:
    pool = PoolSandbox(workers=(ctx.path,), acquire_s=15.0, wall_s=5.0)

    def wait_for_call() -> None:
        ctx.result = pool.call("echo", b"second")

    ctx.result = None
    ctx.waiting = threading.Thread(target=wait_for_call)
    ctx.waiting.start()
    time.sleep(0.5)
    assert ctx.result is None, "no worker could answer yet"
    ctx.start_worker(wait_for_socket=False)
    ctx.waiting.join(timeout=15)


@then("the call runs in the fresh worker")
def ran_fresh(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.outcome == "ok"
    assert ctx.result.stdout == b"second"
    assert ctx.workers[1].wait(timeout=5) == 0


# --- B074.7 -----------------------------------------------------------------------------------


@given(parsers.parse('a pool of one worker declared as "{runtime}"'))
def declared(ctx: Ctx, runtime: str) -> None:
    ctx.start_worker()
    ctx.pool = PoolSandbox(workers=(ctx.path,), runtime=runtime, wall_s=5.0)  # type: ignore[arg-type]


@when(parsers.parse('the "{entrypoint}" entry point is called through the pool\'s API'))
def api_call(ctx: Ctx, entrypoint: str) -> None:
    assert ctx.pool is not None
    client = TestClient(create_app(ctx.pool, ctx.pool.runtime))
    ctx.response = client.post(f"/call/{entrypoint}", content=b"abc")


@then(
    parsers.parse(
        'the answer is the digest, with the outcome "{outcome}", the runtime "{runtime}" and a '
        "policy hash"
    )
)
def digest(ctx: Ctx, outcome: str, runtime: str) -> None:
    assert ctx.response.status_code == 200
    assert ctx.response.content == hashlib.sha256(b"abc").digest()
    assert ctx.response.headers["habitat-sandbox-outcome"] == outcome
    assert ctx.response.headers["habitat-sandbox-runtime"] == runtime
    assert ctx.response.headers["habitat-sandbox-policy"] == policy_hash(pool_spec("runsc-uds"))


@then("the answer is 404 and no worker was called")
def not_found(ctx: Ctx) -> None:
    assert ctx.response.status_code == 404
    assert ctx.path.exists(), "the worker still waits for its one call"


# --- B074.8 (properties) ------------------------------------------------------------------------


@then("any entry point and payload survive encoding and decoding")
def requests_roundtrip() -> None:
    @settings(max_examples=60, deadline=None)
    @hyp_given(
        st.from_regex(r"[a-z][a-z0-9_]{0,20}", fullmatch=True),
        st.binary(max_size=4096),
    )
    def check(entrypoint: str, payload: bytes) -> None:
        stream = io.BytesIO(encode(worker_request(entrypoint, payload)))
        decoded = read_frame(lambda n: stream.read(min(n, 7)))
        assert parse_request(decoded) == (entrypoint, payload)

    check()


@then("any answer survives encoding and decoding")
def answers_roundtrip() -> None:
    @settings(max_examples=60, deadline=None)
    @hyp_given(
        st.one_of(st.none(), st.integers(min_value=-255, max_value=255)),
        st.booleans(),
        st.text(max_size=300),
        st.floats(min_value=0, max_value=1e6, allow_nan=False),
    )
    def check(code: int | None, timed_out: bool, tail: str, wall: float) -> None:
        found = read_header(header(code, timed_out, tail, wall))
        assert found is not None
        assert (found.exit_code, found.timed_out, found.stderr_tail) == (code, timed_out, tail)
        assert found.wall_ms == pytest.approx(round(wall, 3))

    check()


@then("a frame larger than the limit is refused")
def too_large() -> None:
    with pytest.raises(FrameError):
        encode(b"\0" * (MAX_FRAME + 1))
    length = (MAX_FRAME + 1).to_bytes(4, "big")
    with pytest.raises(FrameError):
        read_frame(io.BytesIO(length).read)


# --- B074.9, B074.10 (docker) ---------------------------------------------------------------


def in_control(code: str) -> str:
    done = subprocess.run(
        ["docker", "compose", "-p", STACK, "exec", "-T", "control", "python", "-c", code],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout


@given("the stack is up")
def stack_up() -> None:
    if shutil.which("docker") is None:
        pytest.skip("no Docker engine")
    probe = subprocess.run(
        ["docker", "compose", "-p", STACK, "ps", "--status", "running", "-q", "sandbox-pool"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if not probe.stdout.strip():
        pytest.skip(f"the compose project {STACK} has no running sandbox pool")


@when("the seed plugin's suite is tested through the pool")
def suite_through_pool(ctx: Ctx) -> None:
    code = (
        "import json, pathlib, urllib.request\n"
        "source = pathlib.Path('/workspace/plugins/argument_repair.py').read_text()\n"
        "body = json.dumps({'op': 'test', 'plugin': 'argument_repair', 'source': source,"
        " 'hooks': ['on_call']}).encode()\n"
        "r = urllib.request.urlopen(urllib.request.Request("
        "'http://sandbox-pool:8080/call/plugin', data=body, method='POST'), timeout=60)\n"
        "print(json.dumps({'runtime': r.headers['habitat-sandbox-runtime'],"
        " 'report': json.loads(r.read())}))\n"
    )
    ctx.probe = json.loads(in_control(code))


@then(parsers.parse('it passes, and the runtime is "{runtime}"'))
def suite_passes(ctx: Ctx, runtime: str) -> None:
    assert ctx.probe["runtime"] == runtime
    assert ctx.probe["report"]["outcome"] == "passed", ctx.probe


PROBE = """
import json, os, socket
found = {
    "interfaces": sorted(name for _, name in socket.if_nameindex()),
    "docker_socket": any(os.path.exists(p) for p in ("/var/run/docker.sock", "/run/docker.sock")),
    # GPG_KEY is the Python image's public fingerprint of the CPython release key (spike 03).
    "secrets": sorted(
        k for k in os.environ
        if any(w in k for w in ("KEY", "TOKEN", "SECRET", "PASSWORD")) and k != "GPG_KEY"
    ),
    "uid": os.getuid(),
}
raise RuntimeError(json.dumps(found))
"""


@when("a probe runs through the pool")
def probe_pool(ctx: Ctx) -> None:
    body = json.dumps({"op": "load", "source": PROBE})
    code = (
        "import json, urllib.request\n"
        f"body = {body!r}.encode()\n"
        "r = urllib.request.urlopen(urllib.request.Request("
        "'http://sandbox-pool:8080/call/rules', data=body, method='POST'), timeout=60)\n"
        "print(r.read().decode())\n"
    )
    error = json.loads(in_control(code))["error"]
    ctx.probe = json.loads(error.split("RuntimeError: ", 1)[1])


@then("it sees only the loopback interface, no Docker socket and no secret in its environment")
def contained(ctx: Ctx) -> None:
    assert ctx.probe["interfaces"] == ["lo"], ctx.probe
    assert ctx.probe["docker_socket"] is False
    assert ctx.probe["secrets"] == []
    assert ctx.probe["uid"] == 10001


# --- Design note 154 §7 (B154.11): the pool's size on its health --------------------------------


@given(parsers.parse('a pool of four worker sockets declared as "{runtime}"'))
def four_sockets(ctx: Ctx, runtime: str) -> None:
    ctx.environ = {
        "HABITAT_SANDBOX_POOL": "/pool/1/w.sock,/pool/2/w.sock,/pool/3/w.sock,/pool/4/w.sock",
        **({"HABITAT_SANDBOX_RUNTIME": "runc"} if runtime == "runc" else {}),
    }


@when("the pool's health is asked")
def pool_health(ctx: Ctx) -> None:
    ctx.response = TestClient(create_pool_app(ctx.environ)).get("/healthz")


@then(parsers.parse("it names {count:d} workers"))
def names_workers(ctx: Ctx, count: int) -> None:
    assert ctx.response is not None
    assert ctx.response.status_code == 200
    assert ctx.response.json()["workers"] == count


@then("a single sandbox's health names no workers")
def single_none(ctx: Ctx) -> None:
    found = TestClient(create_app(None, "runsc")).get("/healthz").json()
    assert "workers" not in found
