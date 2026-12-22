"""The pinned collector in a throwaway container for the `docker` tests (design note 150):
the repository's `collector/config.yaml`, delivering to an ingest this process serves. Names
start `habitat-night-`; containers and volumes are removed when the test ends."""

import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
import yaml
from fastapi import FastAPI
from habitat_core.trace_record import Span, otlp_export, spans_of

from habitat_control.ports import TraceRecord
from habitat_control.shell.ingest import INGEST_PATH, mount_ingest

from .pg_support import REPO, docker

COLLECTOR_IMAGE = (
    "otel/opentelemetry-collector-contrib:0.162.0"
    "@sha256:39923a8e431bd1f57be82411999d389fcfe40857492e4365456d97a4c1f74be6"
)
TOKEN = "hab-ingest-0123456789abcdef"
CONFIG = REPO / "collector" / "config.yaml"
TRACE_STORE = "/var/lib/habitat/traces"
WAIT = 45.0


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass
class Received:
    """One request control's ingest got, and how it answered."""

    headers: dict[str, str]
    body: bytes
    status: int = 0
    answer: bytes = b""

    def spans(self) -> list[Span]:
        return list(spans_of(json.loads(self.body)))


class Recorder:
    """ASGI middleware that keeps every request to the ingest and its answer."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.seen: list[Received] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("path") != INGEST_PATH:
            await self.app(scope, receive, send)
            return
        chunks: list[Any] = []
        while True:
            message = await receive()
            chunks.append(message)
            if not message.get("more_body"):
                break
        found = Received(
            headers={k.decode().lower(): v.decode() for k, v in scope["headers"]},
            body=b"".join(c.get("body", b"") for c in chunks),
        )

        async def replay() -> Any:
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        async def record(message: Any) -> None:
            if message["type"] == "http.response.start":
                found.status = message["status"]
            elif message["type"] == "http.response.body":
                found.answer += message.get("body", b"")
                if not message.get("more_body"):
                    self.seen.append(found)
            await send(message)

        await self.app(scope, replay, record)


@dataclass
class Ingest:
    """Control's ingest served by this process on a local port."""

    port: int
    recorder: Recorder
    server: uvicorn.Server
    thread: threading.Thread

    @property
    def seen(self) -> list[Received]:
        return list(self.recorder.seen)

    def delivered(self, status: int = 200) -> list[Span]:
        return [s for r in self.seen if r.status == status for s in r.spans()]

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def serve_ingest(traces: TraceRecord) -> Ingest:
    app = FastAPI()
    assert mount_ingest(app, traces, token=TOKEN)
    recorder = Recorder(app)
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(recorder, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    return Ingest(port, recorder, server, thread)


@dataclass
class Collector:
    name: str
    port: int
    volume: str
    workdir: Path = field(default_factory=lambda: Path(tempfile.mkdtemp(prefix="habitat-night-")))

    def send(self, spans: list[Span]) -> None:
        response = httpx.post(
            f"http://127.0.0.1:{self.port}/v1/traces", json=otlp_export(spans), timeout=15
        )
        assert response.status_code == 200, response.text

    def stored(self, name: str = "traces.jsonl") -> list[Span]:
        """The spans in the collector's trace store file: every span, unfiltered."""
        target = self.workdir / name
        target.unlink(missing_ok=True)
        docker("cp", f"{self.name}:{TRACE_STORE}/{name}", str(target), check=False)
        if not target.is_file():
            return []
        lines = target.read_text(encoding="utf-8").splitlines()
        return [span for line in lines if line.strip() for span in spans_of(json.loads(line))]

    def logs(self) -> str:
        done = docker("logs", self.name, check=False)
        return done.stdout + done.stderr


@contextmanager
def collector(
    name: str,
    environ: Mapping[str, str],
    config: Mapping[str, Any] | None = None,
    extra: tuple[Path, ...] = (),
    files: Mapping[str, str] | None = None,
    network: str | None = None,
) -> Iterator[Collector]:
    """The pinned collector on the repository's configuration (or `config`, a changed copy of
    it), with `extra` configuration files merged over it and `files` copied into it."""
    volume = f"{name}-store"
    # Under the repository's ignored `runs/`: an engine in a virtual machine shares the
    # checkout with it, and not always the system's temporary directory.
    workdir = REPO / "runs" / name
    shutil.rmtree(workdir, ignore_errors=True)
    (workdir / "secrets").mkdir(parents=True)
    (workdir / "pipelines").mkdir()
    docker("rm", "-f", "-v", name, check=False)
    docker("volume", "rm", volume, check=False)
    try:
        docker("volume", "create", volume)
        source = workdir / "config.yaml"
        if config is not None:
            source.write_text(yaml.safe_dump(dict(config), sort_keys=False), encoding="utf-8")
        else:
            source.write_text(CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
        for path in extra:
            (workdir / "pipelines" / path.name).write_text(path.read_text(encoding="utf-8"))
        for target, content in {"ingest-token": TOKEN, **(files or {})}.items():
            (workdir / "secrets" / target).write_text(content, encoding="utf-8")
        arguments = ["--config=/etc/otelcol/config.yaml"]
        arguments += [f"--config=/etc/otelcol/pipelines/{path.name}" for path in extra]
        docker(
            "create", "--name", name, "--user", "0", "-p", "127.0.0.1::4318",
            "--add-host", "host.docker.internal:host-gateway",
            *(("--network", network) if network else ()),
            "-v", f"{volume}:{TRACE_STORE}", "--tmpfs", "/var/lib/habitat/usage",
            "-v", f"{source}:/etc/otelcol/config.yaml:ro",
            "-v", f"{workdir / 'pipelines'}:/etc/otelcol/pipelines:ro",
            "-v", f"{workdir / 'secrets'}:/run/secrets:ro",
            *[item for key, value in environ.items() for item in ("-e", f"{key}={value}")],
            COLLECTOR_IMAGE, *arguments,
        )  # fmt: skip
        docker("start", name)
        port = int(
            docker("port", name, "4318/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        )
        found = Collector(name, port, volume, workdir)
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            try:
                httpx.post(f"http://127.0.0.1:{port}/v1/traces", json={}, timeout=2)
                break
            except httpx.HTTPError:
                time.sleep(0.3)
        else:
            pytest.fail(found.logs()[-3000:])
        yield found
    finally:
        docker("rm", "-f", "-v", name, check=False)
        docker("volume", "rm", volume, check=False)
        shutil.rmtree(workdir, ignore_errors=True)


def wait_for[T](probe: Callable[[], T | None], what: str, seconds: float = WAIT) -> T:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = probe()
        if found is not None:
            return found
        time.sleep(0.4)
    pytest.fail(f"not in time: {what}")


def run_collector_once(*args: str) -> subprocess.CompletedProcess[str]:
    return docker(*args, check=False)
