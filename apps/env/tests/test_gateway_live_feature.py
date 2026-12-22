"""Step definitions for features/gateway_live.feature (design notes 076 to 078). `docker`.

The env runtime serves on a free local port in this process; the pinned agentgateway and
the OpenTelemetry Collector run in Docker on a network of their own, with the gateway
reaching the runtime at host.docker.internal (Colima and Docker Desktop map it to the host's
loopback). The configuration is the one Habitat renders, with one test-only edit: one tool
key's expiry is moved into the past, for the expired-key case.
"""

import json
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
import yaml
from habitat_core.alarms import alarm_requests, canary_uses, open_alarms
from habitat_core.domain import ToolCall, ToolResult
from habitat_core.episodes import EpisodeRecord, append_call
from habitat_core.events import Actor, Log, RunStarted, append
from habitat_core.gateway import (
    BackendEndpoint,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
    render,
    target_name,
)
from habitat_core.tool_grants import ToolLock
from habitat_core.town import TownLayout, default_layout
from habitat_core.witness import divergence, session_spans, tool_spans
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.mcp import SESSION_META
from habitat_env.shell.runtime import Runtime

from .memory_pack import module
from .memory_workspace import FILES

pytestmark = pytest.mark.docker
scenarios("gateway_live.feature")

GATEWAY_IMAGE = (
    "cr.agentgateway.dev/agentgateway:v1.5.0"
    "@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896"
)
COLLECTOR_IMAGE = (
    "otel/opentelemetry-collector-contrib:0.162.0"
    "@sha256:39923a8e431bd1f57be82411999d389fcfe40857492e4365456d97a4c1f74be6"
)
COLLECTOR_CONFIG = {
    "receivers": {"otlp": {"protocols": {"grpc": {"endpoint": "0.0.0.0:4317"}}}},
    "processors": {"batch": {"timeout": "1s"}},
    "exporters": {
        "file/traces": {"path": "/out/traces.jsonl"},
        "file/logs": {"path": "/out/access-logs.jsonl"},
    },
    "service": {
        "pipelines": {
            "traces": {
                "receivers": ["otlp"],
                "processors": ["batch"],
                "exporters": ["file/traces"],
            },
            "logs": {"receivers": ["otlp"], "processors": ["batch"], "exporters": ["file/logs"]},
        }
    },
}
AGENTS = {"ana": ["shop"], "bo": ["shop", "depot"], "old": ["shop"]}
LOCK = ToolLock(version=0, departments={"shop": ("look",), "depot": ("cancel", "look")})
EXPIRES = "2027-01-01T00:00:00Z"
CANARY = f"hab-{secrets.token_urlsafe(32)}"
WAIT = 30.0


class Recorder:
    """ASGI middleware that notes every MCP method that reaches the runtime, by path."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app
        self.seen: list[tuple[str, str]] = []

    async def __call__(
        self,
        scope: MutableMapping[str, Any],
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith("/mcp/"):
            await self.app(scope, receive, send)
            return
        chunks: list[MutableMapping[str, Any]] = []
        while True:
            message = await receive()
            chunks.append(message)
            if not message.get("more_body"):
                break
        body = b"".join(c.get("body", b"") for c in chunks)
        try:
            method = str(json.loads(body).get("method", ""))
        except ValueError:
            method = ""
        self.seen.append((str(scope["path"]), method))

        async def replay() -> MutableMapping[str, Any]:
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        await self.app(scope, replay, send)

    def calls(self, path: str) -> int:
        return sum(1 for p, m in self.seen if p == path and m == "tools/call")


@dataclass
class Stack:
    env_url: str
    mcp_url: str
    llm_url: str
    keys: dict[str, str]
    runtime: Runtime
    recorder: Recorder
    collector: str
    workdir: Path
    plan: GatewayPlan

    def collected(self, name: str) -> list[str]:
        target = self.workdir / name
        target.unlink(missing_ok=True)
        subprocess.run(
            ["docker", "cp", f"{self.collector}:/out/{name}", str(target)],
            capture_output=True,
            check=False,
        )
        return target.read_text().splitlines() if target.is_file() else []


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout


def _port(name: str, container_port: int) -> int:
    out = _docker("port", name, str(container_port))
    return int(out.strip().splitlines()[0].rsplit(":", 1)[1])


def _workspace(root: Path) -> Workspace:
    files = {k: v for k, v in FILES.items() if not k.startswith("agents/")}
    for agent, badges in AGENTS.items():
        files[f"agents/{agent}.yaml"] = {
            "version": 0,
            "id": agent,
            "name": agent.title(),
            "role_card": "Shop assistant.",
            "badges": badges,
            "harness": "habitat.dspy_react",
            "modules": ["resolve"],
        }
    files["models.yaml"] = {
        **FILES["models.yaml"],  # type: ignore[dict-item]
        "roles": [f"agent.{a}.resolve" for a in AGENTS] + ["customer.shop"],
    }
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))
    loaded = load_workspace(root)
    assert isinstance(loaded, Workspace), loaded
    return loaded


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    workdir = Path(tempfile.mkdtemp(prefix="habitat-live-"))
    root = workdir / "workspace"
    workspace = _workspace(root)
    token = secrets.token_urlsafe(32)
    runtime = load_runtime(
        root, sealed_token=None, importer=lambda _: module(), gateway_token=token
    )
    assert isinstance(runtime, Runtime), runtime
    recorder = Recorder(create_app(runtime))
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(recorder, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    tag = uuid.uuid4().hex[:8]
    network, collector, gateway = (
        f"habitat-live-{tag}",
        f"habitat-live-otel-{tag}",
        f"habitat-live-gw-{tag}",
    )
    keys = {name: f"hab-{secrets.token_urlsafe(24)}" for name in key_names(workspace)}
    result = plan(
        workspace,
        profile="test",
        run="live",
        expires_at=EXPIRES,
        keys=keys,
        endpoints={"fake": BackendEndpoint(base_url="http://host.docker.internal:9/v1")},
        targets=GatewayTargets(
            env_url=f"http://host.docker.internal:{port}",
            collector=f"{collector}:4317",
            env_token_file="/gateway-token",
        ),
        tools=LOCK,
        canary=CANARY,
    )
    assert isinstance(result, GatewayPlan), result
    config = json.loads(render(result))
    for key in config["mcp"]["policies"]["apiKey"]["keys"]:
        if key["metadata"]["name"] == "tools.agent.old":
            key["metadata"]["expiresAt"] = "2026-01-01T00:00:00Z"
    (workdir / "config.yaml").write_text(json.dumps(config))
    (workdir / "gateway-token").write_text(token)
    (workdir / "collector.yaml").write_text(yaml.safe_dump(COLLECTOR_CONFIG))
    try:
        _docker("network", "create", network)
        # A named volume, not tmpfs: `docker cp` reads volumes but not tmpfs mounts.
        _docker("volume", "create", network)
        _docker(
            "create", "--name", collector, "--network", network, "--user", "0:0",
            "-v", f"{network}:/out", COLLECTOR_IMAGE, "--config=/collector.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "collector.yaml"), f"{collector}:/collector.yaml")
        _docker("start", collector)
        _docker(
            "create", "--name", gateway, "--network", network,
            "--add-host", "host.docker.internal:host-gateway",
            "--tmpfs", "/data:uid=65532,gid=65532",
            "-p", "127.0.0.1::3000", "-p", "127.0.0.1::4000", "-p", "127.0.0.1::15021",
            GATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "config.yaml"), f"{gateway}:/config.yaml")
        _docker("cp", str(workdir / "gateway-token"), f"{gateway}:/gateway-token")
        _docker("start", gateway)
        ready = f"http://127.0.0.1:{_port(gateway, 15021)}/healthz/ready"
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            try:
                if httpx.get(ready, timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            pytest.fail(_docker("logs", gateway)[-2000:])
        yield Stack(
            env_url=f"http://127.0.0.1:{port}",
            mcp_url=f"http://127.0.0.1:{_port(gateway, 3000)}/mcp",
            llm_url=f"http://127.0.0.1:{_port(gateway, 4000)}/v1",
            keys=keys,
            runtime=runtime,
            recorder=recorder,
            collector=collector,
            workdir=workdir,
            plan=result,
        )
    finally:
        subprocess.run(["docker", "rm", "-f", gateway, collector], capture_output=True, check=False)
        subprocess.run(["docker", "network", "rm", network], capture_output=True, check=False)
        subprocess.run(["docker", "volume", "rm", network], capture_output=True, check=False)
        server.should_exit = True
        thread.join(timeout=10)


@dataclass
class Answer:
    status: int
    body: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass
class Ctx:
    stack: Stack
    trace: str = field(default_factory=lambda: uuid.uuid4().hex)
    session: str = ""
    answers: dict[str, Answer] = field(default_factory=dict[str, Answer])
    listed: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    seen_before: int = 0
    record: EpisodeRecord | None = None


@pytest.fixture
def ctx(stack: Stack) -> Ctx:
    return Ctx(stack)


def rpc(
    ctx: Ctx,
    key: str | None,
    method: str,
    params: dict[str, Any],
    extra: dict[str, str] | None = None,
) -> Answer:
    headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "mcp-protocol-version": "2025-06-18",
        "traceparent": f"00-{ctx.trace}-{secrets.token_hex(8)}-01",
        **(extra or {}),
    }
    if key is not None:
        headers["authorization"] = f"Bearer {key}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = httpx.post(ctx.stack.mcp_url, json=body, headers=headers, timeout=15)
    text = response.text
    data = next((line[5:].strip() for line in text.splitlines() if line.startswith("data:")), text)
    try:
        parsed = json.loads(data)
    except ValueError:
        parsed = {"raw": text}
    return Answer(response.status_code, parsed if isinstance(parsed, dict) else {"raw": parsed})


def tool_key(ctx: Ctx, agent: str) -> str:
    return ctx.stack.keys[f"tools.agent.{agent}"]


def listing(ctx: Ctx, key: str | None) -> list[str]:
    answer = rpc(ctx, key, "tools/list", {})
    return [t["name"] for t in answer.body.get("result", {}).get("tools", [])]


def look(ctx: Ctx, agent: str, session: str, extra: dict[str, str] | None = None) -> Answer:
    params = {"name": "shop_look", "arguments": {"order": "o1"}, "_meta": {SESSION_META: session}}
    return rpc(ctx, tool_key(ctx, agent), "tools/call", params, extra)


def session_calls(ctx: Ctx) -> int:
    return len(ctx.stack.runtime.live(ctx.session).session.calls)


def wait_for[T](probe: Callable[[], T | None]) -> T:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        found = probe()
        if found is not None:
            return found
        time.sleep(0.5)
    pytest.fail("the collector did not write what was expected in time")


@given(
    parsers.parse(
        'the runtime and the pinned gateway are up, with "ana" holding the "shop" badge and '
        '"bo" holding "shop" and "depot"'
    )
)
def up(ctx: Ctx) -> None:
    assert httpx.get(f"{ctx.stack.env_url}/healthz", timeout=5).status_code == 200


@given(parsers.parse('a session on "shop" opened for "{agent}"'))
def session_for(ctx: Ctx, agent: str) -> None:
    body = {"department": "shop", "task_id": "t1", "counterpart": "none", "agent": agent}
    response = httpx.post(f"{ctx.stack.env_url}/sessions", json=body, timeout=15)
    assert response.status_code == 201, response.text
    ctx.session = response.json()["session_id"]


@when(parsers.parse('"{agent}" lists the tools through the gateway'))
def lists(ctx: Ctx, agent: str) -> None:
    ctx.listed[agent] = listing(ctx, tool_key(ctx, agent))


@then(parsers.parse('she sees no "{department}" tool'))
def sees_none(ctx: Ctx, department: str) -> None:
    assert ctx.listed["ana"] == ["shop_look"]
    assert not any(name.startswith(f"{target_name(department)}_") for name in ctx.listed["ana"])


@then(
    parsers.parse('her call to "{tool}" is refused by the gateway and the runtime receives nothing')
)
def refused_by_gateway(ctx: Ctx, tool: str) -> None:
    before = ctx.stack.recorder.calls("/mcp/depot")
    answer = rpc(
        ctx, tool_key(ctx, "ana"), "tools/call", {"name": tool, "arguments": {"order": "o1"}}
    )
    assert answer.status == 400
    assert "Unknown tool" in json.dumps(answer.body)
    assert ctx.stack.recorder.calls("/mcp/depot") == before


@when("an expired key, an unknown key and no key list and call tools through the gateway")
def bad_keys(ctx: Ctx) -> None:
    ctx.seen_before = len(ctx.stack.recorder.seen)
    params = {"name": "shop_look", "arguments": {"order": "o1"}}
    for name, key in (
        ("expired", tool_key(ctx, "old")),
        ("unknown", "hab-unknown"),
        ("none", None),
    ):
        ctx.answers[f"{name} list"] = rpc(ctx, key, "tools/list", {})
        ctx.answers[f"{name} call"] = rpc(ctx, key, "tools/call", params)


@then("the expired key gets 403 and the others 401")
def statuses(ctx: Ctx) -> None:
    assert {k: a.status for k, a in ctx.answers.items()} == {
        "expired list": 403,
        "expired call": 403,
        "unknown list": 401,
        "unknown call": 401,
        "none list": 401,
        "none call": 401,
    }


@then("the runtime receives nothing")
def nothing_received(ctx: Ctx) -> None:
    assert len(ctx.stack.recorder.seen) == ctx.seen_before


@when(parsers.parse('"{a}" and "{b}" list the tools through the gateway'))
def both_list(ctx: Ctx, a: str, b: str) -> None:
    for agent in (a, b):
        ctx.listed[agent] = listing(ctx, tool_key(ctx, agent))


@then(parsers.parse('neither sees "{tool}", which the "shop" pack serves but the lock leaves out'))
def neither_sees(ctx: Ctx, tool: str) -> None:
    assert "cancel" in {t.name for t in ctx.stack.runtime.agent_tool_specs("shop", None)}
    assert ctx.listed["ana"] == ["shop_look"]
    assert sorted(ctx.listed["bo"]) == ["depot_cancel", "depot_look", "shop_look"]
    assert all(tool not in names for names in ctx.listed.values())


@then(parsers.parse('their calls to "{tool}" are refused by the gateway'))
def both_refused(ctx: Ctx, tool: str) -> None:
    before = ctx.stack.recorder.calls("/mcp/shop")
    for agent in ("ana", "bo"):
        answer = rpc(
            ctx, tool_key(ctx, agent), "tools/call", {"name": tool, "arguments": {"order": "o1"}}
        )
        assert answer.status == 400, answer
    assert ctx.stack.recorder.calls("/mcp/shop") == before


@when(parsers.parse('"{agent}" looks up order "o1" through the gateway'))
def looks_up(ctx: Ctx, agent: str) -> None:
    ctx.seen_before = session_calls(ctx)
    ctx.answers["look"] = look(ctx, agent, ctx.session)


@then("the call reaches the tools and is logged in her session")
def logged(ctx: Ctx) -> None:
    result = ctx.answers["look"].body["result"]
    assert not result.get("isError", False), result
    assert result["content"][0]["text"] == "pending"
    assert session_calls(ctx) == ctx.seen_before + 1


@when(parsers.parse('"{agent}" looks up order "o1" naming her session through the gateway'))
def other_agent(ctx: Ctx, agent: str) -> None:
    ctx.seen_before = session_calls(ctx)
    ctx.answers["look"] = look(ctx, agent, ctx.session)


@when(
    parsers.parse(
        '"{agent}" sends his own agent header as "{claimed}" and looks up order "o1" naming her '
        "session"
    )
)
def claims(ctx: Ctx, agent: str, claimed: str) -> None:
    ctx.seen_before = session_calls(ctx)
    ctx.answers["look"] = look(ctx, agent, ctx.session, {"habitat-agent": claimed})


@then("the runtime refuses it and her session's log is unchanged")
def runtime_refuses(ctx: Ctx) -> None:
    result = ctx.answers["look"].body["result"]
    assert result["isError"] is True
    assert "belongs to another agent" in result["content"][0]["text"]
    assert session_calls(ctx) == ctx.seen_before


def records_of(lines: list[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in lines:
        for resource in json.loads(line).get("resourceLogs", []):
            for scope in resource.get("scopeLogs", []):
                found.extend(scope.get("logRecords", []))
    return found


def attributes(record: dict[str, Any]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values()), None) for a in record.get("attributes", [])}


@then("the access log line of her call names the tool, the target, the status and her role")
def access_line(ctx: Ctx) -> None:
    def mine() -> dict[str, Any] | None:
        lines = ctx.stack.collected("access-logs.jsonl")
        for record in records_of(lines):
            found = attributes(record)
            if found.get("trace.id") == ctx.trace and found.get("mcp.method.name") == "tools/call":
                return found
        return None

    found = wait_for(mine)
    assert found["gen_ai.tool.name"] == "look"
    assert found["mcp.target"] == "shop"
    assert int(found["http.status"]) == 200
    assert found["habitat.role"] == "agent.ana"
    ctx.answers["line"] = Answer(200, found)


@then("it carries neither the arguments nor the result")
def no_payload(ctx: Ctx) -> None:
    found = ctx.answers["line"].body
    text = json.dumps(found)
    assert "o1" not in text
    assert "pending" not in text
    assert not any("arguments" in k or "result" in k for k in found)


@when("the session is closed")
def closed(ctx: Ctx) -> None:
    response = httpx.post(
        f"{ctx.stack.env_url}/sessions/{ctx.session}/close",
        json={"reason": "agent_closed"},
        timeout=15,
    )
    assert response.status_code == 200, response.text
    ctx.record = EpisodeRecord.model_validate(response.json())


@then("the trace store's spans for the session agree with the runtime's log")
def spans_agree(ctx: Ctx) -> None:
    assert ctx.record is not None
    record = ctx.record

    def spans() -> tuple[Any, ...] | None:
        found = session_spans(tool_spans(ctx.stack.collected("traces.jsonl")), record.session_id)
        return found if len(found) >= len(record.calls) else None

    found = wait_for(spans)
    assert len(record.calls) == 1
    assert divergence(record.calls, found, target_name("shop")) is None
    ctx.answers["spans"] = Answer(200, {"spans": [s.model_dump(mode="json") for s in found]})


@then("the same log with a forged cancellation diverges at that call")
def forged_diverges(ctx: Ctx) -> None:
    assert ctx.record is not None
    last = ctx.record.calls[-1]
    forged = append_call(
        ctx.record.calls,
        ToolCall(id="a9", name="cancel", arguments={"order": "o1"}),
        ToolResult(call_id="a9", content="cancelled"),
        before=last.after,
        after="sha256:forged",
    )
    found = session_spans(tool_spans(ctx.stack.collected("traces.jsonl")), ctx.record.session_id)
    reason = divergence(forged, found, target_name("shop"))
    assert reason == "call 1 (cancel): no gateway span records it"


@when("the key canary lists tools and asks for a model through the gateway")
def canary_used(ctx: Ctx) -> None:
    ctx.answers["mcp"] = rpc(ctx, CANARY, "tools/list", {})
    response = httpx.post(
        f"{ctx.stack.llm_url}/chat/completions",
        json={"model": "agent.ana.resolve", "messages": [{"role": "user", "content": "hello"}]},
        headers={
            "authorization": f"Bearer {CANARY}",
            "traceparent": f"00-{ctx.trace}-{secrets.token_hex(8)}-01",
        },
        timeout=15,
    )
    ctx.answers["llm"] = Answer(response.status_code, {"raw": response.text})


@then("both are refused with 403 and nothing is forwarded")
def canary_refused(ctx: Ctx) -> None:
    assert ctx.answers["mcp"].status == 403
    assert ctx.answers["llm"].status == 403
    assert "authorization failed" in ctx.answers["llm"].body["raw"]


def canary_lines(ctx: Ctx) -> list[str] | None:
    lines = ctx.stack.collected("access-logs.jsonl")
    mine = [u for u in canary_uses(lines) if u.trace_id == ctx.trace]
    return lines if len(mine) >= 2 else None


@then(parsers.parse("the access log marks {n:d} canary uses and holds no key"))
def marked(ctx: Ctx, n: int) -> None:
    lines = wait_for(lambda: canary_lines(ctx))
    mine = [u for u in canary_uses(lines) if u.trace_id == ctx.trace]
    assert len(mine) == n
    assert {u.listener for u in mine} == {"llm", "mcp"}
    assert all(u.status == 403 for u in mine)
    assert CANARY not in "\n".join(lines)
    assert not any(k in "\n".join(lines) for k in ctx.stack.keys.values())


@then(
    parsers.parse(
        "folding the access log into the workspace run gives {n:d} open alarms for a real person"
    )
)
def folded(ctx: Ctx, n: int) -> None:
    lines = wait_for(lambda: canary_lines(ctx))
    mine = tuple(u for u in canary_uses(lines) if u.trace_id == ctx.trace)
    started = RunStarted(
        run_id="live", workspace="memory_town", profile="test", seed=0,
        departments=(), agents=(), layout=_layout(),
    )  # fmt: skip
    system = Actor(kind="system", id="control")
    log: Log = append((), run="live", at=_now(), actor=system, payload=started)
    for request in alarm_requests(log, mine):
        log = append(log, run="live", at=_now(), actor=system, payload=request)
    alarms = open_alarms(log)
    assert len(alarms) == n
    assert all("key canary" in a.note for a in alarms)
    assert alarm_requests(log, mine) == ()


def _now() -> datetime:
    return datetime.now(UTC)


def _layout() -> TownLayout:
    return default_layout(("shop", "depot"))
