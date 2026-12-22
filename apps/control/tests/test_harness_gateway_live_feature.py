"""Step definitions for features/harness_gateway_live.feature (design note 160, stage A:
B160.1 to B160.3, B160.13, B160.14; stage B: B160.20 to B160.24, B160.26, B160.29, B160.35).
`docker`.

The configuration is the one `habitat_control.shell.gateway.build_plan` builds for the
reference workspace, as `habitat gateway render` does, with the harness's servers named. The
pinned agentgateway and the collector run in Docker on a network of their own; the gateway
reaches this process's stand-in servers at host.docker.internal. Nothing here needs a
database: a stand-in lists the real servers' tool names (note 159 §4) and answers a call with
its own address. The env runtime's stand-in trusts the gateway's credential for the runtime
and the harness's stand-ins the harness's own, so a request that reached a stand-in with the
other side's credential would be noted as untrusted and answered 403.
"""

import contextlib
import json
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import product
from pathlib import Path
from typing import Any

import httpx
import mcp_types as types
import pytest
import uvicorn
import yaml
from habitat_core.gateway import (
    GATEWAY_HEADER,
    HARNESS_AGENTS,
    GatewayPlan,
    harness_key_name,
    may_call_harness,
    target_name,
)
from habitat_core.tool_grants import ToolLock
from habitat_sdk.workspace import load_workspace
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pytest_bdd import given, parsers, scenarios, then, when
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from habitat_control.shell import gateway as shell
from habitat_control.shell import lab_stack_harness as port

pytestmark = pytest.mark.docker
scenarios("harness_gateway_live.feature")

REPO = Path(__file__).resolve().parents[3]
WORKSPACE = REPO / "examples" / "commerce-demo"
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
                "receivers": ["otlp"], "processors": ["batch"], "exporters": ["file/traces"],
            },
            "logs": {"receivers": ["otlp"], "processors": ["batch"], "exporters": ["file/logs"]},
        }
    },
}  # fmt: skip
WAIT = 30.0
# The tools of the harness's servers by target (note 159 §4 and B159.57, B159.86), written
# out here and not read from the code under test.
READ_TOOLS = {
    "interactions": ("search", "get"),
    "traces": ("schema", "list", "get", "query"),
    "metrics": ("measure", "budget"),
}
TARGET_TOOLS: dict[str, tuple[str, ...]] = {
    **READ_TOOLS,
    "memory": ("read",),
    "memory-tracker": ("read", "remember", "edit", "index", "report"),
    "memory-lab": ("read",),
    "workshop": (
        "configuration", "optimise_instructions", "tune_harness", "write_plugin",
        "search_environment", "screen", "check",
    ),
    "lab": (
        "observe", "diagnose", "review", "plan", "implement", "trial", "run_loop",
        "continue_plan", "revise_strategy", "end_experiment_run", "stop", "state",
    ),
}  # fmt: skip
# Note 160 §2's table, written out: who is granted which targets, and control's three tools.
GRANTS: dict[str, tuple[str, ...]] = {
    "lab": ("interactions", "traces", "metrics", "memory-lab", "lab"),
    "diagnostic": ("interactions", "traces", "metrics", "memory"),
    "performance": ("interactions", "traces", "metrics", "memory", "workshop"),
    "tracker": ("interactions", "traces", "metrics", "memory-tracker"),
    "control": ("memory-tracker",),
}
CONTROL_TOOLS = ("edit", "index", "remember")
# Where each target is served: the stand-in server and its path.
SERVED = {
    "interactions": ("interactions", "/mcp"),
    "traces": ("traces", "/mcp"),
    "metrics": ("metrics", "/mcp"),
    "memory": ("memory", "/mcp"),
    "memory-tracker": ("memory", "/mcp/tracker"),
    "memory-lab": ("memory", "/mcp/lab"),
    "workshop": ("workshop", "/mcp/workshop"),
    "lab": ("lab", "/mcp/lab"),
}
HARNESS_STAND_INS = ("interactions", "traces", "metrics", "memory", "workshop", "lab")


def granted(agent: str) -> set[str]:
    """The tools an agent's key is granted, as the gateway lists them."""
    return {
        f"{target}_{tool}"
        for target in GRANTS[agent]
        for tool in TARGET_TOOLS[target]
        if agent != "control" or tool in CONTROL_TOOLS
    }


@dataclass
class Seen:
    """What reached the stand-in servers: every MCP request by server, path and method, with
    the tool it called and whether it carried the gateway's credential."""

    requests: list[tuple[str, str, str, str, bool]] = field(
        default_factory=list[tuple[str, str, str, str, bool]]
    )

    def calls(self) -> list[tuple[str, str, str]]:
        return [(s, p, tool) for s, p, method, tool, _ in self.requests if method == "tools/call"]


def stand_in(name: str, paths: dict[str, tuple[str, ...]], token: str, seen: Seen) -> Starlette:
    """A server that lists `paths`' tools, answers a call with its own name, path and tool,
    answers 403 without the gateway's credential, and notes every MCP request."""
    managers: dict[str, StreamableHTTPSessionManager] = {}

    def served(path: str, tools: tuple[str, ...]) -> StreamableHTTPSessionManager:
        async def list_tools(
            _ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
        ) -> types.ListToolsResult:
            return types.ListToolsResult(
                tools=[
                    types.Tool(
                        name=tool, description=f"The tool {tool}.",
                        input_schema={"type": "object", "properties": {}},
                    )
                    for tool in tools
                ]
            )  # fmt: skip

        async def call_tool(
            _ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
        ) -> types.CallToolResult:
            said = json.dumps({"server": name, "path": path, "tool": params.name})
            return types.CallToolResult(content=[types.TextContent(text=said)])

        server: Server[Any] = Server(
            f"stand-in-{name}", on_list_tools=list_tools, on_call_tool=call_tool
        )
        return StreamableHTTPSessionManager(
            app=server, json_response=True, stateless=True,
            security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )  # fmt: skip

    for path, tools in paths.items():
        managers[path] = served(path, tools)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for manager in managers.values():
                await stack.enter_async_context(manager.run())
            yield

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"name": name})

    app = Starlette(
        routes=[
            *(Route(path, endpoint=StreamableHTTPASGIApp(m)) for path, m in managers.items()),
            Route("/healthz", healthz),
        ],
        lifespan=lifespan,
    )

    async def noting(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith("/mcp"):
            await app(scope, receive, send)
            return
        chunks: list[Any] = []
        while True:
            message = await receive()
            chunks.append(message)
            if not message.get("more_body"):
                break
        try:
            body = json.loads(b"".join(c.get("body", b"") for c in chunks))
        except ValueError:
            body = {}
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        trusted = headers.get(GATEWAY_HEADER) == token
        seen.requests.append(
            (
                name, str(scope["path"]), str(body.get("method", "")),
                str((body.get("params") or {}).get("name", "")), trusted,
            )
        )  # fmt: skip
        if not trusted:
            await JSONResponse({"error": "the gateway alone"}, status_code=403)(
                scope, receive, send
            )
            return

        async def replay() -> Any:
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        await app(scope, replay, send)

    return noting  # type: ignore[return-value]


@dataclass
class Running:
    server: uvicorn.Server
    thread: threading.Thread
    port: int

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def run(app: Any) -> Running:
    found = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=found, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{found}/healthz", timeout=1).status_code == 200:
                return Running(server, thread, found)
        except httpx.HTTPError:
            time.sleep(0.1)
    pytest.fail("a stand-in server did not start")


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout


def _port(name: str, container_port: int) -> int:
    out = _docker("port", name, str(container_port))
    return int(out.strip().splitlines()[0].rsplit(":", 1)[1])


@dataclass
class Stack:
    mcp_url: str
    harness_url: str
    keys: dict[str, str]
    canary: str
    plan: GatewayPlan
    lock: ToolLock
    seen: Seen
    servers: dict[str, Running]
    collector: str
    workdir: Path
    department_agent: str
    department_tools: set[str]

    def collected(self, name: str) -> list[str]:
        target = self.workdir / name
        target.unlink(missing_ok=True)
        subprocess.run(
            ["docker", "cp", f"{self.collector}:/out/{name}", str(target)],
            capture_output=True, check=False,
        )  # fmt: skip
        return target.read_text().splitlines() if target.is_file() else []


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    workdir = Path(tempfile.mkdtemp(prefix="habitat-harness-live-"))
    workspace = load_workspace(WORKSPACE)
    assert not isinstance(workspace, tuple), workspace
    lock = shell.read_tool_lock(WORKSPACE, workspace)
    assert isinstance(lock, ToolLock), lock
    token = secrets.token_urlsafe(32)
    harness_token = secrets.token_urlsafe(32)
    canary = f"hab-{secrets.token_urlsafe(32)}"
    seen = Seen()
    servers = {
        "env": run(
            stand_in(
                "env", {f"/mcp/{d}": tools for d, tools in lock.departments.items()}, token, seen
            )
        ),
        **{
            name: run(stand_in(name, {"/mcp": tools}, harness_token, seen))
            for name, tools in READ_TOOLS.items()
        },
        "workshop": run(
            stand_in("workshop", {"/mcp/workshop": TARGET_TOOLS["workshop"]}, harness_token, seen)
        ),
        "lab": run(stand_in("lab", {"/mcp/lab": TARGET_TOOLS["lab"]}, harness_token, seen)),
        "memory": run(
            stand_in(
                "memory",
                {path: TARGET_TOOLS[t] for t, (s, path) in SERVED.items() if s == "memory"},
                harness_token, seen,
            )
        ),
    }  # fmt: skip
    tag = uuid.uuid4().hex[:8]
    network = f"habitat-harness-live-{tag}"
    collector, gateway = f"{network}-otel", f"{network}-gw"

    def host(name: str) -> str:
        return f"http://host.docker.internal:{servers[name].port}"

    keys = shell.generate_keys(workspace)
    environ = {
        "OLLAMA_BASE_URL": "http://host.docker.internal:9/v1",
        "HABITAT_ENV_URL": host("env"),
        "HABITAT_COLLECTOR": f"{collector}:4317",
        "HABITAT_GATEWAY_TOKEN_PATH": "/gateway-token",
        shell.HARNESS_TOKEN_ENV: "/harness-token",
        "HABITAT_ENVIRONMENT": "commerce-demo",
        shell.HARNESS_SERVERS_ENV: ",".join(f"{name}={host(name)}" for name in HARNESS_STAND_INS),
    }
    result = shell.build_plan(
        workspace, profile="local_fast", run="live", keys=keys, environ=environ,
        lifetime=timedelta(hours=1), now=datetime.now(UTC), tools=lock, canary=canary,
    )  # fmt: skip
    assert isinstance(result, GatewayPlan), result
    from habitat_core.gateway import render

    (workdir / "config.yaml").write_text(render(result))
    (workdir / "gateway-token").write_text(token)
    (workdir / "harness-token").write_text(harness_token)
    (workdir / "collector.yaml").write_text(yaml.safe_dump(COLLECTOR_CONFIG))
    agent = next(a for a in workspace.agents if a.badges)
    try:
        _docker("network", "create", network)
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
            "-p", "127.0.0.1::3000", "-p", "127.0.0.1::3001", "-p", "127.0.0.1::15021",
            GATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "config.yaml"), f"{gateway}:/config.yaml")
        _docker("cp", str(workdir / "gateway-token"), f"{gateway}:/gateway-token")
        _docker("cp", str(workdir / "harness-token"), f"{gateway}:/harness-token")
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
            mcp_url=f"http://127.0.0.1:{_port(gateway, 3000)}/mcp",
            harness_url=f"http://127.0.0.1:{_port(gateway, 3001)}/mcp",
            keys=keys, canary=canary, plan=result, lock=lock, seen=seen, servers=servers,
            collector=collector, workdir=workdir, department_agent=agent.id,
            department_tools={
                f"{target_name(d)}_{tool}"
                for d in agent.badges
                for tool in lock.departments.get(d, ())
            },
        )  # fmt: skip
    finally:
        subprocess.run(["docker", "rm", "-f", gateway, collector], capture_output=True, check=False)
        subprocess.run(["docker", "network", "rm", network], capture_output=True, check=False)
        subprocess.run(["docker", "volume", "rm", network], capture_output=True, check=False)
        for running in servers.values():
            running.stop()


@dataclass
class Answer:
    status: int
    body: dict[str, Any] = field(default_factory=dict[str, Any])

    @property
    def refused(self) -> bool:
        """Refused by the gateway: no result, whatever the status."""
        return "result" not in self.body

    @property
    def text(self) -> str:
        content = self.body.get("result", {}).get("content", [])
        return content[0]["text"] if content else ""


@dataclass
class Ctx:
    stack: Stack
    trace: str = field(default_factory=lambda: uuid.uuid4().hex)
    listed: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    answers: dict[str, Answer] = field(default_factory=dict[str, Answer])
    before: int = 0
    requests_before: int = 0


@pytest.fixture
def ctx(stack: Stack) -> Ctx:
    return Ctx(stack)


def rpc(
    ctx: Ctx, key: str | None, method: str, params: dict[str, Any], *, url: str | None = None
) -> Answer:
    """One request with `key`. Without `url`, at the listener the key belongs to: a harness
    key's at the harness's, any other's at the departments'."""
    harness = {ctx.stack.keys[harness_key_name(agent)] for agent in HARNESS_AGENTS}
    at = url or (ctx.stack.harness_url if key in harness else ctx.stack.mcp_url)
    headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "mcp-protocol-version": "2025-06-18",
        "traceparent": f"00-{ctx.trace}-{secrets.token_hex(8)}-01",
    }
    if key is not None:
        headers["authorization"] = f"Bearer {key}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = httpx.post(at, json=body, headers=headers, timeout=30)
    text = response.text
    data = next((line[5:].strip() for line in text.splitlines() if line.startswith("data:")), text)
    try:
        parsed = json.loads(data)
    except ValueError:
        parsed = {"raw": text}
    return Answer(response.status_code, parsed if isinstance(parsed, dict) else {"raw": parsed})


def harness_key(ctx: Ctx, agent: str) -> str:
    return ctx.stack.keys[harness_key_name(agent)]


def listing(ctx: Ctx, key: str | None) -> list[str]:
    answer = rpc(ctx, key, "tools/list", {})
    assert answer.status == 200, answer
    return [t["name"] for t in answer.body["result"]["tools"]]


def call(ctx: Ctx, key: str | None, tool: str, *, url: str | None = None) -> Answer:
    return rpc(ctx, key, "tools/call", {"name": tool, "arguments": {}}, url=url)


def department_tool(ctx: Ctx) -> str:
    return sorted(ctx.stack.department_tools)[0]


def mark(ctx: Ctx) -> None:
    ctx.before = len(ctx.stack.seen.calls())
    ctx.requests_before = len(ctx.stack.seen.requests)


def all_trusted_since(ctx: Ctx) -> None:
    """Every request that reached a server since the mark carried the gateway's credential."""
    since = ctx.stack.seen.requests[ctx.requests_before :]
    assert since
    assert all(trusted for *_, trusted in since)


def no_call_since(ctx: Ctx) -> None:
    assert ctx.stack.seen.calls()[ctx.before :] == []


def assert_refused(answers: dict[str, Answer]) -> None:
    """Refused by the harness's listener. A tool of one of its targets that no rule grants the
    key is 400, "Unknown tool"; a name whose target the listener does not hold (a
    department's) is 500, "unknown service". Neither reaches a server."""
    assert answers
    for named, answer in answers.items():
        tool = named.rsplit(": ", 1)[-1]
        mine = tool.startswith(tuple(f"{target}_" for target in TARGET_TOOLS))
        assert answer.refused, (named, answer)
        assert answer.status == (400 if mine else 500), (named, answer)
        said = "Unknown tool" if mine else "unknown service"
        assert said in json.dumps(answer.body), (named, answer)


@given("the pinned gateway is up in front of the departments and the harness's servers")
def up(ctx: Ctx) -> None:
    assert ctx.stack.plan.harness_keys
    assert ctx.stack.department_tools
    # Every stand-in refuses a caller that is not the gateway, as the real servers do.
    for name, running in ctx.stack.servers.items():
        path = {
            "env": f"/mcp/{ctx.stack.plan.departments[0]}",
            "workshop": "/mcp/workshop",
            "lab": "/mcp/lab",
        }.get(name, "/mcp")
        direct = httpx.post(
            f"http://127.0.0.1:{running.port}{path}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"accept": "application/json, text/event-stream"},
            timeout=10,
        )
        assert direct.status_code == 403, (name, direct.text)


# --- B160.1 --------------------------------------------------------------------------------------


@when("each agent of the harness lists the tools with its key")
def each_lists(ctx: Ctx) -> None:
    for agent in ("lab", "diagnostic", "performance", "tracker"):
        ctx.listed[agent] = listing(ctx, harness_key(ctx, agent))


@then("each is given exactly the tools of its role's targets, prefixed with the target")
def exactly_granted(ctx: Ctx) -> None:
    for agent, listed in ctx.listed.items():
        assert len(listed) == len(set(listed))
        assert set(listed) == granted(agent), agent
    assert set(ctx.listed["lab"]) != set(ctx.listed["tracker"])


@then(
    parsers.parse(
        'the diagnostic agent\'s key lists no "{a}", "{b}", "{c}" or "{d}" tool and no '
        "department's tool"
    )
)
def diagnostic_lists_none(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    listed = ctx.listed["diagnostic"]
    assert listed
    assert not any(name.startswith(f"{prefix}_") for name in listed for prefix in (a, b, c, d))
    departments = {f"{target_name(dep)}_" for dep in ctx.stack.plan.departments}
    assert not any(name.startswith(tuple(departments)) for name in listed)
    assert "memory_read" in listed


@then(
    parsers.parse(
        'the performance agent is given the workshop\'s seven tools as "workshop_<tool>" and no '
        "other agent one"
    )
)
def workshop_listed(ctx: Ctx) -> None:
    wanted = {f"workshop_{tool}" for tool in TARGET_TOOLS["workshop"]}
    assert len(wanted) == 7
    assert wanted <= set(ctx.listed["performance"])
    for agent in ("lab", "diagnostic", "tracker"):
        assert not any(name.startswith("workshop_") for name in ctx.listed[agent]), agent
    control = listing(ctx, harness_key(ctx, "control"))
    assert control
    assert not any(name.startswith("workshop_") for name in control)


@when(parsers.parse('the performance agent\'s key calls "{tool}"'))
def performance_calls(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    ctx.answers = {tool: call(ctx, harness_key(ctx, "performance"), tool)}


@then("the call is answered by the workshop's address, which was given the harness's credential")
def workshop_answered(ctx: Ctx) -> None:
    (answer,) = ctx.answers.values()
    assert not answer.refused, answer
    assert json.loads(answer.text) == {
        "server": "workshop", "path": "/mcp/workshop", "tool": "configuration",
    }  # fmt: skip
    assert ctx.stack.seen.calls()[ctx.before :] == [("workshop", "/mcp/workshop", "configuration")]
    all_trusted_since(ctx)


@when(
    parsers.parse(
        "the diagnostic, the tracker, the lab agent's and control's keys call \"{tool}\"",
    )
)
def others_call_workshop(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    ctx.answers = {
        f"{agent}: {tool}": call(ctx, harness_key(ctx, agent), tool)
        for agent in ("diagnostic", "tracker", "lab", "control")
    }
    assert len(ctx.answers) == 4


@then(
    parsers.parse(
        'the lab agent is given the lab server\'s twelve tools as "lab_<tool>" and no other '
        "agent one"
    )
)
def lab_listed(ctx: Ctx) -> None:
    """B160.52: the moves' tools, for the lab agent's key alone. `memory-lab_read` is the
    lab agent's bank and no tool of this target."""
    wanted = {f"lab_{tool}" for tool in TARGET_TOOLS["lab"]}
    assert len(wanted) == 12
    assert wanted <= set(ctx.listed["lab"])
    for agent in ("performance", "diagnostic", "tracker"):
        assert not any(name.startswith("lab_") for name in ctx.listed[agent]), agent
    control = listing(ctx, harness_key(ctx, "control"))
    assert control
    assert not any(name.startswith("lab_") for name in control)


@when(parsers.parse('the lab agent\'s key calls "{tool}"'))
def lab_calls(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    ctx.answers = {tool: call(ctx, harness_key(ctx, "lab"), tool)}


@then("the call is answered by the lab server's address, which was given the harness's credential")
def lab_answered(ctx: Ctx) -> None:
    (answer,) = ctx.answers.values()
    assert not answer.refused, answer
    assert json.loads(answer.text) == {"server": "lab", "path": "/mcp/lab", "tool": "state"}
    assert ctx.stack.seen.calls()[ctx.before :] == [("lab", "/mcp/lab", "state")]
    all_trusted_since(ctx)


@when(
    parsers.parse(
        "the diagnostic, the tracker, the performance agent's and control's keys call \"{tool}\"",
    )
)
def others_call_lab(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    ctx.answers = {
        f"{agent}: {tool}": call(ctx, harness_key(ctx, agent), tool)
        for agent in ("diagnostic", "tracker", "performance", "control")
    }
    assert len(ctx.answers) == 4


@when(parsers.parse('the diagnostic agent\'s key calls "{tool}"'))
def diagnostic_calls(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    ctx.answers = {tool: call(ctx, harness_key(ctx, "diagnostic"), tool)}


@then("the call is answered by the interactions server, which was given the gateway's credential")
def answered(ctx: Ctx) -> None:
    (answer,) = ctx.answers.values()
    assert not answer.refused, answer
    assert json.loads(answer.text) == {"server": "interactions", "path": "/mcp", "tool": "search"}
    assert ctx.stack.seen.calls()[ctx.before :] == [("interactions", "/mcp", "search")]
    all_trusted_since(ctx)


@when(
    parsers.parse(
        'the diagnostic agent\'s key calls "{a}", "{b}", "{c}" and a department\'s tool',
    )
)
def diagnostic_calls_outside(ctx: Ctx, a: str, b: str, c: str) -> None:
    mark(ctx)
    key = harness_key(ctx, "diagnostic")
    ctx.answers = {tool: call(ctx, key, tool) for tool in (a, b, c, department_tool(ctx))}
    assert len(ctx.answers) == 4


@then("each is refused by the gateway and no server receives a call")
def each_refused(ctx: Ctx) -> None:
    assert_refused(ctx.answers)
    no_call_since(ctx)


@then(
    "every call the table of note 160 does not grant is refused by the gateway, and every "
    "call it grants is answered"
)
def whole_table(ctx: Ctx) -> None:
    every = [(target, tool) for target, tools in TARGET_TOOLS.items() for tool in tools]
    for agent, (target, tool) in product(HARNESS_AGENTS, every):
        mark(ctx)
        answer = call(ctx, harness_key(ctx, agent), f"{target}_{tool}")
        allowed = f"{target}_{tool}" in granted(agent)
        # The Python check, the table written out above and the pinned gateway agree.
        assert may_call_harness(f"harness.{agent}", target, tool) is allowed, (agent, target, tool)
        if allowed:
            server, path = SERVED[target]
            assert not answer.refused, (agent, target, tool, answer)
            assert json.loads(answer.text) == {"server": server, "path": path, "tool": tool}
            assert ctx.stack.seen.calls()[ctx.before :] == [(server, path, tool)]
        else:
            assert_refused({f"{agent}: {target}_{tool}": answer})
            no_call_since(ctx)


# --- B160.2 --------------------------------------------------------------------------------------


def department_key(ctx: Ctx) -> str:
    return ctx.stack.keys[f"tools.agent.{ctx.stack.department_agent}"]


@when("a department agent lists the tools with its tool key")
def department_lists(ctx: Ctx) -> None:
    ctx.listed["department"] = listing(ctx, department_key(ctx))


@then("it is given its departments' tools and no tool of a harness target")
def department_listed(ctx: Ctx) -> None:
    listed = set(ctx.listed["department"])
    # Habitat's own `hand_over` is granted beside each department's locked tools (note 133);
    # the stand-in serves the locked tools alone.
    assert listed == ctx.stack.department_tools
    assert not any(name.startswith(tuple(f"{t}_" for t in TARGET_TOOLS)) for name in listed)


@when(parsers.parse('it calls "{a}", "{b}" and "{c}"'))
def department_calls(ctx: Ctx, a: str, b: str, c: str) -> None:
    mark(ctx)
    allowed = call(ctx, department_key(ctx), department_tool(ctx))
    assert not allowed.refused, allowed
    mark(ctx)
    ctx.answers = {tool: call(ctx, department_key(ctx), tool) for tool in (a, b, c)}


@then(
    "each is refused by the departments' listener, which knows no such target, and no server "
    "receives a call"
)
def no_such_target(ctx: Ctx) -> None:
    """The departments' listener holds no harness target, so a harness tool's name is no tool
    of a rule it could deny: the pinned gateway answers 500, "unknown service", and asks no
    server (note 160, "How stage B is built", decision 1)."""
    assert len(ctx.answers) == 3
    for tool, answer in ctx.answers.items():
        assert answer.refused, (tool, answer)
        assert answer.status == 500, (tool, answer)
        assert "unknown service" in json.dumps(answer.body), (tool, answer)
    no_call_since(ctx)


def both(ctx: Ctx, name: str, key: str, tool: str, url: str) -> None:
    ctx.answers[f"{name} list"] = rpc(ctx, key, "tools/list", {}, url=url)
    ctx.answers[f"{name} call {tool}"] = call(ctx, key, tool, url=url)


@when(
    parsers.parse(
        'a department agent\'s key and a model key list the tools and call "{tool}" at the '
        "harness's listener"
    )
)
def strangers_at_the_harness(ctx: Ctx, tool: str) -> None:
    # The same key is answered where it belongs, so a 401 here is the listener's.
    assert listing(ctx, department_key(ctx))
    mark(ctx)
    role = sorted(ctx.stack.plan.model_keys, key=lambda k: k.name)[0].name
    both(ctx, "department", department_key(ctx), tool, ctx.stack.harness_url)
    both(ctx, "model", ctx.stack.keys[role], tool, ctx.stack.harness_url)
    both(ctx, "model at the departments'", ctx.stack.keys[role], tool, ctx.stack.mcp_url)
    assert len(ctx.answers) == 6


@when(
    parsers.parse('the key canary lists the tools and calls "{tool}" at both listeners'),
)
def canary_at_both(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    both(ctx, "harness", ctx.stack.canary, tool, ctx.stack.harness_url)
    both(ctx, "departments", ctx.stack.canary, department_tool(ctx), ctx.stack.mcp_url)
    assert len(ctx.answers) == 4


@when(
    parsers.parse(
        'each harness key lists the tools and calls "{tool}" and a department\'s tool at the '
        "departments' listener"
    )
)
def harness_at_the_departments(ctx: Ctx, tool: str) -> None:
    assert listing(ctx, harness_key(ctx, "diagnostic"))
    mark(ctx)
    for agent in HARNESS_AGENTS:
        both(ctx, agent, harness_key(ctx, agent), tool, ctx.stack.mcp_url)
        both(ctx, agent, harness_key(ctx, agent), department_tool(ctx), ctx.stack.mcp_url)
    assert len(ctx.answers) == 15


@then(parsers.parse("each is answered {status:d}"))
def each_status(ctx: Ctx, status: int) -> None:
    assert ctx.answers
    assert {answer.status for answer in ctx.answers.values()} == {status}, ctx.answers
    assert all(answer.refused for answer in ctx.answers.values())


@when(
    parsers.parse(
        "the diagnostic agent's key lists the tools at the harness's listener's path \"{path}\""
    )
)
def another_path(ctx: Ctx, path: str) -> None:
    assert listing(ctx, harness_key(ctx, "diagnostic"))
    mark(ctx)
    url = ctx.stack.harness_url.removesuffix("/mcp") + path
    ctx.answers = {path: rpc(ctx, harness_key(ctx, "diagnostic"), "tools/list", {}, url=url)}


@then(parsers.parse("the answer is {status:d}"))
def the_answer(ctx: Ctx, status: int) -> None:
    (answer,) = ctx.answers.values()
    assert answer.status == status, answer
    assert answer.refused


@when(
    parsers.parse(
        'a department agent calls its tool and the diagnostic agent\'s key calls "{tool}"',
    )
)
def one_call_each(ctx: Ctx, tool: str) -> None:
    mark(ctx)
    assert not call(ctx, department_key(ctx), department_tool(ctx)).refused
    assert not call(ctx, harness_key(ctx, "diagnostic"), tool).refused


@then(
    "the env runtime's stand-in was sent the env runtime's credential and the interactions "
    "server the harness's"
)
def own_credentials(ctx: Ctx) -> None:
    """A stand-in notes a request as trusted when it carried the credential that stand-in
    was started with: the env runtime's the gateway's, a harness server's the harness's."""
    since = ctx.stack.seen.requests[ctx.requests_before :]
    assert {server for server, *_ in since} == {"env", "interactions"}
    assert all(trusted for *_, trusted in since)


@then("neither was sent the other's")
def never_the_other(ctx: Ctx) -> None:
    rendered = json.loads((ctx.stack.workdir / "config.yaml").read_text())
    (route,) = rendered["routes"]
    harness = json.dumps(route)
    assert "/harness-token" in harness
    assert "/gateway-token" not in harness
    departments = json.dumps(rendered["mcp"])
    assert "/gateway-token" in departments
    assert "/harness-token" not in departments
    assert (ctx.stack.workdir / "gateway-token").read_text() != (
        ctx.stack.workdir / "harness-token"
    ).read_text()


@then("no server receives a call")
def nothing_received(ctx: Ctx) -> None:
    assert ctx.stack.seen.requests[ctx.requests_before :] == []


# --- B160.3, B160.13 -----------------------------------------------------------------------------


@when("control lists the tools with its key")
def control_lists(ctx: Ctx) -> None:
    ctx.listed["control"] = listing(ctx, harness_key(ctx, "control"))


@then(parsers.parse('it is given "{a}", "{b}" and "{c}" and no other'))
def control_listed(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert sorted(ctx.listed["control"]) == sorted((a, b, c))


@when(parsers.parse('control\'s key calls "{a}", "{b}", "{c}", "{d}" and "{e}"'))
def control_calls(ctx: Ctx, a: str, b: str, c: str, d: str, e: str) -> None:
    key = harness_key(ctx, "control")
    for tool in ("memory-tracker_edit", "memory-tracker_index", "memory-tracker_remember"):
        allowed = call(ctx, key, tool)
        assert not allowed.refused, (tool, allowed)
    mark(ctx)
    ctx.answers = {tool: call(ctx, key, tool) for tool in (a, b, c, d, e)}


@when("control calls the memory server's index as a loop does")
def control_index(ctx: Ctx) -> None:
    mark(ctx)
    at = port.control_memory(
        {port.HARNESS_SERVERS_ENV: "named", port.GATEWAY_MCP_ENV: ctx.stack.harness_url},
        ctx.stack.keys,
    )
    found = port.mcp_index(at.url, 1, 2, key=at.key, prefix=at.prefix)
    assert found == {"server": "memory", "path": "/mcp/tracker", "tool": "index"}


@then(
    parsers.parse(
        "the memory server's writing address received one call of \"{tool}\" with the gateway's "
        "credential"
    )
)
def index_received(ctx: Ctx, tool: str) -> None:
    assert ctx.stack.seen.calls()[ctx.before :] == [("memory", "/mcp/tracker", tool)]
    all_trusted_since(ctx)


# --- B160.14 -------------------------------------------------------------------------------------


def wait_for[T](probe: Callable[[], T | None]) -> T:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        found = probe()
        if found is not None:
            return found
        time.sleep(0.5)
    pytest.fail("the collector did not write what was expected in time")


def attributes(record: dict[str, Any]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values()), None) for a in record.get("attributes", [])}


def spans_of(lines: list[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in lines:
        for resource in json.loads(line).get("resourceSpans", []):
            for scope in resource.get("scopeSpans", []):
                found.extend(scope.get("spans", []))
    return found


def logs_of(lines: list[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in lines:
        for resource in json.loads(line).get("resourceLogs", []):
            for scope in resource.get("scopeLogs", []):
                found.extend(scope.get("logRecords", []))
    return found


@when(parsers.parse('the tracker agent\'s key calls "{tool}"'))
def tracker_calls(ctx: Ctx, tool: str) -> None:
    answer = rpc(
        ctx, harness_key(ctx, "tracker"), "tools/call",
        {"name": tool, "arguments": {"bank": "agent", "entry": "e1", "content": "a-marked-text"}},
    )  # fmt: skip
    assert not answer.refused, answer


@then(
    parsers.parse(
        'the gateway\'s span of the call names the role "{role}", the target "{target}", the '
        'tool "{tool}" and the environment "{environment}"'
    )
)
def span_names(ctx: Ctx, role: str, target: str, tool: str, environment: str) -> None:
    def mine() -> dict[str, Any] | None:
        for span in spans_of(ctx.stack.collected("traces.jsonl")):
            found = attributes(span)
            if span.get("traceId") == ctx.trace and found.get("gen_ai.tool.name") == tool:
                return found
        return None

    found = wait_for(mine)
    assert found["habitat.role"] == role
    assert found["mcp.target"] == target
    assert found["gen_ai.tool.name"] == tool
    assert found["habitat.environment"] == environment
    assert "a-marked-text" in str(found["gen_ai.tool.call.arguments"])


@then(
    "the access log line of the call names the role, the target and the tool and holds no argument"
)
def access_line(ctx: Ctx) -> None:
    def mine() -> dict[str, Any] | None:
        for record in logs_of(ctx.stack.collected("access-logs.jsonl")):
            found = attributes(record)
            if found.get("trace.id") == ctx.trace and found.get("mcp.method.name") == "tools/call":
                return found
        return None

    found = wait_for(mine)
    assert found["habitat.role"] == "harness.tracker"
    assert found["mcp.target"] == "memory-tracker"
    assert found["gen_ai.tool.name"] == "remember"
    assert "a-marked-text" not in json.dumps(found)
    lines = "\n".join(ctx.stack.collected("access-logs.jsonl"))
    assert not any(key in lines for key in ctx.stack.keys.values())


# --- A server that is down ------------------------------------------------------------------------


@when("the metrics server stops answering")
def metrics_down(ctx: Ctx) -> None:
    """The last scenario of the feature: the stack is the module's, and the server stays down."""
    ctx.stack.servers["metrics"].stop()
    mark(ctx)


@then("a department agent's listing is answered with its departments' tools, as before")
def department_listing_answered(ctx: Ctx) -> None:
    """B160.20: the departments' listener holds no target of the harness, so it asks none."""
    assert set(listing(ctx, department_key(ctx))) == ctx.stack.department_tools


@then("no server of the harness received a request from the departments' listener")
def harness_not_asked(ctx: Ctx) -> None:
    since = ctx.stack.seen.requests[ctx.requests_before :]
    assert since
    assert {server for server, *_ in since} == {"env"}


@then("a listing is answered with an error for the diagnostic agent, never with a shorter list")
def listing_fails(ctx: Ctx) -> None:
    """The pinned gateway asks every target of a listener for its tools before it filters by
    the caller's rules, and its `failureMode` is the default, `failClosed`: one target of the
    harness that does not answer fails the listing for every agent of the harness (B160.23)."""
    answer = rpc(ctx, harness_key(ctx, "diagnostic"), "tools/list", {})
    assert answer.status == 500, answer
    assert answer.refused
    assert "tools" not in answer.body.get("result", {})


@then("a department agent's call of its tool is still answered")
def department_call_answered(ctx: Ctx) -> None:
    assert not call(ctx, department_key(ctx), department_tool(ctx)).refused


@then(parsers.parse('the diagnostic agent\'s call of "{tool}" is still answered'))
def diagnostic_call_answered(ctx: Ctx, tool: str) -> None:
    assert not call(ctx, harness_key(ctx, "diagnostic"), tool).refused


@then(parsers.parse('its call of "{tool}" is answered with an error'))
def down_call(ctx: Ctx, tool: str) -> None:
    answer = call(ctx, harness_key(ctx, "diagnostic"), tool)
    assert answer.refused, answer
    assert answer.status >= 500, answer
