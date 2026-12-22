"""A fake of the sandbox's session API (design note 108 §5), in this process, for the version 2
plugin scenarios.

It answers what the rollout's `RunnerSessions` sends, over an httpx mock transport: `POST
/sessions` opens a session over plugin artefacts, `POST /sessions/{id}/call` runs one hook,
`POST /sessions/{id}/answer` answers a broker request, `DELETE /sessions/{id}` closes it. Each
hook call checks the plugin's source with the shared rules, loads it afresh (as the sandbox's
fresh interpreter per call) with restricted builtins, and runs the hook in a thread on JSON
copies of its inputs. The hook's `broker.call` writes a broker request, which crosses back as a
`{"broker": ...}` frame, and waits for the rollout's answer. Every request is kept, for the key
canary (B108.7). Beside it, τ-like department tools that record every call, and the
workspace's version 2 plugins with their manifests.
"""

import asyncio
import builtins
import itertools
import json
import queue
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import httpx
from habitat_core import plugin_rules
from habitat_core.domain import Message, ToolResult, ToolSpec
from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import Plugin, plugin_from_source
from pydantic import JsonValue

from habitat_rollout.core.loop import Proposal, ProposedCall

SANDBOX_URL = "http://sandbox.invalid"
SECONDS = 0.05
WAIT = 10.0
SAFE_BUILTINS = (
    "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "frozenset", "int",
    "isinstance", "len", "list", "map", "max", "min", "range", "repr", "reversed", "round",
    "set", "sorted", "str", "sum", "tuple", "zip", "Exception", "KeyError", "TypeError",
    "ValueError",
)  # fmt: skip


def _guarded_import(
    name: str,
    globals_: Mapping[str, object] | None = None,
    locals_: Mapping[str, object] | None = None,
    fromlist: Sequence[str] | None = (),
    level: int = 0,
) -> object:
    if level or name.split(".", 1)[0] not in plugin_rules.ALLOWED:
        raise ImportError(f"a plugin may not import {name}")
    return builtins.__import__(name, globals_, locals_, fromlist or (), level)


def _loaded(source: str, hooks: Sequence[str]) -> dict[str, Any] | str:
    """The module's namespace after the rules' check, or why it may not run."""
    problems = plugin_rules.source_problems_v2(source, hooks)
    if problems:
        return "refused: " + "; ".join(plugin_rules.render(p) for p in problems)
    allowed: dict[str, object] = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    namespace: dict[str, Any] = {
        "__builtins__": {**allowed, "__import__": _guarded_import},
        "__name__": "habitat_plugin",
    }
    exec(compile(source, "<plugin>", "exec", dont_inherit=True), namespace)  # test fake only
    return namespace


class _Broker:
    """The broker as a plugin holds it: `call` sends a request frame and waits for its answer."""

    def __init__(self, hook: "_Hook") -> None:
        self._hook = hook

    def call(self, tool: object, arguments: object) -> object:
        request = json.loads(json.dumps({"tool": tool, "arguments": arguments}))
        self._hook.out.put({"broker": request})
        return self._hook.into.get(timeout=WAIT)


class _Hook:
    """One hook call, running in its own thread until it answers."""

    def __init__(
        self, plugin: Mapping[str, Any], hook: str, event: JsonValue, state: JsonValue
    ) -> None:
        self.out: queue.Queue[dict[str, JsonValue]] = queue.Queue()
        self.into: queue.Queue[object] = queue.Queue()
        thread = threading.Thread(target=self._run, args=(plugin, hook, event, state), daemon=True)
        thread.start()

    def _done(self, answer: object, error: str | None) -> None:
        self.out.put(
            {"done": cast(JsonValue, {"answer": answer, "error": error, "seconds": SECONDS})}
        )

    def _run(self, plugin: Mapping[str, Any], hook: str, event: object, state: object) -> None:
        loaded = _loaded(str(plugin["source"]), list(plugin["hooks"]))
        if isinstance(loaded, str):
            self._done(None, loaded)
            return
        event, state = json.loads(json.dumps([event, state]))
        arguments: tuple[object, ...] = (
            () if hook == "tools" else (event, state, _Broker(self)) if hook == "run"
            else (event, state)
        )  # fmt: skip
        try:
            answer = loaded[hook](*arguments)
            self._done(json.loads(json.dumps(answer, allow_nan=False)), None)
        except Exception as error:
            self._done(None, f"raised {type(error).__name__}: {error}")

    async def next_frame(self) -> dict[str, JsonValue]:
        return await asyncio.to_thread(self.out.get, True, WAIT)


@dataclass
class FakeSandbox:
    """`busy` answers 503 when a session opens; `lose_after` answers 410 to every hook call
    after that many."""

    busy: bool = False
    lose_after: int | None = None
    frames: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    sessions: dict[str, dict[str, Any]] = field(default_factory=lambda: dict[str, dict[str, Any]]())
    running: dict[str, _Hook] = field(default_factory=lambda: dict[str, _Hook]())
    closed: list[str] = field(default_factory=lambda: list[str]())
    calls: int = 0
    ids: Any = field(default_factory=lambda: itertools.count(1))

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def hook_frames(self, hook: str, plugin: str | None = None) -> list[dict[str, Any]]:
        """The bodies of the hook calls sent for this hook (and plugin)."""
        return [
            f["body"]
            for f in self.frames
            if f["path"].endswith("/call")
            and f["body"]["hook"] == hook
            and (plugin is None or f["body"]["plugin"] == plugin)
        ]

    async def handle(self, request: httpx.Request) -> httpx.Response:
        body: Any = json.loads(request.content) if request.content else None
        self.frames.append(
            {
                "method": request.method,
                "path": request.url.path,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST" and parts == ["sessions"]:
            if self.busy:
                return httpx.Response(503, json={"detail": "no worker free within 30 s"})
            session = f"session-{next(self.ids)}"
            self.sessions[session] = {p["name"]: p for p in body["plugins"]}
            return httpx.Response(201, json={"session": session})
        session = parts[1] if len(parts) >= 2 else ""
        if session not in self.sessions:
            return httpx.Response(410, json={"detail": "the session is lost"})
        if request.method == "DELETE":
            self.closed.append(session)
            del self.sessions[session]
            return httpx.Response(204)
        if parts[2:] == ["call"]:
            self.calls += 1
            if self.lose_after is not None and self.calls > self.lose_after:
                del self.sessions[session]
                return httpx.Response(410, json={"detail": "the session is lost"})
            plugin = self.sessions[session][body["plugin"]]
            self.running[session] = _Hook(plugin, body["hook"], body["event"], body["state"])
        elif parts[2:] == ["answer"]:
            self.running[session].into.put(body["result"])
        else:
            return httpx.Response(404)
        frame = await self.running[session].next_frame()
        return httpx.Response(200, json=frame)


# --- The department and the workspace's plugins ---------------------------------------------------

PLUGINS = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo" / "plugins"
EMAIL = "ada@example.org"
USER_ID = "ada_okafor_1005"
POLICY = "Look the order up before you change it."
OPENING = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="I want to cancel my order #W1."),
)


def schema(argument: str) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "properties": {argument: {"type": "string"}},
        "required": [argument],
    }


TOOLS = (
    ToolSpec(
        name="find_user_id_by_email",
        description="Find a user id by email.",
        parameters=schema("email"),
        kind="read",
    ),
    ToolSpec(
        name="get_order_details",
        description="Get an order's details.",
        parameters=schema("order_id"),
        kind="read",
    ),
    ToolSpec(
        name="cancel_pending_order",
        description="Cancel a pending order.",
        parameters=schema("order_id"),
        kind="write",
    ),
)


def order_text(order: str) -> str:
    return json.dumps({"order_id": order, "status": "pending", "user_id": USER_ID})


class TauTools:
    """The department's tools as the environment answers them, recording every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, JsonValue]]] = []
        self.results: list[ToolResult] = []

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        self.calls.append((name, arguments))
        if name == "find_user_id_by_email":
            content = USER_ID
        elif name == "get_order_details":
            content = order_text(str(arguments.get("order_id")))
        else:
            content = json.dumps({"order_id": arguments.get("order_id"), "status": "cancelled"})
        result = ToolResult(call_id=call_id, content=content)
        self.results.append(result)
        return result


def v2_plugin(name: str, source: str, manifest: dict[str, object]) -> Plugin:
    found = plugin_from_source(name, source, Manifest.model_validate(manifest))
    assert isinstance(found, Plugin), found
    return found


def tau_plugin(name: str, source: str | None = None) -> Plugin:
    """A workspace plugin of `examples/commerce-demo/plugins`, with its manifest."""
    text = (PLUGINS / f"{name}.manifest.json").read_text(encoding="utf-8")
    return v2_plugin(
        name,
        source if source is not None else (PLUGINS / f"{name}.py").read_text(encoding="utf-8"),
        json.loads(text),
    )


def call(name: str, **arguments: JsonValue) -> Proposal:
    return Proposal(calls=(ProposedCall(name=name, arguments=arguments),))


def reply(text: str) -> Proposal:
    return Proposal(reply=text)
