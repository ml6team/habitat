"""Shared helpers for the version 2 tests (design notes 108 and 109): the workspace's plugins and
their suites, and an offline pool worker on a short temporary socket directory (macOS limits a
Unix socket's path to 104 bytes)."""

import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from habitat_core import plugin_rules

import habitat_sandbox.worker

ROOT = Path(__file__).resolve().parents[3]
TAU = ROOT / "examples" / "commerce-demo"
PLUGINS = TAU / "plugins"
SUITES = TAU / "constitution" / "plugins"
SEALED = TAU / "constitution" / "plugins-sealed" / "properties.yaml"
WORKER = Path(habitat_sandbox.worker.__file__)
SOCKET = "worker.sock"


def workspace_plugin(name: str) -> dict[str, Any]:
    """A workspace plugin as the rollout and control send it: name, source, hooks, protocol,
    manifest."""
    source = (PLUGINS / f"{name}.py").read_text(encoding="utf-8")
    manifest = json.loads((PLUGINS / f"{name}.manifest.json").read_text(encoding="utf-8"))
    return {
        "plugin": name,
        "source": source,
        "hooks": plugin_rules.declared_hooks_v2(source),
        "protocol": plugin_rules.PROTOCOL_V2,
        "manifest": manifest,
    }


def v2_plugin(name: str, source: str, manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "plugin": name,
        "source": source,
        "hooks": plugin_rules.declared_hooks_v2(source),
        "protocol": plugin_rules.PROTOCOL_V2,
        "manifest": manifest,
    }


def session_plugin(request: dict[str, Any]) -> dict[str, Any]:
    """The shape `POST /sessions` takes for one plugin."""
    return {
        "name": request["plugin"],
        "source": request["source"],
        "hooks": request["hooks"],
        "manifest": request["manifest"],
    }


def sealed_settings() -> tuple[int, int]:
    """The seed and number of inputs from the constitution's sealed properties (a two-key YAML
    file, read without a YAML parser)."""
    found: dict[str, int] = {}
    for line in SEALED.read_text(encoding="utf-8").splitlines():
        key, colon, value = line.partition(":")
        if colon and key in ("seed", "inputs"):
            found[key] = int(value.strip())
    return found["seed"], found["inputs"]


class PoolWorker:
    """One pool worker as a subprocess, killing only its child's process group."""

    def __init__(
        self, wall: float = 5.0, lifetime: float = 1800.0, extra: tuple[str, ...] = ()
    ) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="hs-"))
        self.wall = wall
        self.lifetime = lifetime
        self.extra = extra
        self.process: subprocess.Popen[bytes] | None = None

    @property
    def path(self) -> Path:
        return self.directory / SOCKET

    def start(self) -> None:
        self.process = subprocess.Popen(
            [
                sys.executable, "-m", "habitat_sandbox.pool_worker", "--socket", str(self.path),
                "--wall", str(self.wall), "--min-lifetime", "0", "--not-contained",
                "--session-lifetime", str(self.lifetime), *self.extra,
            ],
        )  # fmt: skip
        for _ in range(250):
            if self.path.exists():
                return
            time.sleep(0.02)
        raise AssertionError("the worker never bound its socket")

    def stop(self) -> None:
        if self.process is not None:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
            self.process.wait(timeout=5)
        shutil.rmtree(self.directory, ignore_errors=True)


@contextlib.contextmanager
def pool_worker(wall: float = 5.0, lifetime: float = 1800.0) -> Iterator[PoolWorker]:
    worker = PoolWorker(wall, lifetime)
    worker.start()
    try:
        yield worker
    finally:
        worker.stop()
