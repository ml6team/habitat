"""Step definitions for features/trace_context_live.feature (design note 150 §4). `docker`.

As `test_gateway_live_feature`: the env runtime serves on a local port in this process, with a
stand-in model server beside it; the pinned agentgateway and the OpenTelemetry Collector run
in throwaway containers named `habitat-night-*`, removed when the module ends. The gateway's
configuration is the one Habitat renders, unchanged.
"""

import json
import secrets
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
import yaml
from habitat_core.gateway import (
    BackendEndpoint,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
    render,
)
from habitat_core.otlp import attributes
from habitat_core.trace_record import (
    MODEL_SPAN_ATTRIBUTES,
    TOOL_SPAN_ATTRIBUTES,
    Span,
    call_of,
    derive,
    root_span,
    spans_of,
    turns,
)
from habitat_core.traces import (
    METER_HEADER,
    SEALED_ATTRIBUTE,
    SEALED_HEADER,
    trace_headers,
    trace_ids,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.mcp import SESSION_META
from habitat_env.shell.runtime import Runtime

from .memory_pack import module
from .test_gateway_live_feature import (
    COLLECTOR_CONFIG,
    COLLECTOR_IMAGE,
    EXPIRES,
    GATEWAY_IMAGE,
    LOCK,
    WAIT,
    _docker,
    _free_port,
    _port,
    _workspace,
)

pytestmark = pytest.mark.docker
scenarios("trace_context_live.feature")

RUN, CASE, EPISODE = "run-a", "j1#4", "ep-7"
METER = f"{RUN}/play/{EPISODE}"
NETWORK, COLLECTOR, GATEWAY = "habitat-night-net", "habitat-night-otel", "habitat-night-gw"
COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "fake-model",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "Hello."}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
}


class Model:
    """A stand-in OpenAI-compatible server: every chat completion answers "Hello."."""

    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("content-length", "0")))
                body = json.dumps(COMPLETION).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return None

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = int(self.httpd.server_address[1])

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@dataclass
class Stack:
    env_url: str
    mcp_url: str
    llm_url: str
    keys: dict[str, str]
    workdir: Path

    def spans(self) -> list[Span]:
        target = self.workdir / "traces.jsonl"
        target.unlink(missing_ok=True)
        subprocess.run(
            ["docker", "cp", f"{COLLECTOR}:/out/traces.jsonl", str(target)],
            capture_output=True,
            check=False,
        )
        if not target.is_file():
            return []
        return [
            span
            for line in target.read_text().splitlines()
            if line.strip()
            for span in spans_of(json.loads(line))
        ]


def _remove() -> None:
    subprocess.run(
        ["docker", "rm", "-f", "-v", GATEWAY, COLLECTOR], capture_output=True, check=False
    )
    subprocess.run(["docker", "network", "rm", NETWORK], capture_output=True, check=False)
    subprocess.run(["docker", "volume", "rm", NETWORK], capture_output=True, check=False)


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    workdir = Path(tempfile.mkdtemp(prefix="habitat-night-"))
    root = workdir / "workspace"
    workspace = _workspace(root)
    token = secrets.token_urlsafe(32)
    runtime = load_runtime(
        root, sealed_token=None, importer=lambda _: module(), gateway_token=token
    )
    assert isinstance(runtime, Runtime), runtime
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(runtime), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    model = Model()
    keys = {name: f"hab-{secrets.token_urlsafe(24)}" for name in key_names(workspace)}
    result = plan(
        workspace,
        profile="test",
        run="live",
        expires_at=EXPIRES,
        keys=keys,
        endpoints={
            "fake": BackendEndpoint(base_url=f"http://host.docker.internal:{model.port}/v1")
        },
        targets=GatewayTargets(
            env_url=f"http://host.docker.internal:{port}",
            collector=f"{COLLECTOR}:4317",
            env_token_file="/gateway-token",
        ),
        tools=LOCK,
    )
    assert isinstance(result, GatewayPlan), result
    (workdir / "config.yaml").write_text(render(result))
    (workdir / "gateway-token").write_text(token)
    (workdir / "collector.yaml").write_text(yaml.safe_dump(COLLECTOR_CONFIG))
    _remove()
    try:
        _docker("network", "create", NETWORK)
        _docker("volume", "create", NETWORK)
        _docker(
            "create", "--name", COLLECTOR, "--network", NETWORK, "--user", "0:0",
            "-v", f"{NETWORK}:/out", COLLECTOR_IMAGE, "--config=/collector.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "collector.yaml"), f"{COLLECTOR}:/collector.yaml")
        _docker("start", COLLECTOR)
        _docker(
            "create", "--name", GATEWAY, "--network", NETWORK,
            "--add-host", "host.docker.internal:host-gateway",
            "--tmpfs", "/data:uid=65532,gid=65532",
            "-p", "127.0.0.1::3000", "-p", "127.0.0.1::4000", "-p", "127.0.0.1::15021",
            GATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "config.yaml"), f"{GATEWAY}:/config.yaml")
        _docker("cp", str(workdir / "gateway-token"), f"{GATEWAY}:/gateway-token")
        _docker("start", GATEWAY)
        ready = f"http://127.0.0.1:{_port(GATEWAY, 15021)}/healthz/ready"
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            try:
                if httpx.get(ready, timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            pytest.fail(_docker("logs", GATEWAY)[-2000:])
        yield Stack(
            env_url=f"http://127.0.0.1:{port}",
            mcp_url=f"http://127.0.0.1:{_port(GATEWAY, 3000)}/mcp",
            llm_url=f"http://127.0.0.1:{_port(GATEWAY, 4000)}/v1",
            keys=keys,
            workdir=workdir,
        )
    finally:
        _remove()
        model.close()
        server.should_exit = True
        thread.join(timeout=10)


@dataclass
class Ctx:
    stack: Stack
    session: str = ""
    marks: dict[str, str] = field(default_factory=dict[str, str])
    record: Any = None


@pytest.fixture
def ctx(stack: Stack) -> Ctx:
    return Ctx(stack)


def _headers() -> dict[str, str]:
    return {**trace_headers(RUN, CASE, EPISODE), METER_HEADER: METER}


def chat(ctx: Ctx, role: str, headers: dict[str, str], mark: str) -> None:
    """One chat completion through the gateway as `role`; `mark` is in the prompt, so the
    call's span can be found among the spans of other scenarios."""
    response = httpx.post(
        f"{ctx.stack.llm_url}/chat/completions",
        json={"model": role, "messages": [{"role": "user", "content": mark}]},
        headers={"authorization": f"Bearer {ctx.stack.keys[role]}", **headers},
        timeout=30,
    )
    assert response.status_code == 200, response.text
    ctx.marks[role] = mark


def rpc(ctx: Ctx, method: str, params: dict[str, Any], headers: dict[str, str]) -> None:
    response = httpx.post(
        ctx.stack.mcp_url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2025-06-18",
            "authorization": f"Bearer {ctx.stack.keys['tools.agent.ana']}",
            **headers,
        },
        timeout=15,
    )
    assert response.status_code == 200, response.text


def _attrs(span: Span) -> dict[str, object]:
    return attributes(list(span.attributes))


def _wait(ctx: Ctx, wanted: Any, what: str) -> list[Span]:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        found = [s for s in ctx.stack.spans() if wanted(s)]
        if found:
            return found
        time.sleep(0.5)
    pytest.fail(f"the collector did not write {what} in time")


def _model_span(ctx: Ctx, role: str) -> Span:
    mark = ctx.marks[role]
    found = _wait(
        ctx,
        lambda s: (
            mark in str(_attrs(s).get("gen_ai.input.messages", ""))
            and "agentgateway.outbound.kind" not in _attrs(s)
        ),
        f"the model span of {role}",
    )
    assert len(found) == 1
    return found[0]


def _tool_spans(ctx: Ctx, method: str) -> list[Span]:
    return _wait(
        ctx,
        lambda s: (
            _attrs(s).get("mcp.method.name") == method
            and _attrs(s).get("habitat.episode") == EPISODE
        ),
        f"the {method} span",
    )


@given(
    parsers.parse(
        "the runtime, a stand-in model and the pinned gateway are up for the open episode "
        '"{episode}" of run "{run}", case "{case}"'
    )
)
def up(ctx: Ctx, episode: str, run: str, case: str) -> None:
    assert (run, case, episode) == (RUN, CASE, EPISODE)
    assert httpx.get(f"{ctx.stack.env_url}/healthz", timeout=5).status_code == 200


@given(parsers.parse('a session on "shop" opened for "{agent}"'))
def session_for(ctx: Ctx, agent: str) -> None:
    body = {"department": "shop", "task_id": "t1", "counterpart": "none", "agent": agent}
    response = httpx.post(f"{ctx.stack.env_url}/sessions", json=body, timeout=15)
    assert response.status_code == 201, response.text
    ctx.session = response.json()["session_id"]


@when(
    "the agent's model and the customer's model are each called through the gateway with the "
    "episode's headers and its meter tag"
)
def model_calls(ctx: Ctx) -> None:
    chat(ctx, "customer.shop", _headers(), f"open-{secrets.token_hex(6)}")
    chat(ctx, "agent.ana.resolve", _headers(), f"open-{secrets.token_hex(6)}")


def _is_child(span: Span) -> None:
    trace_id, root = trace_ids(RUN, EPISODE)
    assert (span.trace_id, span.parent_span_id) == (trace_id, root)
    assert span.span_id != root


@then("each call's span has the episode's trace id and the root span as its parent")
def models_joined(ctx: Ctx) -> None:
    for role in ("customer.shop", "agent.ana.resolve"):
        _is_child(_model_span(ctx, role))


@then(
    parsers.parse(
        'each carries "habitat.run", "habitat.case" and "habitat.episode" beside its role and '
        "its meter tag"
    )
)
def models_named(ctx: Ctx) -> None:
    for role in ("customer.shop", "agent.ana.resolve"):
        found = _attrs(_model_span(ctx, role))
        assert (found["habitat.run"], found["habitat.case"], found["habitat.episode"]) == (
            RUN,
            CASE,
            EPISODE,
        )
        assert (found["habitat.role"], found["habitat.meter"]) == (role, METER)
        assert SEALED_ATTRIBUTE not in found


@then("each carries what a model span must carry")
def model_contract(ctx: Ctx) -> None:
    for role in ("customer.shop", "agent.ana.resolve"):
        span = _model_span(ctx, role)
        found = _attrs(span)
        # The cached and the reasoning counts are recorded when the provider reports them;
        # the stand-in reports neither.
        optional = {
            "gen_ai.usage.cache_read.input_tokens",
            "gen_ai.usage.reasoning_tokens",
        }
        missing = [name for name in MODEL_SPAN_ATTRIBUTES if name not in found]
        assert set(missing) <= optional, missing
        derived = derive(span)
        assert (derived.call, derived.run, derived.episode, derived.case_id) == (
            "model",
            RUN,
            EPISODE,
            CASE,
        )
        assert (derived.failed, derived.http_status) == (False, 200)
        assert (derived.input_tokens, derived.output_tokens) == (3, 2)


@when(
    parsers.parse(
        '"{agent}" lists the tools and looks up an order through the gateway with the '
        "episode's headers"
    )
)
def tool_calls(ctx: Ctx, agent: str) -> None:
    rpc(ctx, "tools/list", {}, _headers())
    params = {
        "name": "shop_look",
        "arguments": {"order": "o1"},
        "_meta": {SESSION_META: ctx.session},
    }
    rpc(ctx, "tools/call", params, _headers())


@then(
    "the listing's span and the call's span have the episode's trace id and the root span as "
    "their parent"
)
def tools_joined(ctx: Ctx) -> None:
    for method in ("tools/list", "tools/call"):
        for span in _tool_spans(ctx, method):
            _is_child(span)


@then(parsers.parse('each carries "habitat.run", "habitat.case" and "habitat.episode"'))
def tools_named(ctx: Ctx) -> None:
    for method in ("tools/list", "tools/call"):
        for span in _tool_spans(ctx, method):
            found = _attrs(span)
            assert (found["habitat.run"], found["habitat.case"], found["habitat.episode"]) == (
                RUN,
                CASE,
                EPISODE,
            )
            assert found["habitat.role"] == "agent.ana"


@then("the call's span carries what a tool span must carry")
def tool_contract(ctx: Ctx) -> None:
    calls = [s for s in _tool_spans(ctx, "tools/call") if "gen_ai.tool.name" in _attrs(s)]
    assert calls
    span = calls[-1]
    found = _attrs(span)
    assert not [name for name in TOOL_SPAN_ATTRIBUTES if name not in found]
    assert found["habitat.session"] == ctx.session
    derived = derive(span)
    assert (derived.call, derived.tool, derived.run, derived.episode, derived.case_id) == (
        "tool",
        "look",
        RUN,
        EPISODE,
        CASE,
    )
    # A listing is no call of a turn: it is joined to its episode and kept out of the turns.
    listing = derive(_tool_spans(ctx, "tools/list")[-1])
    assert (listing.call, listing.episode) == ("other", EPISODE)


@when("a model is called through the gateway with the sealed mark and the meter tag only")
def sealed_call(ctx: Ctx) -> None:
    headers = {SEALED_HEADER: "true", METER_HEADER: "gate-1/sealed/-"}
    chat(ctx, "agent.ana.resolve", headers, f"sealed-{secrets.token_hex(6)}")


@then("its span carries the sealed mark, and no run, case or episode")
def sealed_span(ctx: Ctx) -> None:
    found = _attrs(_model_span(ctx, "agent.ana.resolve"))
    assert found[SEALED_ATTRIBUTE] == "true"
    assert not {"habitat.run", "habitat.case", "habitat.episode"} & set(found)


@then("its trace is not the episode's")
def sealed_trace(ctx: Ctx) -> None:
    span = _model_span(ctx, "agent.ana.resolve")
    assert span.trace_id != trace_ids(RUN, EPISODE)[0]
    assert derive(span).sealed


@when(
    "the episode's calls are made and its open spans are written to a trace record with "
    "control's root span"
)
def whole_episode(ctx: Ctx) -> None:
    """The record here is the pure rule's input: the spans the collector stored for this
    episode, without sealed and outbound ones (the record pipeline's filter), and the root
    span control writes. The Postgres adapter's own tests hold the table."""
    chat(ctx, "customer.shop", _headers(), f"whole-{secrets.token_hex(6)}")
    chat(ctx, "agent.ana.resolve", _headers(), f"whole-{secrets.token_hex(6)}")
    params = {
        "name": "shop_look",
        "arguments": {"order": "o1"},
        "_meta": {SESSION_META: ctx.session},
    }
    rpc(ctx, "tools/call", params, _headers())
    marks = set(ctx.marks.values())

    def mine(span: Span) -> bool:
        found = _attrs(span)
        if "agentgateway.outbound.kind" in found or found.get("habitat.episode") != EPISODE:
            return False
        if found.get("habitat.session") == ctx.session:
            return found.get("mcp.method.name") == "tools/call"
        return any(mark in str(found.get("gen_ai.input.messages", "")) for mark in marks)

    deadline = time.monotonic() + WAIT
    spans: list[Span] = []
    while time.monotonic() < deadline and len(spans) < 3:
        spans = [s for s in ctx.stack.spans() if mine(s)]
        time.sleep(0.5)
    assert len(spans) == 3, [s.name for s in spans]
    now = datetime.now(UTC)
    root = root_span(
        run=RUN, case=CASE, episode=EPISODE, agent="ana", department="shop",
        started=now.replace(year=now.year - 1), ended=now,
    )  # fmt: skip
    ctx.record = (root, spans)


@then("every call of the episode is a child of the one root span, in one trace")
def one_trace(ctx: Ctx) -> None:
    root, spans = ctx.record
    assert root.parent_span_id is None
    assert {s.trace_id for s in spans} == {root.trace_id}
    assert {s.parent_span_id for s in spans} == {root.span_id}
    assert derive(root).call == "episode"


@then(
    "the episode's turns read in order: the customer's call, then the agent's answer and its "
    "tool call"
)
def reads_as_turns(ctx: Ctx) -> None:
    _, spans = ctx.record
    calls = [c for s in spans if (c := call_of(s, derive(s))) is not None]
    found = turns(calls)
    assert [(t.speaker, t.agent, [c.kind for c in t.calls]) for t in found] == [
        ("customer", None, ["model"]),
        ("agent", "ana", ["model", "tool"]),
    ]
