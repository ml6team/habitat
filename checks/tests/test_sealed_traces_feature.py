"""Bindings for features/sealed_traces.feature (design notes 067 and 095).

B095.1, B067.2 and B095.6 read `collector/config.yaml` with every optional pipeline file and
evaluate the sealed filter's conditions over sample spans; they need no Docker. B095.7 is
marked `docker`: it runs the collector image on this configuration beside a second collector
standing in for Langfuse, sends five spans, and reads what each kept.
"""

from __future__ import annotations

import io
import json
import re
import socket
import subprocess
import tarfile
import time
import urllib.request
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
import yaml
from pytest_bdd import given, scenarios, then, when

scenarios("sealed_traces.feature")

SEALED_ATTRIBUTE = "habitat.sealed"
TOOL_ATTRIBUTES = ("gen_ai.tool.call.arguments", "gen_ai.tool.call.result")
OUTBOUND_ATTRIBUTE = "agentgateway.outbound.kind"
FILTER = "filter/sealed"
TRACE_STORE = "file/traces"
STORE_PATH = "/var/lib/habitat/traces/traces.jsonl"
IMAGE = "otel/opentelemetry-collector-contrib:0.162.0"
SPANS = (
    "chat sealed",
    "tools/call sealed_lookup",
    "chat open",
    "tools/call find_member",
    "POST ollama:11434",
)
# Sample spans' attributes, as the gateway records them (notes 067 and 095).
SAMPLE_SPANS: Mapping[str, Mapping[str, str]] = {
    "sealed model": {SEALED_ATTRIBUTE: "true", "gen_ai.input.messages": "[sealed task]"},
    "sealed tool": {
        SEALED_ATTRIBUTE: "true",
        "mcp.method.name": "tools/call",
        TOOL_ATTRIBUTES[0]: '{"order_id": "#W1"}',
        TOOL_ATTRIBUTES[1]: "sealed result",
    },
    "unmarked model": {"gen_ai.input.messages": "[open task]"},
    "unmarked tool": {
        "mcp.method.name": "tools/call",
        TOOL_ATTRIBUTES[0]: '{"query": "M1005"}',
        TOOL_ATTRIBUTES[1]: "ok",
    },
    "outbound": {OUTBOUND_ATTRIBUTE: "Primary", "http.path": "/v1/chat/completions"},
}
# The two forms of OTTL condition the filter may use; anything else fails the check, so the
# check never passes over a condition it does not understand.
EQUALS = re.compile(r'^attributes\["([^"]+)"\] == "([^"]*)"$')
PRESENT = re.compile(r'^attributes\["([^"]+)"\] != nil$')


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _strings(value: object) -> list[str]:
    return [str(v) for v in cast(list[object], value)] if isinstance(value, list) else []


@dataclass(frozen=True, slots=True)
class Pipeline:
    name: str
    processors: tuple[str, ...]
    exporters: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Collector:
    pipelines: tuple[Pipeline, ...]
    processors: Mapping[str, object]


def load_collector(repo: Path) -> Collector:
    """The configuration as the collector merges it: config.yaml, then every optional file."""
    files = [
        repo / "collector" / "config.yaml",
        *sorted((repo / "collector" / "pipelines").glob("*.yaml")),
    ]
    pipelines: dict[str, Pipeline] = {}
    processors: dict[str, object] = {}
    for path in files:
        data = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")))
        processors.update(_mapping(data.get("processors")))
        for name, spec in _mapping(_mapping(data.get("service")).get("pipelines")).items():
            found = _mapping(spec)
            pipelines[name] = Pipeline(
                name=name,
                processors=tuple(_strings(found.get("processors"))),
                exporters=tuple(_strings(found.get("exporters"))),
            )
    return Collector(pipelines=tuple(pipelines.values()), processors=processors)


def is_advisory(exporter: str) -> bool:
    """Every exporter but the local files leaves for an advisory platform."""
    return not exporter.startswith("file/")


# --- B067.2 --------------------------------------------------------------------------------


@when(
    "the collector's configuration is read with every optional pipeline", target_fixture="collector"
)
def read_collector(repo: Path) -> Collector:
    return load_collector(repo)


@then("every pipeline that exports to an advisory platform runs the sealed filter first")
def advisory_filtered(collector: Collector) -> None:
    advisory = [
        p
        for p in collector.pipelines
        if p.name.startswith("traces") and any(map(is_advisory, p.exporters))
    ]
    assert {p.name for p in advisory} >= {
        "traces/langfuse",
        "traces/azure-monitor",
        "traces/cloud-trace",
        "traces/langsmith",
        "traces/mlflow",
    }
    for pipeline in advisory:
        assert FILTER in pipeline.processors, pipeline
        assert pipeline.processors.index(FILTER) < pipeline.processors.index("batch"), pipeline
        assert all(map(is_advisory, pipeline.exporters)), pipeline


def filter_conditions(collector: Collector) -> list[str]:
    found = _mapping(collector.processors.get(FILTER))
    assert found.get("error_mode") == "ignore"
    return _strings(_mapping(found.get("traces")).get("span"))


def holds(condition: str, attributes: Mapping[str, str]) -> bool:
    """One condition over a span's attributes: equality with a string, or presence."""
    equals = EQUALS.match(condition)
    if equals is not None:
        return attributes.get(equals.group(1)) == equals.group(2)
    present = PRESENT.match(condition)
    assert present is not None, f"the check cannot evaluate {condition!r}"
    return present.group(1) in attributes


def dropped(collector: Collector, span: str) -> bool:
    """The filter drops a span when any of its conditions holds."""
    return any(holds(c, SAMPLE_SPANS[span]) for c in filter_conditions(collector))


@then("every condition of the sealed filter is one this check can evaluate")
def conditions_known(collector: Collector) -> None:
    conditions = filter_conditions(collector)
    assert conditions
    for condition in conditions:
        assert EQUALS.match(condition) or PRESENT.match(condition), condition


@then("the sealed filter drops a sealed model span, a sealed tool span and an outbound span")
def drops_marked(collector: Collector) -> None:
    for span in ("sealed model", "sealed tool", "outbound"):
        assert dropped(collector, span), span


@then("the sealed filter keeps an unmarked tool span and an unmarked model span")
def keeps_unmarked(collector: Collector) -> None:
    for span in ("unmarked tool", "unmarked model"):
        assert not dropped(collector, span), span


@then("the pipeline that writes the trace store runs no filter")
def store_unfiltered(collector: Collector) -> None:
    stores = [p for p in collector.pipelines if TRACE_STORE in p.exporters]
    assert [p.name for p in stores] == ["traces"]
    assert not any(name.startswith("filter") for name in stores[0].processors)


@then("no advisory exporter shares a pipeline with the trace store")
def store_alone(collector: Collector) -> None:
    for pipeline in collector.pipelines:
        if TRACE_STORE in pipeline.exporters:
            assert pipeline.exporters == (TRACE_STORE,), pipeline


# --- B067.3 (docker) ------------------------------------------------------------------------


def _docker(args: Sequence[str], timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
    )


@dataclass
class Stack:
    network: str
    collector: str
    standin: str
    port: int


@given(
    "the collector running its configuration with a stand-in for Langfuse", target_fixture="stack"
)
def running(repo: Path) -> Iterator[Stack]:
    """Design note 150 §10: the Langfuse pipeline is an optional file, switched on here."""
    yield from _running(repo, with_langfuse=True)


@given("the collector running its default configuration alone", target_fixture="stack")
def running_default(repo: Path) -> Iterator[Stack]:
    yield from _running(repo, with_langfuse=False)


def _running(repo: Path, with_langfuse: bool) -> Iterator[Stack]:
    if _docker(("image", "inspect", IMAGE)).returncode != 0:
        pytest.skip(f"the collector image {IMAGE} is not pulled")
    suffix = uuid.uuid4().hex[:8]
    network = f"habitat-m1fix-sealed-{suffix}"
    names = (f"habitat-m1fix-collector-{suffix}", f"habitat-m1fix-langfuse-{suffix}")
    volume = f"habitat-m1fix-store-{suffix}"
    assert _docker(("network", "create", network)).returncode == 0
    assert _docker(("volume", "create", volume)).returncode == 0
    try:
        config = repo / "checks" / "tests" / "fixtures" / "langfuse-standin.yaml"
        token = repo / "checks" / "tests" / "fixtures" / "ingest-token"
        standin = _docker((
            "run", "-d", "--name", names[1], "--network", network,
            "--network-alias", "langfuse-web",
            "-v", f"{config}:/etc/otelcol/config.yaml:ro",
            IMAGE, "--config=/etc/otelcol/config.yaml",
        ))  # fmt: skip
        assert standin.returncode == 0, standin.stderr
        # Root only so the collector can write the fresh, root-owned volume (compose hands it to
        # the collector's user with a one-shot service instead).
        collector = _docker((
            "run", "-d", "--name", names[0], "--network", network, "--user", "0",
            "-p", "127.0.0.1::4318", "-v", f"{volume}:/var/lib/habitat/traces",
            # The usage stream's own directory (note 103), which compose gives it as a volume.
            "--tmpfs", "/var/lib/habitat/usage",
            "-e", "LANGFUSE_OTLP_TRACES_ENDPOINT=http://langfuse-web:3000/api/public/otel/v1/traces",
            "-e", "LANGFUSE_OTLP_AUTH=c3RhbmQtaW46c3RhbmQtaW4=",
            "-v", f"{repo / 'collector' / 'config.yaml'}:/etc/otelcol/config.yaml:ro",
            "-v", f"{repo / 'collector' / 'pipelines'}:/etc/otelcol/pipelines:ro",
            # The default configuration reads the ingest token's file when it starts (note
            # 150 §7); control is not here, so the record's exporter retries and delivers nothing.
            "-v", f"{token}:/run/secrets/ingest-token:ro",
            IMAGE, "--config=/etc/otelcol/config.yaml",
            *(("--config=/etc/otelcol/pipelines/langfuse.yaml",) if with_langfuse else ()),
        ))  # fmt: skip
        assert collector.returncode == 0, collector.stderr
        mapped = _docker(("port", names[0], "4318/tcp")).stdout.strip().splitlines()[0]
        yield Stack(network, names[0], names[1], int(mapped.rsplit(":", 1)[-1]))
    finally:
        _docker(("rm", "-f", *names))
        _docker(("network", "rm", network))
        _docker(("volume", "rm", volume))


def _span(name: str, index: int, attributes: Mapping[str, str]) -> dict[str, object]:
    now = time.time_ns()
    return {
        "traceId": f"{index + 1:032x}",
        "spanId": f"{index + 1:016x}",
        "name": name,
        "kind": 2,
        "startTimeUnixNano": str(now - 1_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attributes.items()],
    }


def _wait_for_port(port: int, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.5)
    raise AssertionError(f"the collector never listened on {port}")


@when(
    "a sealed model span, a sealed tool span, an unmarked model span, an unmarked tool span and "
    "an outbound span arrive",
    target_fixture="kept",
)
def send(stack: Stack) -> dict[str, str]:
    _wait_for_port(stack.port)
    kinds = ("sealed model", "sealed tool", "unmarked model", "unmarked tool", "outbound")
    spans = [
        _span(name, index, SAMPLE_SPANS[kind])
        for index, (name, kind) in enumerate(zip(SPANS, kinds, strict=True))
    ]
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "agentgateway"}}
                    ]
                },
                "scopeSpans": [{"scope": {"name": "b067-3"}, "spans": spans}],
            }
        ]
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{stack.port}/v1/traces",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    for _ in range(20):
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                assert response.status == 200
                break
        except OSError:
            time.sleep(0.5)
    else:
        raise AssertionError("the collector did not accept the spans")
    deadline = time.monotonic() + 30
    standin = ""
    while time.monotonic() < deadline and not (SPANS[2] in standin and SPANS[3] in standin):
        time.sleep(1)
        standin = _docker(("logs", stack.standin)).stdout + _docker(("logs", stack.standin)).stderr
    time.sleep(3)  # a later batch would carry a span the filter let through
    standin = _docker(("logs", stack.standin)).stdout + _docker(("logs", stack.standin)).stderr
    assert _docker(("stop", "-t", "10", stack.collector)).returncode == 0
    copied = subprocess.run(
        ["docker", "cp", f"{stack.collector}:{STORE_PATH}", "-"], capture_output=True, check=False
    )
    assert copied.returncode == 0, copied.stderr
    with tarfile.open(fileobj=io.BytesIO(copied.stdout)) as archive:
        member = archive.extractfile(archive.getmembers()[0])
        assert member is not None
        store = member.read().decode()
    return {"store": store, "standin": standin}


@then("the trace store holds all five spans")
def store_holds_all(kept: dict[str, str]) -> None:
    for name in SPANS:
        assert f'"name":"{name}"' in kept["store"], kept["store"][:2000]


@then("the stand-in for Langfuse received only the unmarked model span and the unmarked tool span")
def standin_unmarked_only(kept: dict[str, str]) -> None:
    for received in (SPANS[2], SPANS[3]):
        assert received in kept["standin"], kept["standin"][-3000:]
    for left_out in (SPANS[0], SPANS[1], SPANS[4]):
        assert left_out not in kept["standin"], left_out


# --- Design note 150 §10: B150.44 and B150.45 (docker) ---------------------------------------

EPISODE = "ep-7"
EPISODE_TRACE = "000000000000000000000000000000e7"
ROOT = "00000000000000e0"


def _post(stack: Stack, spans: list[dict[str, object]], scope: str) -> None:
    _wait_for_port(stack.port)
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "agentgateway"}}
                    ]
                },
                "scopeSpans": [{"scope": {"name": scope}, "spans": spans}],
            }
        ]
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{stack.port}/v1/traces",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    for _ in range(20):
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                assert response.status == 200
                return
        except OSError:
            time.sleep(0.5)
    raise AssertionError("the collector did not accept the spans")


def _logs(name: str) -> str:
    found = _docker(("logs", name))
    return found.stdout + found.stderr


def _store(stack: Stack) -> str:
    assert _docker(("stop", "-t", "10", stack.collector)).returncode == 0
    copied = subprocess.run(
        ["docker", "cp", f"{stack.collector}:{STORE_PATH}", "-"], capture_output=True, check=False
    )
    assert copied.returncode == 0, copied.stderr
    with tarfile.open(fileobj=io.BytesIO(copied.stdout)) as archive:
        member = archive.extractfile(archive.getmembers()[0])
        assert member is not None
        return member.read().decode()


@when(
    "a sealed model span, a sealed tool span, an unmarked model span, an unmarked tool span and "
    "an outbound span arrive at it",
    target_fixture="kept",
)
def send_default(stack: Stack) -> dict[str, str]:
    kinds = ("sealed model", "sealed tool", "unmarked model", "unmarked tool", "outbound")
    spans = [
        _span(name, index, SAMPLE_SPANS[kind])
        for index, (name, kind) in enumerate(zip(SPANS, kinds, strict=True))
    ]
    _post(stack, spans, "b150-44")
    time.sleep(5)
    logs = _logs(stack.collector)
    return {"store": _store(stack), "collector": logs, "standin": _logs(stack.standin)}


@then("its trace store holds all five spans and it names no Langfuse exporter")
def default_alone(kept: dict[str, str]) -> None:
    for name in SPANS:
        assert f'"name":"{name}"' in kept["store"], kept["store"][:2000]
    assert "Everything is ready" in kept["collector"], kept["collector"][-2000:]
    assert "langfuse" not in kept["collector"].lower()
    # The stand-in for Langfuse is up beside it and is sent nothing.
    for name in SPANS:
        assert name not in kept["standin"]


def _episode_span(
    name: str, span_id: str, parent: str | None, extra: Mapping[str, str]
) -> dict[str, object]:
    found = _span(name, 0, {"habitat.episode": EPISODE, "habitat.run": "run-a", **extra})
    found["traceId"] = EPISODE_TRACE
    found["spanId"] = span_id
    if parent is not None:
        found["parentSpanId"] = parent
    return found


@when(
    "the spans of an open episode, with control's root span, and a sealed span of another "
    "trace arrive",
    target_fixture="kept",
)
def send_episode(stack: Stack) -> dict[str, str]:
    spans = [
        _episode_span("habitat.episode", ROOT, None, {"habitat.case": "j1#4"}),
        _episode_span("chat customer", "00000000000000e1", ROOT, SAMPLE_SPANS["unmarked model"]),
        _episode_span("chat agent", "00000000000000e2", ROOT, SAMPLE_SPANS["unmarked model"]),
        _episode_span("tools/call look", "00000000000000e3", ROOT, SAMPLE_SPANS["unmarked tool"]),
        _span("chat sealed elsewhere", 40, SAMPLE_SPANS["sealed model"]),
    ]
    _post(stack, spans, "b150-45")
    deadline = time.monotonic() + 30
    standin = ""
    while time.monotonic() < deadline and "tools/call look" not in standin:
        time.sleep(1)
        standin = _logs(stack.standin)
    time.sleep(3)  # a later batch would carry a span the filter let through
    return {"standin": _logs(stack.standin)}


def _received(standin: str) -> dict[str, str]:
    """Each span the stand-in printed (the debug exporter's detailed form), by name."""
    blocks = re.split(r"\nSpan #\d+\n", standin)
    found: dict[str, str] = {}
    for block in blocks[1:]:
        name = re.search(r"Name\s*:\s*(.+)", block)
        if name:
            found[name.group(1).strip()] = block
    return found


@then(
    "the stand-in for Langfuse received the episode's spans in one trace, each with the "
    "episode as its session"
)
def one_trace_one_session(kept: dict[str, str]) -> None:
    received = _received(kept["standin"])
    names = ("habitat.episode", "chat customer", "chat agent", "tools/call look")
    for name in names:
        assert name in received, kept["standin"][-3000:]
        block = received[name]
        assert re.search(rf"Trace ID\s*:\s*{EPISODE_TRACE}", block), block
        assert re.search(rf"session\.id: Str\({EPISODE}\)", block), block
        assert re.search(rf"habitat\.episode: Str\({EPISODE}\)", block), block
    for name in names[1:]:
        assert re.search(rf"Parent ID\s*:\s*{ROOT}", received[name]), received[name]
    assert not re.search(r"Parent ID\s*:\s*[0-9a-f]{16}", received["habitat.episode"])


@then("it received nothing of the sealed span")
def no_sealed_at_standin(kept: dict[str, str]) -> None:
    assert "chat sealed elsewhere" not in kept["standin"]
    assert "[sealed task]" not in kept["standin"]
    assert SEALED_ATTRIBUTE not in kept["standin"]
