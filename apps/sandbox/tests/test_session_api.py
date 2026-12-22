"""Sessions over the runner's API (design note 108 §5, §6): deny cases first. An unknown or lost
session is 410, a busy pool 503, a request out of turn 409; a hook that raises, loops or is
refused by the rules is the plugin's error and the session goes on. The docker backend's
session is checked offline with the container swapped for a local process, and its command
line is the hardened one."""

import json
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from habitat_sandbox import session
from habitat_sandbox.api import SIBLINGS, create_app, worker_mounts
from habitat_sandbox.core import SandboxSpec
from habitat_sandbox.shell.docker import Completed, DockerSandbox, docker_sessions
from habitat_sandbox.shell.pool import PoolSandbox

from .strategies import TEST_IMAGE, assert_hardened, docker_options
from .v2_support import PoolWorker, session_plugin, v2_plugin, workspace_plugin

GUARD = """
def on_call(event, state):
    if event["call"]["name"] == "boom":
        return event["missing"]
    if event["call"]["name"] == "spin":
        while True:
            pass
    return {"state": {"n": state.get("n", 0) + 1}}
"""
MANIFEST = {"kind": "prerequisite_guard", "state_bytes": 1024}


def call_body(name: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "call": {"name": name, "arguments": {}},
        "tool": {"name": name, "description": "", "parameters": {}, "kind": "read"},
        "history": [],
    }
    return {"plugin": "guard", "hook": "on_call", "event": event, "state": state or {}}


class Pool:
    def __init__(self, workers: int = 1, wall: float = 5.0, lifetime: float = 1800.0) -> None:
        self.workers = [PoolWorker(wall, lifetime) for _ in range(workers)]
        for worker in self.workers:
            worker.start()
        self.sandbox = PoolSandbox(
            workers=tuple(w.path for w in self.workers),
            runtime="runc",
            acquire_s=1.0,
            wall_s=wall,
        )
        self.client = TestClient(create_app(self.sandbox, "runc", sessions=self.sandbox.sessions))

    def open(self, request: dict[str, Any] | None = None) -> str:
        found = request or v2_plugin("guard", GUARD, MANIFEST)
        response = self.client.post("/sessions", json={"plugins": [session_plugin(found)]})
        assert response.status_code == 201, response.text
        return response.json()["session"]

    def stop(self) -> None:
        for worker in self.workers:
            worker.stop()


@pytest.fixture
def pool() -> Iterator[Pool]:
    found = Pool()
    yield found
    found.stop()


def test_unknown_sessions_are_gone(pool: Pool) -> None:
    assert pool.client.post("/sessions/nope/call", json=call_body("x")).status_code == 410
    answer = {"result": {"content": "x", "error": False}}
    assert pool.client.post("/sessions/nope/answer", json=answer).status_code == 410
    assert pool.client.delete("/sessions/nope").status_code == 410


def test_a_runner_without_sessions_refuses_with_503() -> None:
    client = TestClient(create_app(None, None))
    response = client.post("/sessions", json={"plugins": []})
    assert response.status_code == 503


def test_a_busy_pool_refuses_a_session_with_503(pool: Pool) -> None:
    pool.open()
    started = time.monotonic()
    response = pool.client.post(
        "/sessions", json={"plugins": [session_plugin(v2_plugin("guard", GUARD, MANIFEST))]}
    )
    assert response.status_code == 503
    assert "pool" in response.json()["detail"]
    assert time.monotonic() - started >= 1.0


def test_hook_failures_are_the_plugins_and_the_session_goes_on() -> None:
    found = Pool(wall=1.5)
    try:
        opened = found.open()
        url = f"/sessions/{opened}/call"
        raised = found.client.post(url, json=call_body("boom")).json()["done"]
        assert raised["answer"] is None
        assert str(raised["error"]).startswith("raised KeyError")
        spun = found.client.post(url, json=call_body("spin")).json()["done"]
        assert "timed out" in str(spun["error"])
        assert spun["seconds"] >= 1.5
        fine = found.client.post(url, json=call_body("ok", {"n": 4})).json()["done"]
        assert fine == {"answer": {"state": {"n": 5}}, "error": None, "seconds": fine["seconds"]}
    finally:
        found.stop()


def test_source_the_rules_refuse_never_runs(pool: Pool, tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    source = (
        f"import os\nMARK = open({str(marker)!r}, 'w')\n\n"
        "def on_call(event, state):\n    return None\n"
    )
    opened = pool.open(v2_plugin("guard", source, MANIFEST))
    done = pool.client.post(f"/sessions/{opened}/call", json=call_body("x")).json()["done"]
    assert str(done["error"]).startswith("refused:")
    assert "import" in done["error"]
    assert not marker.exists()


def test_a_hook_the_session_was_not_opened_with_is_an_error(pool: Pool) -> None:
    opened = pool.open()
    body = {**call_body("x"), "hook": "on_result"}
    done = pool.client.post(f"/sessions/{opened}/call", json=body).json()["done"]
    assert "on_result" in str(done["error"])
    other = {**call_body("x"), "plugin": "someone_else"}
    done = pool.client.post(f"/sessions/{opened}/call", json=other).json()["done"]
    assert "someone_else" in str(done["error"])


def composite_call() -> dict[str, Any]:
    event = {"tool": "find_order", "history": [],
             "arguments": {"email": "a@example.com", "order_id": "#W1"}}  # fmt: skip
    return {"plugin": "find_order", "hook": "run", "event": event, "state": {}}


def test_requests_out_of_turn_are_409(pool: Pool) -> None:
    opened = pool.open(workspace_plugin("find_order"))
    answer = {"result": {"content": "u1", "error": False}}
    assert pool.client.post(f"/sessions/{opened}/answer", json=answer).status_code == 409
    first = pool.client.post(f"/sessions/{opened}/call", json=composite_call())
    assert "broker" in first.json()
    assert pool.client.post(f"/sessions/{opened}/call", json=composite_call()).status_code == 409
    refused = {"result": {"refused": "not on the allow-list"}}
    done = pool.client.post(f"/sessions/{opened}/answer", json=refused).json()
    assert done["done"]["answer"] == {
        "content": "find_order could not look the customer up: not on the allow-list",
        "error": True,
    }


def test_a_malformed_answer_is_422(pool: Pool) -> None:
    opened = pool.open(workspace_plugin("find_order"))
    pool.client.post(f"/sessions/{opened}/call", json=composite_call())
    bad = {"result": {"content": 3, "error": "no"}}
    assert pool.client.post(f"/sessions/{opened}/answer", json=bad).status_code == 422


def test_a_broker_answer_that_comes_too_late_finds_the_call_timed_out() -> None:
    found = Pool(wall=1.0)
    try:
        opened = found.open(workspace_plugin("find_order"))
        assert "broker" in found.client.post(f"/sessions/{opened}/call",
                                             json=composite_call()).json()  # fmt: skip
        time.sleep(1.5)
        late = {"result": {"content": "u1", "error": False}}
        done = found.client.post(f"/sessions/{opened}/answer", json=late).json()["done"]
        assert "timed out" in str(done["error"])
        tools = {"plugin": "find_order", "hook": "tools", "event": {}, "state": {}}
        listed = found.client.post(f"/sessions/{opened}/call", json=tools).json()["done"]
        assert [t["name"] for t in listed["answer"]] == ["find_order"]
    finally:
        found.stop()


def test_a_lost_worker_is_410_and_its_slot_is_freed(pool: Pool) -> None:
    opened = pool.open()
    worker = pool.workers[0]
    assert worker.process is not None
    worker.process.kill()
    worker.process.wait(timeout=5)
    assert pool.client.post(f"/sessions/{opened}/call", json=call_body("x")).status_code == 410
    assert pool.sandbox.busy == set()


def test_a_session_ends_at_its_wall_clock() -> None:
    found = Pool(lifetime=1.0)
    try:
        opened = found.open()
        time.sleep(1.5)
        response = found.client.post(f"/sessions/{opened}/call", json=call_body("x"))
        assert response.status_code == 410
        assert found.sandbox.busy == set()
    finally:
        found.stop()


def test_the_dispatcher_expires_a_session_past_its_wall_clock(pool: Pool) -> None:
    pool.sandbox.sessions.lifetime_s = 0.5
    opened = pool.open()
    time.sleep(0.8)
    assert pool.client.post(f"/sessions/{opened}/call", json=call_body("x")).status_code == 410
    assert pool.sandbox.busy == set()


def test_one_shot_calls_still_work_beside_sessions(pool: Pool) -> None:
    second = PoolWorker()
    second.start()
    try:
        both = PoolSandbox(workers=(pool.workers[0].path, second.path), runtime="runc",
                           acquire_s=2.0, wall_s=5.0)  # fmt: skip
        client = TestClient(create_app(both, "runc", sessions=both.sessions))
        opened = client.post(
            "/sessions", json={"plugins": [session_plugin(v2_plugin("guard", GUARD, MANIFEST))]}
        )
        assert opened.status_code == 201
        echoed = client.post("/call/echo", content=b"still here")
        assert echoed.status_code == 200
        assert echoed.content == b"still here"
    finally:
        second.stop()


# --- The docker backend's sessions, offline ---------------------------------------------------


class LocalContainer:
    """Stands in for `docker run -i`: records the command line, runs the session server as a
    local process, and records the `docker rm` that closing makes."""

    def __init__(self) -> None:
        self.argvs: list[tuple[str, ...]] = []
        self.removed: list[tuple[str, ...]] = []

    def popen(self, argv: Sequence[str], env: Mapping[str, str]) -> subprocess.Popen[bytes]:
        self.argvs.append(tuple(argv))
        assert set(env) <= {"PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG",
                            "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY"}  # fmt: skip
        return subprocess.Popen(
            [sys.executable, "-I", session.__file__, "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def runner(
        self, argv: Sequence[str], *, stdin: bytes, timeout_s: float | None, env: Mapping[str, str]
    ) -> Completed:
        if tuple(argv[:2]) == ("docker", "info"):
            return Completed(0, json.dumps({"runc": {}, "runsc": {}}).encode(), b"", False)
        self.removed.append(tuple(argv))
        return Completed(0, b"", b"", False)


def test_a_docker_session_runs_in_one_hardened_container_and_is_removed() -> None:
    local = LocalContainer()
    spec = SandboxSpec(image=TEST_IMAGE, runtime="runsc", ro_mounts=worker_mounts(),
                       worker_command=("python", "-I", "/opt/habitat/worker.py"))  # fmt: skip
    sandbox = DockerSandbox(spec=spec, runner=local.runner, environ={"PATH": "/usr/bin"})
    registry = docker_sessions(sandbox, popen=local.popen)
    client = TestClient(create_app(sandbox, "runsc", sessions=registry))
    opened = client.post(
        "/sessions", json={"plugins": [session_plugin(v2_plugin("guard", GUARD, MANIFEST))]}
    )
    assert opened.status_code == 201, opened.text
    name = opened.json()["session"]
    state: dict[str, Any] = {}
    for _ in range(3):
        done = client.post(f"/sessions/{name}/call", json=call_body("x", state)).json()["done"]
        state = done["answer"]["state"]
    assert state == {"n": 3}
    assert client.delete(f"/sessions/{name}").status_code == 204
    (argv,) = local.argvs
    command = ("python", "-I", "/opt/habitat/session.py", "--serve")
    assert argv[-len(command) :] == command
    assert_hardened(docker_options(argv, spec, command))
    assert ("--name", f"habitat-sbx-{name}") in set(pairwise(argv))
    assert local.removed == [("docker", "rm", "--force", f"habitat-sbx-{name}")]


def test_a_docker_session_refuses_without_the_runtime() -> None:
    local = LocalContainer()
    spec = SandboxSpec(image=TEST_IMAGE, runtime="runsc-uds")
    sandbox = DockerSandbox(spec=spec, runner=local.runner)
    client = TestClient(create_app(sandbox, "runsc-uds", sessions=docker_sessions(sandbox)))
    response = client.post("/sessions", json={"plugins": []})
    assert response.status_code == 503
    assert local.argvs == []


def test_the_session_files_are_mounted_beside_the_worker() -> None:
    targets = {mount.target for mount in worker_mounts()}
    for name in ("session", "plugin_suite_v2", "plugin_ladder", "pool_worker"):
        assert f"/opt/habitat/{name}.py" in targets
        assert f"habitat_sandbox.{name}" in SIBLINGS
