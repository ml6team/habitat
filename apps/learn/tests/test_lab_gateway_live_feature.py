"""Step definitions for features/lab_gateway_live.feature (design note 160, stage C: the lab
server behind the pinned gateway). `docker`.

The learn service's application runs in this process on a port of the host, started with a
credential; the pinned agentgateway runs in Docker and reaches it at host.docker.internal. The
gateway's configuration is written here in the shape `habitat_core.gateway` renders for the
harness's listener (a gateway, one route, an MCP backend), with the lab server's own target
and rule from that module's table and two keys: the lab agent's and the diagnostic agent's.
"""

import hashlib
import json
import secrets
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
from habitat_core.harness_asks import LabAnswer, LabAsk, ServerAddress
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.lab_agent import TOOLS
from habitat_learn.shell.lab_agent import run_lab
from habitat_learn.shell.lab_sessions import Sessions

from .harness_agents import (
    CHANGE_SET,
    DIAGNOSE_FRAME,
    LAB_STATE,
    RECORD,
    RUNNER,
    Agents,
    action,
    lab_ask,
)
from .test_workshop_gateway_live_feature import (
    GATEWAY_IMAGE,
    WAIT,
    _docker,  # pyright: ignore[reportPrivateUsage]
    _free_port,  # pyright: ignore[reportPrivateUsage]
    body,
    rpc,
)

pytestmark = [
    pytest.mark.docker,
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]
scenarios("lab_gateway_live.feature")

REASON = "The diagnosis selects the most failed cases and no precedent answers it."
END = action("End the run.", 'SUBMIT(account="I proposed my move.")')
Seen = tuple[str, str, object, bool]


@dataclass
class Stack:
    url: str
    direct: str
    keys: dict[str, str]
    sessions: Sessions
    # Every MCP request the service received: its method, the tool, the session it named and
    # whether it carried the harness's credential.
    seen: list[Seen] = field(default_factory=lambda: list[Seen]())


def noting(app: Any, token: str, seen: list[Seen]) -> Any:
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
            sent = json.loads(b"".join(c.get("body", b"") for c in chunks))
        except ValueError:
            sent = {}
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        params = sent.get("params") or {}
        seen.append(
            (
                str(sent.get("method", "")),
                str(params.get("name", "")),
                (params.get("arguments") or {}).get("session"),
                headers.get(GATEWAY_HEADER) == token,
            )
        )

        async def replay() -> Any:
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        await app(scope, replay, send)

    return noted


def config(keys: dict[str, str], port: int) -> dict[str, Any]:
    (lab,) = [target for target in HARNESS_TARGETS if target.name == "lab"]
    entries = [
        {
            "keyHash": "sha256:" + hashlib.sha256(key.encode()).hexdigest(),
            "metadata": {"name": agent, "role": harness_role(agent), "badges": ","},
        }
        for agent, key in keys.items()
    ]
    credential = {
        "value": {"file": "/harness-token"},
        "location": {"header": {"name": GATEWAY_HEADER}},
    }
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
                    "mcpAuthorization": {"rules": [{"allow": harness_rule(lab)}]},
                },
                "backends": [
                    {
                        "mcp": {
                            "statefulMode": "stateless",
                            "prefixMode": "always",
                            "targets": [
                                {
                                    "name": lab.name,
                                    "mcp": {
                                        "host": f"http://host.docker.internal:{port}{lab.path}"
                                    },
                                    "policies": {"backendAuth": {"key": credential}},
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
    workdir = Path(tempfile.mkdtemp(prefix="habitat-lab-live-"))
    token = secrets.token_urlsafe(32)
    keys = {agent: f"hab-{secrets.token_urlsafe(32)}" for agent in ("lab", "diagnostic")}
    sessions = Sessions()
    seen: list[Seen] = []
    port = _free_port()
    app = noting(create_app(sessions=sessions, token=token), token, seen)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    gateway = f"habitat-lab-live-{uuid.uuid4().hex[:8]}"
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
            direct=f"http://127.0.0.1:{port}/mcp/lab",
            keys=keys,
            sessions=sessions,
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
    ask: LabAsk | None = None
    answer: LabAnswer | None = None
    before: int = 0
    open_while_running: list[tuple[str, ...]] = field(
        default_factory=lambda: list[tuple[str, ...]]()
    )

    def build(self, endpoint: Any) -> Any:
        assert self.stack is not None
        self.open_while_running.append(self.stack.sessions.open_ids())
        return super().build(endpoint)


@pytest.fixture
def ctx(stack: Stack) -> Ctx:
    return Ctx(stack=stack, before=len(stack.seen))


def the(ctx: Ctx) -> Stack:
    assert ctx.stack is not None
    return ctx.stack


def said(ctx: Ctx) -> LabAnswer:
    assert ctx.answer is not None
    return ctx.answer


def calls(ctx: Ctx) -> list[Seen]:
    return [seen for seen in the(ctx).seen[ctx.before :] if seen[0] == "tools/call"]


@given("the pinned gateway in front of this learn service's lab server")
def up(ctx: Ctx) -> None:
    assert the(ctx).sessions.open_ids() == ()


@when("the lab agent's key lists the tools at the gateway")
def lists(ctx: Ctx) -> None:
    ctx.answers = [rpc(the(ctx).url, the(ctx).keys["lab"], "tools/list", {})]


@then(
    parsers.parse(
        'the lab server\'s twelve tools are listed as "lab_<tool>", each taking "{first}"'
    )
)
def twelve(ctx: Ctx, first: str) -> None:
    (answer,) = ctx.answers
    assert answer.status_code == 200, answer.text
    tools = body(answer)["result"]["tools"]
    assert sorted(tool["name"] for tool in tools) == sorted(f"lab_{name}" for name in TOOLS)
    assert len(tools) == 12
    assert all(first in tool["inputSchema"]["properties"] for tool in tools)


@when(parsers.parse('the lab agent\'s key calls "{tool}" with a session that is not open'))
def not_open(ctx: Ctx, tool: str) -> None:
    arguments = {"session": "0" * 32, "diagnoses": [RECORD], "reason": REASON}
    ctx.answers = [
        rpc(
            the(ctx).url, the(ctx).keys["lab"], "tools/call", {"name": tool, "arguments": arguments}
        )
    ]


@then(parsers.parse('the answer is a tool error that says "{text}"'))
def tool_error(ctx: Ctx, text: str) -> None:
    (answer,) = ctx.answers
    result = body(answer)["result"]
    assert result["isError"] is True
    assert text in result["content"][0]["text"]
    # It reached the lab server, which refused it: the gateway's rule let the key through.
    assert the(ctx).seen[-1] == ("tools/call", "plan", "0" * 32, True)


@when("the lab server is asked directly, without the gateway's credential")
def direct(ctx: Ctx) -> None:
    ctx.answers = [rpc(the(ctx).direct, the(ctx).keys["lab"], "tools/list", {})]


@then(parsers.parse("it is answered {status:d}"))
def answered(ctx: Ctx, status: int) -> None:
    assert [answer.status_code for answer in ctx.answers] == [status]
    assert "result" not in body(ctx.answers[0])


@when(parsers.parse('another harness agent\'s key and no key call "{tool}" at the gateway'))
def strangers(ctx: Ctx, tool: str) -> None:
    ctx.before = len(the(ctx).seen)
    call = {
        "name": tool,
        "arguments": {"session": "0" * 32, "change_set": CHANGE_SET, "reason": REASON},
    }
    ctx.answers = [
        rpc(the(ctx).url, the(ctx).keys["diagnostic"], "tools/call", call),
        rpc(the(ctx).url, None, "tools/call", call),
        rpc(the(ctx).url, "hab-not-a-key", "tools/call", call),
    ]


@then("neither is answered and the lab server received no call")
def not_answered(ctx: Ctx) -> None:
    assert [answer.status_code for answer in ctx.answers] == [400, 401, 401]
    assert all("result" not in body(answer) for answer in ctx.answers)
    assert calls(ctx) == []


def _propose(move: str, arguments: dict[str, JsonValue]) -> str:
    given_ = "".join(f"{name}={value!r}, " for name, value in arguments.items())
    return f"print(lab_{move}({given_}reason={REASON!r}))"


@given("a lab ask that holds a loop's state")
def with_state(ctx: Ctx) -> None:
    ctx.ask = lab_ask(state=LAB_STATE)


@given(
    "a lab ask that holds a loop's state and what control posts with a diagnosis, one server "
    "holding a field the request does not know"
)
def with_unknown_field(ctx: Ctx) -> None:
    servers: list[Any] = [dict(server) for server in DIAGNOSE_FRAME["servers"]]  # type: ignore[union-attr]
    servers[1]["narrowed"] = ["read"]
    ctx.ask = lab_ask(state=LAB_STATE, asks={"diagnose": {**DIAGNOSE_FRAME, "servers": servers}})


@given(
    "a lab agent scripted to propose a run_loop the state refuses, read the refusal and "
    "propose the plan"
)
def corrects(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action("Measure.", _propose("run_loop", {"change_set": CHANGE_SET})),
        action("Refused: plan instead.", _propose("plan", {"diagnoses": [RECORD]})),
        END,
    )


@given("a lab agent scripted to propose a diagnosis, read the refusal and end the experiment run")
def gives_up(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Diagnose.",
            _propose("diagnose", {"scope": "the agent ava", "question": "Why do refunds fail?"}),
        ),
        action("No argument of mine changes it.", _propose("end_experiment_run", {})),
        END,
    )


@when("the lab agent is asked, its lab server at the gateway")
def asked(ctx: Ctx) -> None:
    stack = the(ctx)
    assert ctx.ask is not None
    lab = ServerAddress(name="lab", url=stack.url, key=stack.keys["lab"])
    ctx.before = len(stack.seen)
    options = {name: value for name, value in ctx.options().items() if name != "connect"}
    ask = ctx.ask.model_copy(update={"servers": (lab,)})
    ctx.answer = run_lab(ask, **options, sessions=stack.sessions)


@then("the lab answer's move is the plan for the diagnosis, with the agent's reason and no error")
def the_plan(ctx: Ctx) -> None:
    found = said(ctx)
    assert found.error is None, found.error
    assert (found.move, found.arguments, found.reason) == ("plan", {"diagnoses": [RECORD]}, REASON)


@then(parsers.parse('the lab answer\'s move is "{move}" and no error'))
def the_move(ctx: Ctx, move: str) -> None:
    found = said(ctx)
    assert found.error is None, found.error
    assert (found.move, found.arguments) == (move, {"reason": REASON})


@then(parsers.parse('the lab answer\'s refused proposals are "{text}"'))
def refused_are(ctx: Ctx, text: str) -> None:
    assert said(ctx).refused_proposals == (text,)


@then(parsers.parse('the lab answer\'s refused proposals start "{text}"'))
def refused_start(ctx: Ctx, text: str) -> None:
    (refused,) = said(ctx).refused_proposals
    assert refused.startswith(text)
    assert "no argument of yours changes it" in refused


@then(
    "the lab server received the agent's two proposals from the gateway, each with the run's "
    "session id and the harness's credential"
)
def two_calls(ctx: Ctx) -> None:
    (open_ids,) = set(ctx.open_while_running)
    (session_id,) = open_ids
    assert calls(ctx) == [
        ("tools/call", "run_loop", session_id, True),
        ("tools/call", "plan", session_id, True),
    ]
    assert all(trusted for *_, trusted in the(ctx).seen[ctx.before :])
    assert not any(session_id in prompt for prompt in ctx.main().prompts)


@then("the refusal reached the agent's second step as the answer the check gives")
def refusal_reached(ctx: Ctx) -> None:
    second = ctx.main().prompts[1]
    assert "refused: the trial did not favour the change set cccccccccccc" in second
    assert "accepted: control makes this move when your run ends" in ctx.main().prompts[2]


@then("the agent held the twelve tools with no session to pass")
def held_twelve(ctx: Ctx) -> None:
    tools = [name for name in ctx.tools() if name.startswith("lab_")]
    assert tools == sorted(f"lab_{name}" for name in TOOLS)
    assert all("session" not in ctx.module.tools[name].args for name in tools)
    assert list(ctx.module.tools["lab_trial"].args) == ["change_set", "plays", "reason"]


@then("no session is open afterwards")
def none_open(ctx: Ctx) -> None:
    assert the(ctx).sessions.open_ids() == ()
