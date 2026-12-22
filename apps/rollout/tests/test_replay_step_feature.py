"""Step definitions for features/replay_step.feature (design note 141 §2, B141.6). Offline: a
scripted model, the fake sandbox's session API (`session_fakes`) and the rollout's own API,
whose opener fails the test if a session is ever opened."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, PlaybookItem, Scope
from habitat_core.domain import ToolCall, ToolResult, Turn
from habitat_core.episodes import Usage
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from habitat_core.screen import StepAnswer
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.harness import Review
from habitat_rollout.core.loop import RETRY_NOTE, Proposal, ProposedCall
from habitat_rollout.shell.calls import GatewayBudgetError, ModelConnectionError
from habitat_rollout.shell.episode import HARNESS, AgentSpec, Opening, decide_step
from habitat_rollout.shell.modules import DecideFn, Step, Usages
from habitat_rollout.shell.plugins import RunnerSessions
from habitat_rollout.shell.ports import Desk, Tools

from .session_fakes import (
    OPENING,
    POLICY,
    SANDBOX_URL,
    TOOLS,
    FakeSandbox,
    TauTools,
    call,
    order_text,
    reply,
    tau_plugin,
    v2_plugin,
)

scenarios("replay_step.feature")

ROLE = "agent.robin.resolve"
REFUND_CHECK = """
def on_reply(event, state):
    if "refund" in event["draft"].lower():
        return {"note": "No refund was made: do not promise one."}
    return None
"""


class Ctx:
    def __init__(self) -> None:
        self.prefix: tuple[Turn, ...] = OPENING
        self.plugins: tuple[Plugin, ...] = ()
        self.middleware: tuple[str, ...] = ("loop_guard",)
        self.context: AgentContext | None = None
        self.proposals: list[Proposal] = []
        self.seen: list[Step] = []
        self.sandbox = FakeSandbox()
        self.tools = TauTools()
        self.opened = False
        self.with_sandbox = True
        self.response: Any = None
        self.sub_agents: tuple[str, ...] = ()
        self.decided: StepAnswer | None = None
        self.failure: Exception | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def looked_up(order: str, error: bool = False) -> tuple[Turn, ...]:
    content = "Error: order not found" if error else order_text(order)
    return (
        *OPENING,
        ToolCall(id="a0", name="get_order_details", arguments={"order_id": order}),
        ToolResult(call_id="a0", content=content, error=error),
    )


@given(parsers.parse('a prefix that looked up order "{order}"'))
def prefix_looked_up(ctx: Ctx, order: str) -> None:
    ctx.prefix = looked_up(order)


@given("a prefix whose last lookup failed")
def prefix_failed(ctx: Ctx) -> None:
    ctx.prefix = looked_up("#W9", error=True)


@given(parsers.parse('a prefix that names order "{order}" but never looked it up'))
def prefix_named(ctx: Ctx, order: str) -> None:
    assert order in str(OPENING)
    ctx.prefix = OPENING


@given(parsers.parse('the guard plugin "{name}"'))
@given(parsers.parse('the composite tool plugin "{name}"'))
def workspace_plugin(ctx: Ctx, name: str) -> None:
    ctx.plugins = (*ctx.plugins, tau_plugin(name))


@given("a reply check that holds every promise of a refund")
def reply_check(ctx: Ctx) -> None:
    plugin = v2_plugin("refund_check", REFUND_CHECK, {"kind": "reply_check"})
    ctx.plugins = (*ctx.plugins, plugin)


@given(parsers.parse('the profile turns on "{middleware}"'))
def turns_on(ctx: Ctx, middleware: str) -> None:
    ctx.middleware = (*ctx.middleware, middleware)


@given(parsers.parse('the model proposes {tool} on "{order}"'))
def proposes(ctx: Ctx, tool: str, order: str) -> None:
    if tool == "find_order":
        ctx.proposals.append(call(tool, email="ada@example.org", order_id=order))
        return
    arguments: dict[str, JsonValue] = {"order_id": order}
    if tool == "cancel_pending_order":
        arguments["reason"] = "no longer needed"
    ctx.proposals.append(Proposal(calls=(ProposedCall(name=tool, arguments=arguments),)))


@given("the model proposes get_order_details with the order id wrapped in a schema")
def proposes_wrapped(ctx: Ctx) -> None:
    ctx.proposals.append(call("get_order_details", order_id={"type": "string", "value": "#W1"}))


@given(
    parsers.re(
        r'the model replies "(?P<first>[^"]+)", then proposes (?P<tool>\w+) on "(?P<order>[^"]+)"'
    )
)
def replies_then_proposes(ctx: Ctx, first: str, tool: str, order: str) -> None:
    ctx.proposals.append(reply(first))
    proposes(ctx, tool, order)


@given(parsers.re(r'the model replies "(?P<first>[^"]+)", then "(?P<second>[^"]+)"'))
def replies_twice(ctx: Ctx, first: str, second: str) -> None:
    ctx.proposals += [reply(first), reply(second)]


@given(parsers.re(r'the model replies "(?P<text>[^"]+)"'))
def replies(ctx: Ctx, text: str) -> None:
    ctx.proposals.append(reply(text))


def item(item_id: str, process: str) -> PlaybookItem:
    return PlaybookItem(
        id=item_id,
        type="strategy",
        scope=Scope(department="retail", process=process),
        text=f"Advice for {process}: confirm the items first.",
        source="reflection",
        episodes=("train-1",),
    )


@given("a context with a playbook item for returns and one for cancellations")
def playbook(ctx: Ctx) -> None:
    ctx.context = AgentContext(
        agent="robin",
        harness=HARNESS,
        instructions={"triage": "Name the process.", "resolve": "Follow the policy."},
        playbook=(item("p1", "return"), item("p2", "cancel")),
    )


@given("a model that cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.failure = ModelConnectionError("agent.robin.resolve: connection refused")


@given("a model whose key is past its gateway budget")
def budget_spent(ctx: Ctx) -> None:
    ctx.failure = GatewayBudgetError("agent.robin.resolve's key is past its gateway budget")


def scripted(ctx: Ctx) -> DecideFn:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        if ctx.failure is not None:
            raise ctx.failure
        ctx.seen.append(step)
        index = len(ctx.seen) - 1
        found = ctx.proposals[index] if index < len(ctx.proposals) else reply("Bye.")
        calls = index + 1
        return found, {
            **usage,
            ROLE: Usage(role=ROLE, calls=calls, input_tokens=100 * calls, output_tokens=10 * calls),
        }

    return decide


def agent(ctx: Ctx) -> AgentSpec:
    settings = HarnessSettings.model_validate(
        {"middleware": list(ctx.middleware), "sub_agents": list(ctx.sub_agents)}
    )
    profile = HarnessProfile(agent="robin", harness=HARNESS, settings=settings)
    for plugin in ctx.plugins:
        profile = plugin_profile(profile, plugin.name, plugin_id(plugin))
    return AgentSpec(
        id="robin",
        name="Robin",
        role_card="Front desk.",
        context=ctx.context,
        profile=profile,
        plugins=ctx.plugins,
    )


def body(ctx: Ctx, intent: str | None) -> dict[str, Any]:
    return {
        "agent": agent(ctx).model_dump(mode="json"),
        "policy": POLICY,
        "tools": [t.model_dump(mode="json") for t in TOOLS],
        "department": "retail",
        "processes": [
            {"label": "return", "description": "return delivered items"},
            {"label": "cancel", "description": "cancel a pending order"},
        ],
        "models": {
            "resolve": {
                "role": ROLE,
                "model": "openai/gemma",
                "base_url": "http://models.invalid",
                "governed": False,
            }
        },
        "prefix": [t.model_dump(mode="json") for t in ctx.prefix],
        **({"intent": intent} if intent is not None else {}),
    }


def ask(ctx: Ctx, intent: str | None = None) -> None:
    @asynccontextmanager
    async def opener(_: object) -> AsyncGenerator[tuple[Desk, Tools]]:
        ctx.opened = True
        raise AssertionError("a step opens no session")
        yield  # pragma: no cover

    def resolver(*_: object) -> DecideFn:
        return scripted(ctx)

    sessions = RunnerSessions(SANDBOX_URL, ctx.sandbox.client()) if ctx.with_sandbox else None
    app = create_app(sessions=sessions, opener=opener, resolver=resolver, environ={})
    ctx.response = TestClient(app).post("/step", json=body(ctx, intent))


@when("a step is asked")
@when("a step is asked through the API")
def asked(ctx: Ctx) -> None:
    ask(ctx)


@when("a step is asked on a rollout without a sandbox")
def asked_without_sandbox(ctx: Ctx) -> None:
    ctx.with_sandbox = False
    ask(ctx)


@when(parsers.parse('a step is asked with the triage label "{label}"'))
def asked_with_label(ctx: Ctx, label: str) -> None:
    ask(ctx, label)


@given("the profile turns on the verifier, which vetoes every write")
def verifier(ctx: Ctx) -> None:
    ctx.sub_agents = ("verifier",)


async def veto(
    policy: str, conversation: str, proposed: ProposedCall, usage: Usages
) -> tuple[Review, Usages]:
    del policy, conversation
    return Review(approve=False, reason=f"{proposed.name} was not confirmed"), usage


@when("the step is decided")
def decided(ctx: Ctx) -> None:
    """Through `decide_step` itself, with the verifier faked: the API's runs on a model."""
    opening = Opening(policy=POLICY, tools=TOOLS, transcript=ctx.prefix, department="retail")
    ctx.decided = asyncio.run(
        decide_step(agent(ctx), opening, intent=None, decide=scripted(ctx), verify=veto)
    )


def answer(ctx: Ctx) -> StepAnswer:
    if ctx.decided is not None:
        return ctx.decided
    assert ctx.response.status_code == 200, ctx.response.text
    return StepAnswer.model_validate(ctx.response.json())


@then(parsers.parse("the step is refused with {status:d}"))
def refused_status(ctx: Ctx, status: int) -> None:
    assert ctx.response.status_code == status, ctx.response.text
    assert "sandbox" in ctx.response.json()["detail"]


@then(parsers.parse('the step is refused with {status:d}, naming "{name}"'))
def refused_naming(ctx: Ctx, status: int, name: str) -> None:
    assert ctx.response.status_code == status, ctx.response.text
    assert ctx.response.json()["detail"].startswith(f"{name}: ")


@then(parsers.parse('the answer is the call {tool} on "{order}"'))
def answer_call(ctx: Ctx, tool: str, order: str) -> None:
    found = answer(ctx).action
    assert found.kind == "calls", answer(ctx)
    (made,) = found.calls
    assert made.name == tool
    assert made.arguments["order_id"] == order


@then(parsers.parse('the answer is the reply "{text}"'))
def answer_reply(ctx: Ctx, text: str) -> None:
    found = answer(ctx).action
    assert (found.kind, found.reply) == ("reply", text), answer(ctx)


@then(parsers.parse('the answer is refused, naming "{plugin}"'))
def answer_refused(ctx: Ctx, plugin: str) -> None:
    found = answer(ctx)
    assert found.action.kind == "refused", found
    assert plugin in found.reason, found


@then("no tool ran and no session opened")
def nothing_ran(ctx: Ctx) -> None:
    assert not ctx.opened
    assert ctx.tools.calls == []
    assert not [f for f in ctx.sandbox.frames if f["path"].endswith("/answer")]


@then("the answer reports the model's usage")
def usage_reported(ctx: Ctx) -> None:
    found = answer(ctx)
    assert [u.role for u in found.usage] == [ROLE]
    assert found.tokens == 110


@then("the model was asked twice, the second time with the reminder")
def asked_twice(ctx: Ctx) -> None:
    assert len(ctx.seen) == 2
    assert RETRY_NOTE not in ctx.seen[0].conversation
    assert RETRY_NOTE in ctx.seen[1].conversation


@then("the sandbox session was opened and closed")
def sandbox_closed(ctx: Ctx) -> None:
    assert len(ctx.sandbox.closed) == 1
    assert ctx.sandbox.sessions == {}


@then("the plugin's run hook was never called")
def run_not_called(ctx: Ctx) -> None:
    assert ctx.sandbox.hook_frames("run") == []
    assert ctx.sandbox.hook_frames("tools")


@then("resolve was delivered the returns item only")
def returns_item(ctx: Ctx) -> None:
    delivered = ctx.seen[0].delivered.get("playbook", "")
    assert "Advice for return" in delivered
    assert "Advice for cancel" not in delivered
    assert "return" in ctx.seen[0].intent
