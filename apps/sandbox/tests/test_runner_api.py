"""The runner service (design note 026): built-in entry points only, outcomes as data."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from habitat_sandbox.api import (
    SIBLINGS,
    SUITES_ENV,
    SUITES_TARGET,
    WORKER_TARGET,
    create_app,
    spec_from_environ,
)
from habitat_sandbox.core import SandboxResult, validate


class FakeSandbox:
    def __init__(self, outcome: str = "ok") -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, bytes]] = []

    def call(self, entrypoint: str, payload: bytes) -> SandboxResult:
        self.calls.append((entrypoint, payload))
        return SandboxResult(
            call_id="c1",
            runtime="runsc",
            policy_hash="sha256:p",
            outcome=self.outcome,  # type: ignore[arg-type]
            exit_code=0 if self.outcome == "ok" else 137,
            stdout=b'{"hooks": []}' if self.outcome == "ok" else b"",
            stderr_tail="killed" if self.outcome != "ok" else "",
            problems=(),
            wall_ms=150.0,
        )

    def exec(self, argv: Sequence[str]) -> SandboxResult:
        raise NotImplementedError


def test_a_built_in_entry_point_answers_with_the_workers_bytes() -> None:
    sandbox = FakeSandbox()
    response = TestClient(create_app(sandbox, "runsc")).post("/call/rules", content=b"{}")
    assert response.status_code == 200
    assert response.content == b'{"hooks": []}'
    assert response.headers["habitat-sandbox-runtime"] == "runsc"
    assert sandbox.calls == [("rules", b"{}")]


@pytest.mark.parametrize("name", ["os:system", "subprocess:run", "habitat_sandbox.worker:main"])
def test_no_module_function_is_reachable_over_http(name: str) -> None:
    sandbox = FakeSandbox()
    response = TestClient(create_app(sandbox, "runsc")).post(f"/call/{name}", content=b"ls")
    assert response.status_code == 404
    assert sandbox.calls == []


def test_a_sandbox_failure_is_reported_with_its_outcome() -> None:
    response = TestClient(create_app(FakeSandbox("violation"), "runsc")).post(
        "/call/rules", content=b"{}"
    )
    assert response.status_code == 502
    assert response.json()["outcome"] == "violation"


def test_a_runner_without_a_sandbox_refuses() -> None:
    response = TestClient(create_app(None, None)).post("/call/rules", content=b"{}")
    assert response.status_code == 503


def test_the_runner_reports_health_and_documents_itself() -> None:
    client = TestClient(create_app(FakeSandbox(), "runsc"))
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"name": "habitat-sandbox", "version": "0.0.1", "runtime": "runsc"}
    assert "/call/{entrypoint}" in client.get("/openapi.json").json()["paths"]


def test_the_plugin_entry_point_is_reachable() -> None:
    sandbox = FakeSandbox()
    response = TestClient(create_app(sandbox, "runsc")).post("/call/plugin", content=b"{}")
    assert response.status_code == 200
    assert sandbox.calls == [("plugin", b"{}")]


def test_the_runner_mounts_the_plugin_files_and_the_suites_read_only(tmp_path: Path) -> None:
    """Design notes 051 and 052: the worker loads its siblings by path; suites are mounted
    only when the directory exists, and every mount passes the spec's validation."""
    spec = spec_from_environ({SUITES_ENV: str(tmp_path)})
    targets = {mount.target for mount in spec.ro_mounts}
    assert {WORKER_TARGET, *SIBLINGS.values(), SUITES_TARGET} == targets
    assert validate(spec) == ()
    without = spec_from_environ({SUITES_ENV: str(tmp_path / "missing")})
    assert SUITES_TARGET not in {mount.target for mount in without.ro_mounts}
