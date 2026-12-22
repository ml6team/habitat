"""Version 2 plugins in an episode beyond the scenarios (design note 108): deny cases first,
then the HTTP adapter's reading of a failing sandbox, the API's checks, and properties of the
edited view and the broker's audit. Offline, against the fake session API of `session_fakes`."""

import asyncio
import json
from collections.abc import Callable
from typing import Literal

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.broker import BrokerRequest, Refused, audit_problems
from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec, Turn
from habitat_core.episodes import EpisodeSummary, transient_summary
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from habitat_rollout.api import create_app
from habitat_rollout.core.broker import BrokerLedger, decided, recorded
from habitat_rollout.core.loop import Proposal
from habitat_rollout.core.plugins import edited_turns, turn_views
from habitat_rollout.core.render import render
from habitat_rollout.shell.episode import HARNESS, AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import DecideFn, Step, Usages
from habitat_rollout.shell.plugins import RunnerSessions, SandboxUnavailableError

from .plugin_fakes import FakeDesk
from .session_fakes import (
    EMAIL,
    OPENING,
    PLUGINS,
    POLICY,
    SANDBOX_URL,
    TOOLS,
    FakeSandbox,
    TauTools,
    call,
    reply,
    tau_plugin,
    v2_plugin,
)

FIND_ORDER = (PLUGINS / "find_order.py").read_text(encoding="utf-8")
FIND_ORDER_MANIFEST: dict[str, object] = json.loads(
    (PLUGINS / "find_order.manifest.json").read_text(encoding="utf-8")
)


class Run:
    def __init__(self, plugins: tuple[Plugin, ...], proposals: list[Proposal]) -> None:
        self.plugins = plugins
        self.proposals = proposals
        self.sandbox = FakeSandbox()
        self.tools = TauTools()
        self.desk = FakeDesk()
        self.seen: list[Step] = []
        self.summary = self._run()

    def _decide(self) -> DecideFn:
        async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
            self.seen.append(step)
            index = len(self.seen) - 1
            found = self.proposals[index] if index < len(self.proposals) else reply("Bye.")
            return found, usage

        return decide

    def _run(self) -> EpisodeSummary:
        profile = HarnessProfile(agent="robin", harness=HARNESS, settings=HarnessSettings())
        for plugin in self.plugins:
            profile = plugin_profile(profile, plugin.name, plugin_id(plugin))
        agent = AgentSpec(
            id="robin", name="Robin", role_card="Front desk.", profile=profile, plugins=self.plugins
        )

        async def go() -> EpisodeSummary:
            async with self.sandbox.client() as client:
                return await run_episode(
                    agent,
                    Opening(policy=POLICY, tools=TOOLS, transcript=OPENING),
                    decide=self._decide(),
                    triage=None,
                    desk=self.desk,
                    tools=self.tools,
                    sessions=RunnerSessions(SANDBOX_URL, client),
                )

        return asyncio.run(go())


def find_order_variant(name: str, source: str, **manifest: object) -> Plugin:
    return v2_plugin(name, source, {**FIND_ORDER_MANIFEST, **manifest})


# --- Deny cases ---------------------------------------------------------------------------------


def test_a_provided_tool_that_shadows_a_department_tool_is_a_plugin_error() -> None:
    provides = [
        {
            "name": "get_order_details",
            "description": "Get an order, twice as hard.",
            "parameters": {"type": "object"},
            "effect": "read",
        }
    ]
    source = (
        f"def tools():\n    return {provides!r}\n\n\n"
        "def run(event, state, broker):\n    return {'content': 'shadowed', 'error': False}\n"
    )
    plugin = v2_plugin(
        "shadow",
        source,
        {"kind": "composite_tool", "tools": ["get_order_details"], "provides": provides},
    )
    run = Run((plugin,), [call("get_order_details", order_id="#W1"), reply("Pending.")])
    assert any("shadows" in e for e in run.summary.plugin_errors), run.summary.plugin_errors
    # The department's tool answered, never the plugin's run.
    assert run.tools.calls == [("get_order_details", {"order_id": "#W1"})]
    assert run.sandbox.hook_frames("run") == []


def test_a_tools_answer_other_than_the_manifest_switches_the_plugin_off() -> None:
    source = FIND_ORDER.replace('"effect": "read"', '"effect": "write"')
    assert source != FIND_ORDER
    run = Run(
        (find_order_variant("find_order", source),),
        [call("find_order", email=EMAIL, order_id="#W1"), reply("Found it.")],
    )
    assert any("provides" in e for e in run.summary.plugin_errors), run.summary.plugin_errors
    # Not offered, so the agent's call to it is an unknown tool's, and nothing ran.
    assert "Error: no tool named find_order" in run.seen[1].conversation
    assert run.tools.calls == []
    assert run.sandbox.hook_frames("run") == []


def test_a_refused_edit_plan_is_a_plugin_error_and_resolve_reads_the_turns_unedited() -> None:
    source = "def before_model(event, state):\n    return {'edits': [{'op': 'clear', 'turn': 1}]}\n"
    plugin = v2_plugin("eraser", source, {"kind": "compaction"})
    run = Run((plugin,), [call("get_order_details", order_id="#W1"), reply("Pending.")])
    assert any(e.startswith("eraser: ") and "turn 1" in e for e in run.summary.plugin_errors)
    assert run.seen[0].conversation == render(OPENING)
    # Off for the rest of the episode: asked before the first step only.
    assert len(run.sandbox.hook_frames("before_model", "eraser")) == 1


def test_a_composite_whose_run_raises_is_switched_off_and_the_agent_reads_an_error() -> None:
    source = FIND_ORDER.replace('arguments = event["arguments"]', 'arguments = event["missing"]')
    proposals = [
        call("find_order", email=EMAIL, order_id="#W1"),
        call("find_order", email=EMAIL, order_id="#W2"),
        reply("Sorry."),
    ]
    run = Run((find_order_variant("find_order", source),), proposals)
    assert any("raised KeyError" in e for e in run.summary.plugin_errors)
    assert "Tool error: The tool find_order is unavailable" in run.seen[1].conversation
    assert len(run.sandbox.hook_frames("run", "find_order")) == 1
    assert run.tools.calls == []


def test_a_hook_that_floods_the_broker_is_switched_off_and_its_audit_is_bounded() -> None:
    source = FIND_ORDER.replace(
        '    arguments = event["arguments"]\n',
        '    arguments = event["arguments"]\n'
        "    for n in range(30):\n"
        '        broker.call("get_order_details", {"order_id": arguments["order_id"]})\n',
    )
    assert source != FIND_ORDER
    run = Run(
        (find_order_variant("find_order", source),),
        [call("find_order", email=EMAIL, order_id="#W1"), reply("Found it.")],
    )
    audit = run.summary.broker_audit
    # Eight allowed in one hook call, the rest of the first sixteen refused for the budget.
    assert [e.outcome for e in audit] == ["allowed"] * 8 + ["refused"] * 8
    assert all("per hook call" in e.reason for e in audit[8:])
    assert audit_problems(audit) == ()
    assert len(run.tools.calls) == 8
    assert any("broker" in e for e in run.summary.plugin_errors), run.summary.plugin_errors


def test_the_session_closes_when_the_episode_ends() -> None:
    run = Run(
        (tau_plugin("find_order"),),
        [call("find_order", email=EMAIL, order_id="#W1"), reply("Found it.")],
    )
    assert run.sandbox.closed == ["session-1"]
    assert run.sandbox.sessions == {}
    # One session for the episode: tools() once, run once.
    assert [f["path"] for f in run.sandbox.frames if f["method"] == "POST"].count("/sessions") == 1
    assert len(run.sandbox.hook_frames("tools")) == 1
    assert run.summary.plugin_calls == 2


# --- The adapter reads a failing sandbox as the infrastructure's ----------------------------------


def _raises(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def _answers(status: int, content: bytes = b"{}") -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sessions":
            return httpx.Response(201, json={"session": "s"})
        return httpx.Response(status, content=content)

    return handler


@pytest.mark.parametrize(
    ("handler", "name"),
    [
        (_raises, "ConnectError"),
        (lambda _: httpx.Response(503), "ServiceUnavailableError"),
        (_answers(410), "RemoteProtocolError"),
        (_answers(500), "ServiceUnavailableError"),
        (_answers(200, b"not json"), "RemoteProtocolError"),
        (_answers(200, b'{"neither": 1}'), "RemoteProtocolError"),
    ],
)
def test_the_adapter_reads_a_failing_sandbox_as_the_infrastructure(
    handler: Callable[[httpx.Request], httpx.Response], name: str
) -> None:
    async def broker(_: JsonValue) -> dict[str, JsonValue]:
        return {"refused": "unused"}

    async def go() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            sessions = RunnerSessions(SANDBOX_URL, client)
            session = await sessions.open([tau_plugin("lookup_before_write")])
            await sessions.call(session, {"plugin": "p", "hook": "on_call"}, broker)

    with pytest.raises(SandboxUnavailableError) as raised:
        asyncio.run(go())
    assert str(raised.value).startswith(f"{name}: ")
    summary = EpisodeSummary(
        agent="robin",
        harness=HARNESS,
        steps=0,
        tool_calls=0,
        termination="harness_error",
        error=str(raised.value),
    )
    assert transient_summary(summary)


# --- The API ------------------------------------------------------------------------------------


def test_a_profile_naming_a_version_2_plugin_needs_the_sandbox_runner() -> None:
    plugin = tau_plugin("lookup_before_write")
    profile = plugin_profile(
        HarnessProfile(agent="robin", harness=HARNESS), plugin.name, plugin_id(plugin)
    )
    agent = AgentSpec(
        id="robin", name="Robin", role_card="Front desk.", profile=profile, plugins=(plugin,)
    )
    body = {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/desk",
        "agent": agent.model_dump(mode="json"),
        "opening": {"policy": POLICY, "tools": [], "transcript": []},
        "models": {
            "resolve": {
                "role": "agent.robin.resolve",
                "model": "openai/gemma",
                "base_url": "http://models.invalid",
                "governed": False,
            }
        },
    }
    response = TestClient(create_app(environ={})).post("/episodes", json=body)
    assert response.status_code == 422
    assert "sandbox runner" in response.json()["detail"]


# --- Properties ---------------------------------------------------------------------------------

TEXT = st.text(min_size=1, max_size=40)
ROLES: tuple[Literal["agent", "customer", "system"], ...] = ("agent", "customer", "system")


@st.composite
def conversations(draw: st.DrawFn) -> tuple[Turn, ...]:
    turns: list[Turn] = [Message(role="customer", content=draw(TEXT))]
    for n in range(draw(st.integers(min_value=0, max_value=8))):
        if draw(st.booleans()):
            role = draw(st.sampled_from(ROLES))
            turns.append(Message(role=role, content=draw(TEXT)))
        else:
            turns.append(ToolCall(id=f"c{n}", name="get_order_details", arguments={"n": n}))
            turns.append(ToolResult(call_id=f"c{n}", content=draw(TEXT), error=draw(st.booleans())))
    return tuple(turns)


@given(conversations())
def test_a_view_no_plan_changed_is_exactly_the_turns(turns: tuple[Turn, ...]) -> None:
    views = turn_views(turns)
    assert edited_turns(turns, views, views) == turns
    assert [v.index for v in views] == list(range(len(turns)))
    # Every customer message and the last four turns are pinned.
    assert all(v.pinned for v in views if v.role == "customer")
    assert all(v.pinned for v in views[-4:])


@given(st.lists(st.sampled_from(["get_order_details", "cancel_pending_order", "unknown"])))
def test_the_audit_chains_and_refused_calls_never_count(tools: list[str]) -> None:
    manifest = Manifest(kind="composite_tool", tools=("get_order_details", "cancel_pending_order"))
    offered: dict[str, ToolSpec] = {t.name: t for t in TOOLS}
    ledger = BrokerLedger()
    allowed = 0
    for tool in tools:
        request = BrokerRequest(plugin="p", tool=tool, arguments={"order_id": "#W1"})
        decision = decided(
            ledger,
            request,
            None,
            session_plugins=frozenset({"p"}),
            manifest=manifest,
            offered=offered,
        )
        result = None if isinstance(decision, Refused) else ToolResult(call_id="c", content="ok")
        allowed += result is not None
        ledger = recorded(ledger, request, decision, result)
    assert audit_problems(ledger.audit) == ()
    assert len(ledger.audit) == len(tools)
    assert ledger.use.in_episode == allowed
    # A write is never allowed: the manifest declares none.
    assert ledger.use.writes == 0
