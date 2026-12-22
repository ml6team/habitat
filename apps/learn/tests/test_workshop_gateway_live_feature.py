"""Step definitions for features/workshop_gateway_live.feature (design note 160, stage B: the
workshop behind the pinned gateway). `docker`.

The learn service's application runs in this process on a port of the host, started with a
credential; the pinned agentgateway runs in Docker and reaches it at host.docker.internal. The
gateway's configuration is written here in the shape `habitat_core.gateway` renders for the
harness's listener (a gateway, one route, an MCP backend), with the workshop's own target and
rule from that module's table and two keys: the performance agent's and the diagnostic
agent's.
"""

import hashlib
import json
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from habitat_core.gateway import (
    GATEWAY_HEADER,
    HARNESS_GATEWAY,
    HARNESS_PORT,
    HARNESS_TARGETS,
    MCP_PATH,
    harness_role,
    harness_rule,
)
from habitat_core.harness_asks import ImplementAnswer, ServerAddress
from habitat_core.harness_records import AgentCaps
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.performance import configuration
from habitat_learn.shell.benches import TOOLS, Benches
from habitat_learn.shell.performance import run_implement

from .harness_agents import REFLECT, RUNNER, Agents, bench, implement_ask
from .test_performance_feature import REWRITE, SUMMARY
from .test_workshop_server_feature import READS_AND_SUBMITS, learner_through

pytestmark = pytest.mark.docker
scenarios("workshop_gateway_live.feature")

GATEWAY_IMAGE = (
    "cr.agentgateway.dev/agentgateway:v1.5.0"
    "@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896"
)
WAIT = 30.0
HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2025-06-18",
}


@dataclass
class Stack:
    url: str
    direct: str
    keys: dict[str, str]
    benches: Benches
    # Every MCP request the service received: its method, the tool, the bench it named and
    # whether it carried the harness's credential.
    seen: list[tuple[str, str, object, bool]] = field(
        default_factory=lambda: list[tuple[str, str, object, bool]]()
    )


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout


def noting(app: Any, token: str, seen: list[tuple[str, str, object, bool]]) -> Any:
    """The application, noting each MCP request before it is answered."""

    async def noted(scope: Any, receive: Any, send: Any) -> None:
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
        params = body.get("params") or {}
        seen.append(
            (
                str(body.get("method", "")),
                str(params.get("name", "")),
                (params.get("arguments") or {}).get("bench"),
                headers.get(GATEWAY_HEADER) == token,
            )
        )

        async def replay() -> Any:
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        await app(scope, replay, send)

    return noted


def config(keys: dict[str, str], port: int) -> dict[str, Any]:
    (workshop,) = [target for target in HARNESS_TARGETS if target.name == "workshop"]
    entries = [
        {
            "keyHash": "sha256:" + hashlib.sha256(key.encode()).hexdigest(),
            "metadata": {"name": agent, "role": harness_role(agent), "badges": ","},
        }
        for agent, key in keys.items()
    ]
    return {
        "config": {"adminAddr": "127.0.0.1:15000", "readinessAddr": "0.0.0.0:15021"},
        "gateways": {HARNESS_GATEWAY: {"port": HARNESS_PORT}},
        "routes": [
            {
                "gateways": HARNESS_GATEWAY,
                "name": HARNESS_GATEWAY,
                "matches": [{"path": {"exact": MCP_PATH}}],
                "policies": {
                    "apiKey": {
                        "mode": "strict",
                        "location": {"header": {"name": "authorization", "prefix": "Bearer "}},
                        "keys": entries,
                    },
                    "mcpAuthorization": {"rules": [{"allow": harness_rule(workshop)}]},
                },
                "backends": [
                    {
                        "mcp": {
                            "statefulMode": "stateless",
                            "prefixMode": "always",
                            "targets": [
                                {
                                    "name": workshop.name,
                                    "mcp": {
                                        "host": f"http://host.docker.internal:{port}{workshop.path}"
                                    },
                                    "policies": {
                                        "backendAuth": {
                                            "key": {
                                                "value": {"file": "/harness-token"},
                                                "location": {"header": {"name": GATEWAY_HEADER}},
                                            }
                                        }
                                    },
                                }
                            ],
                        }
                    }
                ],
            }
        ],
    }


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    workdir = Path(tempfile.mkdtemp(prefix="habitat-workshop-live-"))
    token = secrets.token_urlsafe(32)
    keys = {agent: f"hab-{secrets.token_urlsafe(32)}" for agent in ("performance", "diagnostic")}
    benches = Benches()
    seen: list[tuple[str, str, object, bool]] = []
    port = _free_port()
    app = noting(create_app(benches=benches, token=token), token, seen)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    gateway = f"habitat-workshop-live-{uuid.uuid4().hex[:8]}"
    (workdir / "config.yaml").write_text(json.dumps(config(keys, port)))
    (workdir / "harness-token").write_text(token)
    try:
        _docker(
            "create", "--name", gateway, "--add-host", "host.docker.internal:host-gateway",
            "-p", f"127.0.0.1::{HARNESS_PORT}", "-p", "127.0.0.1::15021",
            GATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        _docker("cp", str(workdir / "config.yaml"), f"{gateway}:/config.yaml")
        _docker("cp", str(workdir / "harness-token"), f"{gateway}:/harness-token")
        _docker("start", gateway)

        def published(container_port: int) -> int:
            out = _docker("port", gateway, str(container_port))
            return int(out.strip().splitlines()[0].rsplit(":", 1)[1])

        ready = f"http://127.0.0.1:{published(15021)}/healthz/ready"
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            try:
                up = httpx.get(ready, timeout=1).status_code == 200
                if up and httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        else:
            pytest.fail(_docker("logs", gateway)[-2000:])
        yield Stack(
            url=f"http://127.0.0.1:{published(HARNESS_PORT)}{MCP_PATH}",
            direct=f"http://127.0.0.1:{port}/mcp/workshop",
            keys=keys,
            benches=benches,
            seen=seen,
        )
    finally:
        subprocess.run(["docker", "rm", "-f", gateway], capture_output=True, check=False)
        server.should_exit = True
        thread.join(timeout=10)


@dataclass
class Ctx(Agents):
    stack: Stack | None = None
    answers: list[httpx.Response] = field(default_factory=lambda: list[httpx.Response]())
    change: ImplementAnswer | None = None
    before: int = 0
    open_while_running: list[tuple[str, ...]] = field(
        default_factory=lambda: list[tuple[str, ...]]()
    )

    def build(self, endpoint: Any) -> Any:
        assert self.stack is not None
        self.open_while_running.append(self.stack.benches.open_ids())
        return super().build(endpoint)


@pytest.fixture
def ctx(stack: Stack) -> Ctx:
    return Ctx(stack=stack, before=len(stack.seen))


def the(ctx: Ctx) -> Stack:
    assert ctx.stack is not None
    return ctx.stack


def rpc(url: str, key: str | None, method: str, params: dict[str, Any]) -> httpx.Response:
    headers = {**HEADERS, **({"authorization": f"Bearer {key}"} if key else {})}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return httpx.post(url, json=body, headers=headers, timeout=30)


def body(response: httpx.Response) -> dict[str, Any]:
    text = response.text
    data = next((line[5:].strip() for line in text.splitlines() if line.startswith("data:")), text)
    try:
        found = json.loads(data)
    except ValueError:
        return {"raw": text}
    return found if isinstance(found, dict) else {"raw": found}


@given("the pinned gateway in front of this learn service's workshop")
def up(ctx: Ctx) -> None:
    assert the(ctx).benches.open_ids() == ()


@when("the performance agent's key lists the tools at the gateway")
def lists(ctx: Ctx) -> None:
    ctx.answers = [rpc(the(ctx).url, the(ctx).keys["performance"], "tools/list", {})]


@then(
    parsers.parse(
        'the workshop\'s seven tools are listed as "workshop_<tool>", each taking "{first}"'
    )
)
def seven(ctx: Ctx, first: str) -> None:
    (answer,) = ctx.answers
    assert answer.status_code == 200, answer.text
    tools = body(answer)["result"]["tools"]
    assert sorted(tool["name"] for tool in tools) == sorted(f"workshop_{name}" for name in TOOLS)
    assert all(first in tool["inputSchema"]["properties"] for tool in tools)


@when(
    parsers.parse(
        'the performance agent\'s key calls "{tool}" with a bench that is not open',
    )
)
def not_open(ctx: Ctx, tool: str) -> None:
    ctx.answers = [
        rpc(
            the(ctx).url,
            the(ctx).keys["performance"],
            "tools/call",
            {"name": tool, "arguments": {"bench": "0" * 32}},
        )
    ]


@then(parsers.parse('the answer is a tool error that says "{text}"'))
def tool_error(ctx: Ctx, text: str) -> None:
    (answer,) = ctx.answers
    result = body(answer)["result"]
    assert result["isError"] is True
    assert text in result["content"][0]["text"]
    # It reached the workshop, which refused it: the gateway's rule let the key through.
    assert the(ctx).seen[-1] == ("tools/call", "configuration", "0" * 32, True)


@when("the workshop is asked directly, without the gateway's credential")
def direct(ctx: Ctx) -> None:
    key = the(ctx).keys["performance"]
    ctx.answers = [rpc(the(ctx).direct, key, "tools/list", {})]


@then(parsers.parse("it is answered {status:d}"))
def answered(ctx: Ctx, status: int) -> None:
    assert [answer.status_code for answer in ctx.answers] == [status]
    assert "result" not in body(ctx.answers[0])


@when(
    parsers.parse(
        'another harness agent\'s key and no key call "{tool}" at the gateway',
    )
)
def strangers(ctx: Ctx, tool: str) -> None:
    ctx.before = len(the(ctx).seen)
    call = {"name": tool, "arguments": {"bench": "0" * 32}}
    ctx.answers = [
        rpc(the(ctx).url, the(ctx).keys["diagnostic"], "tools/call", call),
        rpc(the(ctx).url, None, "tools/call", call),
        rpc(the(ctx).url, "hab-not-a-key", "tools/call", call),
    ]


@then("neither is answered and the workshop received no call")
def not_answered(ctx: Ctx) -> None:
    assert [answer.status_code for answer in ctx.answers] == [400, 401, 401]
    assert all("result" not in body(answer) for answer in ctx.answers)
    assert not [seen for seen in the(ctx).seen[ctx.before :] if seen[0] == "tools/call"]


@given("a performance agent scripted to read the configuration, check a change set and submit it")
def scripted(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = READS_AND_SUBMITS


def ask(ctx: Ctx, caps: AgentCaps | None = None) -> None:
    stack = the(ctx)
    workshop = ServerAddress(name="workshop", url=stack.url, key=stack.keys["performance"])
    ctx.before = len(stack.seen)
    options = {name: value for name, value in ctx.options().items() if name != "connect"}
    ctx.change = run_implement(
        implement_ask(servers=(workshop,), caps=caps), **options, benches=stack.benches
    )


@when("the performance agent is asked for a change set, its workshop at the gateway")
def asked(ctx: Ctx) -> None:
    ask(ctx)


@then("the change set is the one submitted")
def submitted(ctx: Ctx) -> None:
    assert ctx.change is not None
    assert ctx.change.error is None, ctx.change.error
    assert [change.surface for change in ctx.change.changes] == ["resolve", "settings"]
    assert ctx.change.changes[0].instructions == {"resolve": REWRITE}
    assert ctx.change.summary == SUMMARY


@then(
    "the workshop received the agent's two calls from the gateway, each with the run's bench "
    "id and the harness's credential"
)
def two_calls(ctx: Ctx) -> None:
    (bench_id,) = set(ctx.open_while_running)
    assert len(bench_id) == 1
    calls = [seen for seen in the(ctx).seen[ctx.before :] if seen[0] == "tools/call"]
    assert calls == [
        ("tools/call", "configuration", bench_id[0], True),
        ("tools/call", "check", bench_id[0], True),
    ]
    assert all(trusted for *_, trusted in the(ctx).seen[ctx.before :])
    assert not any(bench_id[0] in prompt for prompt in ctx.main().prompts)
    # The agent held the tools under the names it always did, with no bench to pass.
    tools = [name for name in ctx.tools() if name.startswith("workshop_")]
    assert tools == sorted(f"workshop_{name}" for name in TOOLS)
    assert all("bench" not in ctx.module.tools[name].args for name in tools)


@then(
    "the configuration and the check's answer reached the agent as the values the functions answer"
)
def same_values(ctx: Ctx) -> None:
    assert str(configuration(bench())["instructions"]) in ctx.main().prompts[1]
    assert "{'problems': [], 'surfaces': ['resolve', 'settings']}" in ctx.main().prompts[2]


@then("no bench is open afterwards")
def none_open(ctx: Ctx) -> None:
    assert the(ctx).benches.open_ids() == ()


@given("a context learner and a performance agent scripted to ask it through the workshop")
def learner(ctx: Ctx) -> None:
    learner_through(ctx)  # type: ignore[arg-type]


@when(
    parsers.parse(
        "the performance agent is asked for a change set under a cap of {tokens:d} tokens, its "
        "workshop at the gateway"
    )
)
def asked_capped(ctx: Ctx, tokens: int) -> None:
    ask(ctx, AgentCaps(tokens=tokens))


@then(parsers.parse('the implement answer\'s error is "{text}"'))
def error_is(ctx: Ctx, text: str) -> None:
    assert ctx.change is not None
    assert ctx.change.error == text
    assert ctx.change.changes == ()


@then("the answer's usage holds the learner's calls")
def usage(ctx: Ctx) -> None:
    assert ctx.change is not None
    assert {RUNNER.role, REFLECT.role} <= {use.role for use in ctx.change.usage}
    assert len(ctx.models[REFLECT.role].prompts) == 2
    calls = [seen for seen in the(ctx).seen[ctx.before :] if seen[0] == "tools/call"]
    assert [(name, trusted) for _, name, _, trusted in calls] == [("optimise_instructions", True)]
