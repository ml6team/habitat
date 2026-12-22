"""The apps `habitat up` starts: one hash seed for all, the sealed token for two (note 016),
and the sealed archive folder for the grader alone (note 021)."""

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from habitat_control.shell import services
from habitat_control.shell.services import (  # pyright: ignore[reportPrivateUsage]
    APPS,
    HASH_SEED,
    SEALED_HOLDERS,
    _environment,
)


def test_every_app_runs_with_the_same_hash_seed_and_only_holders_get_the_token() -> None:
    for name in APPS:
        env = _environment(
            name, Path("/w"), "token", {"PYTHONHASHSEED": "random"}, Path("/repo"), Path("/d")
        )
        assert env["PYTHONHASHSEED"] == HASH_SEED
        assert ("HABITAT_SEALED_TOKEN" in env) == (name in SEALED_HOLDERS)
        assert ("HABITAT_SEALED_DIR" in env) == (name == "grader")
        assert "VIRTUAL_ENV" not in env


def test_plugin_hooks_reach_the_sandbox_from_the_rollout_and_suites_only_the_runner() -> None:
    """Design notes 051 and 052: the rollout knows the runner; only the runner gets the
    workspace's plugin suites to mount read-only."""
    suites = Path("/w/constitution/plugins")
    for name in APPS:
        env = _environment(
            name, Path("/w"), "token", {"HABITAT_SANDBOX_SUITES": "/elsewhere"}, Path("/repo"),
            Path("/d"), suites=suites,
        )  # fmt: skip
        assert ("HABITAT_SANDBOX_URL" in env) == (name in ("env", "rollout"))
        assert env.get("HABITAT_SANDBOX_SUITES") == (str(suites) if name == "sandbox" else None)


def test_b069_a_port_base_moves_every_native_app() -> None:
    """Note 069: a second set of native services on its own ports."""
    from habitat_control.shell.services import port_of

    assert [port_of(n, {}) for n in ("env", "rollout", "grader", "sandbox")] == [
        8081, 8082, 8083, 8084,
    ]  # fmt: skip
    moved = {"HABITAT_PORT_BASE": "18600"}
    assert [port_of(n, moved) for n in ("env", "rollout", "grader", "sandbox")] == [
        18601, 18602, 18603, 18604,
    ]  # fmt: skip


@pytest.mark.checkout
def test_a_service_that_ends_while_starting_is_said_at_once_with_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiting out the health check's three minutes hid the error in a log file."""
    real = subprocess.Popen

    def dies(command: list[str], **options: Any) -> Any:
        code = "import sys; print('RuntimeError: no pack', file=sys.stderr); sys.exit(3)"
        return real([sys.executable, "-c", code], **options)

    monkeypatch.setattr(services.subprocess, "Popen", dies)
    monkeypatch.setattr(services, "healthy", lambda url: False)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    began = time.monotonic()
    with pytest.raises(services.ServiceError, match=r"env ended while starting \(exit 3\)") as told:
        services.start(tmp_path, tmp_path, {"HABITAT_PORT_BASE": "28600"})
    assert "RuntimeError: no pack" in str(told.value)
    assert time.monotonic() - began < 60
    assert services.read_registry(tmp_path) is None
