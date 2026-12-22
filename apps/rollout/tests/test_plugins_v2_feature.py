"""Step definitions for features/plugins_v2.feature (design note 108 §2 to §6). Offline: a
scripted model, an in-memory desk and τ-like tools, and a fake of the sandbox's session API
that runs version 2 hooks in this process (`session_fakes`), reached through the rollout's own
HTTP adapter.

Where a scenario's second `When` continues the episode (B108.9, B108.11), the step extends the
model's script and runs the episode again from its start: the loop is deterministic, so that
run is the first one continued."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.broker import AUDIT_START, audit_problems
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.episodes import EpisodeSummary, transient_summary
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.loop import Proposal
from habitat_rollout.shell.episode import HARNESS, AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import DecideFn, Step, Usages
from habitat_rollout.shell.plugins import RunnerSessions
from habitat_rollout.shell.ports import Desk, Tools

from .plugin_fakes import FakeDesk
from .session_fakes import (
    EMAIL,
    OPENING,
    PLUGINS,
    POLICY,
    SANDBOX_URL,
    TOOLS,
    USER_ID,
    FakeSandbox,
    TauTools,
    call,
    order_text,
    reply,
    tau_plugin,
    v2_plugin,
)

scenarios("plugins_v2.feature")

CANARY = "sk-habitatcanary-0123456789abcdef"
SESSION_CANARY = "env-session-canary-4242"

STATE_HOG = 'def on_call(event, state):\n    return {"state": {"filler": "x" * SIZE}}\n'
COMPACTION = """
def before_model(event, state):
    edits = [
        {"op": "clear", "turn": turn["index"]}
        for turn in event["turns"]
        if turn["kind"] == "result" and not turn["pinned"] and turn["text"] != "[cleared]"
    ]
    return {"edits": edits} if edits else None
"""
REFUND_NOTE = "The reply promises a refund, but no refund or cancellation was made yet."
REPLY_CHECK = f"""
WRITES = ("cancel_pending_order", "return_delivered_order_items")


def on_reply(event, state):
    if "refund" not in event["draft"].lower():
        return None
    if any(item["name"] in WRITES and not item["error"] for item in event["history"]):
        return None
    return {{"note": {REFUND_NOTE!r}}}
"""


class Ctx:
    def __init__(self) -> None:
        self.plugins: tuple[Plugin, ...] = ()
        self.proposals: list[Proposal] = []
        self.busy = False
        self.lose_after: int | None = None
        self.via_api = False
        self.endpoint_key: str | None = None
        self.mcp_key: str | None = None
        self.session_id = "s1"
        self.draft = ""
        self.sandbox = FakeSandbox()
        self.fake_tools = TauTools()
        self.desk = FakeDesk()
        self.seen: list[Step] = []
        self.summary: EpisodeSummary | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def settings(ctx: Ctx) -> HarnessSettings:
    profile = HarnessProfile(agent="robin", harness=HARNESS, settings=HarnessSettings())
    for plugin in ctx.plugins:
        profile = plugin_profile(profile, plugin.name, plugin_id(plugin))
    return profile.settings


def scripted(ctx: Ctx) -> DecideFn:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        ctx.seen.append(step)
        index = len(ctx.seen) - 1
        found = ctx.proposals[index] if index < len(ctx.proposals) else reply("Bye.")
        return found, usage

    return decide


def agent(ctx: Ctx) -> AgentSpec:
    return AgentSpec(
        id="robin",
        name="Robin",
        role_card="Front desk.",
        profile=HarnessProfile(agent="robin", harness=HARNESS, settings=settings(ctx)),
        plugins=ctx.plugins,
    )


def body(ctx: Ctx) -> dict[str, Any]:
    return {
        "session_id": ctx.session_id,
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/desk",
        "mcp_key": ctx.mcp_key,
        "agent": agent(ctx).model_dump(mode="json"),
        "opening": {
            "policy": POLICY,
            "tools": [t.model_dump(mode="json") for t in TOOLS],
            "transcript": [t.model_dump(mode="json") for t in OPENING],
        },
        "models": {
            "resolve": {
                "role": "agent.robin.resolve",
                "model": "openai/gemma",
                "base_url": "http://models.invalid",
                "api_key": ctx.endpoint_key,
                "governed": False,
            }
        },
    }


def run(ctx: Ctx) -> None:
    """One episode against a fresh sandbox, desk and tools, directly or through the API."""
    ctx.sandbox = FakeSandbox(busy=ctx.busy, lose_after=ctx.lose_after)
    ctx.fake_tools = TauTools()
    ctx.desk = FakeDesk()
    ctx.seen = []
    if ctx.via_api:
        served(ctx)
        return
    opening = Opening(policy=POLICY, tools=TOOLS, transcript=OPENING)

    async def go() -> EpisodeSummary:
        async with ctx.sandbox.client() as client:
            return await run_episode(
                agent(ctx),
                opening,
                decide=scripted(ctx),
                triage=None,
                desk=ctx.desk,
                tools=ctx.fake_tools,
                sessions=RunnerSessions(SANDBOX_URL, client),
            )

    ctx.summary = asyncio.run(go())


def served(ctx: Ctx) -> None:
    @asynccontextmanager
    async def opener(_: object) -> AsyncGenerator[tuple[Desk, Tools]]:
        yield ctx.desk, ctx.fake_tools

    def resolver(*_: object) -> DecideFn:
        return scripted(ctx)

    sessions = RunnerSessions(SANDBOX_URL, ctx.sandbox.client())
    app = create_app(sessions=sessions, opener=opener, resolver=resolver, environ={})
    response = TestClient(app).post("/episodes", json=body(ctx))
    assert response.status_code == 200, response.text
    ctx.summary = EpisodeSummary.model_validate(response.json())


def summary(ctx: Ctx) -> EpisodeSummary:
    assert ctx.summary is not None
    return ctx.summary


# --- B108.5: state ------------------------------------------------------------------------------


@given(parsers.parse("a guard whose on_call answers a state of {size:d} bytes"))
def state_hog(ctx: Ctx, size: int) -> None:
    source = STATE_HOG.replace("SIZE", str(size))
    ctx.plugins = (*ctx.plugins, v2_plugin("state_hog", source, {"kind": "prerequisite_guard"}))


@when("the agent calls a tool")
def calls_a_tool(ctx: Ctx) -> None:
    ctx.proposals = [
        call("find_user_id_by_email", email=EMAIL),
        call("get_order_details", order_id="#W1"),
        reply("Your order is pending."),
    ]
    run(ctx)


@then("the plugin is off for the rest of the episode")
def plugin_off(ctx: Ctx) -> None:
    # Asked on the first call only; both calls reached the tools as the agent made them.
    assert len(ctx.sandbox.hook_frames("on_call", "state_hog")) == 1
    assert ctx.fake_tools.calls == [
        ("find_user_id_by_email", {"email": EMAIL}),
        ("get_order_details", {"order_id": "#W1"}),
    ]
    # The state it answered was discarded with its decision.
    recorded = summary(ctx).plugin_states["state_hog"]
    assert (recorded.transitions, recorded.final) == (0, {})


@then(parsers.parse('the summary lists the plugin error naming "{text}"'))
def plugin_error(ctx: Ctx, text: str) -> None:
    errors = summary(ctx).plugin_errors
    assert any(e.startswith("state_hog: ") and text in e for e in errors), errors


# --- B108.6: the infrastructure's failures --------------------------------------------------------


@given("a profile naming a version 2 plugin and a sandbox that answers 503 when a session opens")
def busy_sandbox(ctx: Ctx) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin("lookup_before_write"))
    ctx.busy = True
    ctx.proposals = [call("get_order_details", order_id="#W1"), reply("It is pending.")]


@given("a profile naming a version 2 plugin and a sandbox session that is lost after one call")
def lost_session(ctx: Ctx) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin("lookup_before_write"))
    ctx.lose_after = 1
    ctx.proposals = [
        call("get_order_details", order_id="#W1"),
        call("get_order_details", order_id="#W2"),
        reply("Both are pending."),
    ]


@when("the episode runs")
def episode_runs(ctx: Ctx) -> None:
    run(ctx)


@then(parsers.parse('the summary\'s termination is "{termination}" with an infrastructure error'))
def infrastructure(ctx: Ctx, termination: str) -> None:
    found = summary(ctx)
    assert found.termination == termination
    # Control reads it as the infrastructure's: retried, never graded (note 102).
    assert transient_summary(found), found.error
    assert found.plugin_errors == ()


@then("no plugin error is listed")
def no_plugin_error(ctx: Ctx) -> None:
    assert summary(ctx).plugin_errors == ()
    # The episode stopped before its first step: no model call, no tool call.
    assert ctx.seen == []
    assert ctx.fake_tools.calls == []


# --- B108.7: the key canary ---------------------------------------------------------------------


@given("an episode request whose model endpoints and tool key hold a fake key")
def canary_request(ctx: Ctx) -> None:
    ctx.via_api = True
    ctx.endpoint_key = CANARY
    ctx.mcp_key = CANARY
    ctx.session_id = SESSION_CANARY


@given("a profile naming a version 2 composite tool")
def composite_profile(ctx: Ctx) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin("find_order"))
    ctx.proposals = [call("find_order", email=EMAIL, order_id="#W1"), reply("Found it.")]


@then("no frame sent to the sandbox holds the fake key")
def no_canary(ctx: Ctx) -> None:
    frames = ctx.sandbox.frames
    # The session opened, its hooks ran, and broker answers crossed back too.
    assert [f["path"] for f in frames][:1] == ["/sessions"]
    assert any(f["path"].endswith("/answer") for f in frames)
    assert len(summary(ctx).broker_audit) == 2
    for frame in frames:
        text = json.dumps(frame)
        assert CANARY not in text
        assert SESSION_CANARY not in text


# --- B108.8: composite tools --------------------------------------------------------------------


@given(parsers.parse('the composite tool "{name}" in the profile'))
def composite_named(ctx: Ctx, name: str) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin(name))


@given(parsers.parse('the composite tool "{name}" whose run asks for an undeclared tool'))
def composite_undeclared(ctx: Ctx, name: str) -> None:
    source = (PLUGINS / f"{name}.py").read_text(encoding="utf-8")
    changed = source.replace(
        'broker.call("find_user_id_by_email"', 'broker.call("get_user_details"'
    )
    assert changed != source
    ctx.plugins = (*ctx.plugins, tau_plugin(name, changed))


@when('the agent calls "find_order" with an email and an order id')
@when('the agent calls "find_order"')
def calls_find_order(ctx: Ctx) -> None:
    ctx.proposals = [call("find_order", email=EMAIL, order_id="#W1"), reply("Found it.")]
    run(ctx)


@then(parsers.parse('the tools received exactly "{first}" then "{second}"'))
def received_two(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.fake_tools.calls == [(first, {"email": EMAIL}), (second, {"order_id": "#W1"})]


@then("the agent reads the composite's answer")
def reads_composite(ctx: Ctx) -> None:
    conversation = ctx.seen[-1].conversation
    assert 'Agent called find_order({"email":"ada@example.org","order_id":"#W1"})' in conversation
    assert f"Tool result: user_id: {USER_ID}\norder: {order_text('#W1')}" in conversation
    # The primitive calls are the environment's record, not turns of the agent's conversation.
    assert "Agent called find_user_id_by_email" not in conversation
    assert summary(ctx).plugin_errors == ()


@then("the broker's audit holds two allowed entries")
def audit_two_allowed(ctx: Ctx) -> None:
    audit = summary(ctx).broker_audit
    assert [(e.tool, e.outcome) for e in audit] == [
        ("find_user_id_by_email", "allowed"),
        ("get_order_details", "allowed"),
    ]
    assert audit[0].previous == AUDIT_START
    assert audit_problems(audit) == ()
    # The audit is written outside the sandbox: the plugin is named by its artefact id.
    assert {e.plugin for e in audit} == {plugin_id(ctx.plugins[0])}


@then("the tools received nothing")
def received_nothing(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == []


@then(parsers.parse('the audit holds the refusal naming "{text}"'))
def audit_refusal(ctx: Ctx, text: str) -> None:
    audit = summary(ctx).broker_audit
    assert [(e.tool, e.outcome) for e in audit] == [("get_user_details", "refused")]
    assert text in audit[0].reason
    # The refusal is a recorded decision, not a fault: the plugin chose what the agent reads.
    assert "Tool error: find_order could not look the customer up" in ctx.seen[-1].conversation
    assert summary(ctx).plugin_errors == ()


# --- B108.9: a prerequisite guard with state -------------------------------------------------


@given(parsers.parse('the guard "{name}" in the profile'))
def guard_named(ctx: Ctx, name: str) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin(name))


@when(parsers.parse('the agent proposes "{tool}" for "{order}" before looking it up'))
def proposes_write(ctx: Ctx, tool: str, order: str) -> None:
    ctx.proposals = [call(tool, order_id=order)]
    run(ctx)


@then("the call is refused with the guard's reason")
def refused_by_guard(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == []
    assert (
        "Note: The plugin lookup_before_write stopped your call to cancel_pending_order before "
        "it ran: Look the order up with get_order_details before changing it: #W1"
    ) in ctx.seen[1].conversation


@when(parsers.parse('the agent calls "{lookup}" for "{order}" and then "{write}" for "{again}"'))
def looks_up_then_writes(ctx: Ctx, lookup: str, order: str, write: str, again: str) -> None:
    ctx.proposals = [*ctx.proposals, call(lookup, order_id=order), call(write, order_id=again)]
    run(ctx)


@then("the cancel reaches the tools")
def cancel_reaches(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == [
        ("get_order_details", {"order_id": "#W1"}),
        ("cancel_pending_order", {"order_id": "#W1"}),
    ]


@then("the summary records the guard's state transitions")
def guard_transitions(ctx: Ctx) -> None:
    final: dict[str, JsonValue] = {"looked_up": ["#W1"]}
    recorded = summary(ctx).plugin_states["lookup_before_write"]
    assert recorded.transitions == 1
    assert recorded.final == final
    assert recorded.digest == "sha256:" + sha256_hex(canonical_json(final))
    # The guard was asked on every call: the refused cancel, the lookup and the cancel.
    assert len(ctx.sandbox.hook_frames("on_call", "lookup_before_write")) == 3


# --- B108.10: edit plans ------------------------------------------------------------------------


@given("a compaction plugin that clears tool results older than the last four turns")
def compaction(ctx: Ctx) -> None:
    ctx.plugins = (*ctx.plugins, v2_plugin("compactor", COMPACTION, {"kind": "compaction"}))


@when("the agent's sixth step runs")
def sixth_step(ctx: Ctx) -> None:
    lookups = [call("get_order_details", order_id=f"#W{n}") for n in range(1, 6)]
    ctx.proposals = [*lookups, reply("All five orders are pending.")]
    run(ctx)
    assert len(ctx.seen) == 6


@then(parsers.parse('resolve reads "{text}" in place of the first tool result, and its call'))
def reads_cleared(ctx: Ctx, text: str) -> None:
    lines = ctx.seen[5].conversation.splitlines()
    at = lines.index('Agent called get_order_details({"order_id":"#W1"})')
    assert lines[at + 1] == f"Tool result: {text}"
    assert f"Tool result: {order_text('#W1')}" not in lines
    # The last four turns are pinned: the latest result still reads in full.
    assert lines[-1] == f"Tool result: {order_text('#W5')}"
    # Before anything was old enough to clear, resolve read the first result in full.
    assert f"Tool result: {order_text('#W1')}" in ctx.seen[1].conversation.splitlines()


@then("the record of the session is unchanged")
def record_unchanged(ctx: Ctx) -> None:
    assert [r.content for r in ctx.fake_tools.results] == [
        order_text(f"#W{n}") for n in range(1, 6)
    ]
    # The plan edits one step's view: the turns the plugin is given at the sixth step still
    # hold the first result in full.
    last = ctx.sandbox.hook_frames("before_model", "compactor")[-1]
    assert order_text("#W1") in [t["text"] for t in last["event"]["turns"]]
    assert summary(ctx).plugin_errors == ()


# --- B108.11: a reply check ---------------------------------------------------------------------


@given("a reply check that notes a promised refund the history holds no write for")
def reply_check(ctx: Ctx) -> None:
    ctx.plugins = (*ctx.plugins, v2_plugin("refund_check", REPLY_CHECK, {"kind": "reply_check"}))


@when(parsers.parse('the agent drafts "{draft}"'))
def drafts(ctx: Ctx, draft: str) -> None:
    ctx.draft = draft
    ctx.proposals = [reply(draft)]
    run(ctx)


@then("the reply is held back with the note")
def held_back(ctx: Ctx) -> None:
    assert ctx.draft not in ctx.desk.heard
    assert f"Note: Note from the plugin refund_check: {REFUND_NOTE}" in ctx.seen[1].conversation


@when("the agent drafts the same reply again")
def drafts_again(ctx: Ctx) -> None:
    ctx.proposals = [reply(ctx.draft), reply(ctx.draft)]
    run(ctx)


@then("it reaches the customer")
def reaches_customer(ctx: Ctx) -> None:
    assert ctx.desk.heard == [ctx.draft]
    # Held once: the same draft again passes without being checked again.
    assert len(ctx.sandbox.hook_frames("on_reply", "refund_check")) == 1
    assert summary(ctx).interventions.get("plugin:refund_check") == 1
