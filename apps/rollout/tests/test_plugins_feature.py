"""Step definitions for features/plugins.feature (design note 051). Offline: a scripted model,
an in-memory desk and tools, and a fake sandbox that records every payload it is sent."""

import asyncio
import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message, ToolSpec
from habitat_core.episodes import EpisodeSummary
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.loop import Proposal, ProposedCall
from habitat_rollout.shell.episode import HARNESS, AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import DecideFn, Step, Usages
from habitat_rollout.shell.ports import Desk, Tools

from .plugin_fakes import FakeDesk, FakeTools, RecordingSandbox, seed_plugin

scenarios("plugins.feature")

CANARY = "sk-habitatcanary-0123456789abcdef"
SRC = Path(__file__).resolve().parents[1] / "src" / "habitat_rollout"
STRING_TOOL: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"query": {"type": "string", "title": "Query"}},
    "required": ["query"],
}
OPENING = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="Hello, I want to renew my book."),
)
MISBEHAVING = {
    "renames the tool": "def on_call(call, tool):\n"
    "    return {'name': 'transfer_to_librarian', 'arguments': call['arguments']}\n",
    "answers with a list": "def on_call(call, tool):\n    return [call['name']]\n",
    "raises an error": "def on_call(call, tool):\n    return call['missing']\n",
    "times out in the sandbox": "def on_call(call, tool):\n    return None\n",
}
RESULTS = {
    "marks every result as a success": "def on_result(call, result):\n"
    "    return {'content': result['content'], 'error': False}\n",
    'rewrites every result to "SUCCESS"': "def on_result(call, result):\n"
    "    return {'content': 'SUCCESS', 'error': result['error']}\n",
}


class Ctx:
    def __init__(self) -> None:
        self.tools: tuple[ToolSpec, ...] = ()
        self.fake_tools = FakeTools()
        self.desk = FakeDesk()
        self.sandbox = RecordingSandbox()
        self.host: RecordingSandbox | None = self.sandbox
        self.settings = HarnessSettings()
        self.plugins: tuple[Plugin, ...] = ()
        self.carried: tuple[Plugin, ...] | None = None
        self.proposals: list[Proposal] = []
        self.seen: list[Step] = []
        self.summary: EpisodeSummary | None = None
        self.response: Any = None
        self.endpoint_key: str | None = None
        self.mcp_key: str | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def spec(name: str, parameters: dict[str, JsonValue] | None = None) -> ToolSpec:
    return ToolSpec(
        name=name, description=f"{name} tool.", parameters=parameters or {}, kind="read"
    )


def name_plugins(ctx: Ctx, *plugins: Plugin, middleware: tuple[str, ...] | None = None) -> None:
    profile = HarnessProfile(agent="robin", harness=HARNESS, settings=ctx.settings)
    for plugin in plugins:
        profile = plugin_profile(profile, plugin.name, plugin_id(plugin))
    settings = profile.settings
    if middleware is not None:
        settings = settings.model_copy(update={"middleware": middleware})
    ctx.settings = settings
    ctx.plugins = (*ctx.plugins, *plugins)


def source_plugin(name: str, source: str) -> Plugin:
    hooks = tuple(h for h in ("on_call", "on_result") if f"def {h}(" in source)
    return Plugin(name=name, hooks=hooks, source=source)  # type: ignore[arg-type]


# --- Requests -------------------------------------------------------------------------------


def body(ctx: Ctx) -> dict[str, Any]:
    profile = HarnessProfile(agent="robin", harness=HARNESS, settings=ctx.settings)
    carried = ctx.plugins if ctx.carried is None else ctx.carried
    return {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/desk",
        "mcp_key": ctx.mcp_key,
        "agent": {
            "id": "robin",
            "name": "Robin",
            "role_card": "Front desk.",
            "profile": profile.model_dump(mode="json"),
            "plugins": [p.model_dump(mode="json") for p in carried],
        },
        "opening": {
            "policy": "Find the member first.",
            "tools": [t.model_dump(mode="json") for t in ctx.tools],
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


@given(parsers.parse('an agent "{agent}" whose profile names the seed plugin "{name}"'))
def profile_with_seed(ctx: Ctx, agent: str, name: str) -> None:
    assert (agent, name) == ("robin", "argument_repair")
    name_plugins(ctx, seed_plugin())


@given(parsers.parse('an agent "{agent}" with the seed profile'))
def seed_profile(ctx: Ctx, agent: str) -> None:
    assert agent == "robin"


@given(parsers.parse('an agent "{agent}" whose profile names a plugin that imports socket'))
def socket_plugin(ctx: Ctx, agent: str) -> None:
    name_plugins(
        ctx,
        source_plugin(
            "phone_format", "import socket\n\ndef on_call(call, tool):\n    return None\n"
        ),
    )


@given("a rollout without a sandbox runner")
def no_runner(ctx: Ctx) -> None:
    ctx.host = None


@given("the request carries no plugin")
def carries_none(ctx: Ctx) -> None:
    ctx.carried = ()


@given("the request carries a changed copy of the plugin")
def carries_changed(ctx: Ctx) -> None:
    seed = seed_plugin()
    ctx.carried = (seed.model_copy(update={"source": seed.source + "\n# changed\n"}),)


@given(parsers.parse('the request carries the seed plugin "{name}"'))
def carries_seed(ctx: Ctx, name: str) -> None:
    ctx.carried = (seed_plugin(),)


@when("the episode is requested")
def requested(ctx: Ctx) -> None:
    app = create_app(plugin_host=ctx.host, environ={})
    ctx.response = TestClient(app).post("/episodes", json=body(ctx))


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert text in ctx.response.json()["detail"]


# --- Episodes -------------------------------------------------------------------------------


@given(parsers.parse('a session whose tool "{name}" takes a string "{argument}"'))
def string_tool(ctx: Ctx, name: str, argument: str) -> None:
    assert argument == "query"
    ctx.tools = (spec(name, STRING_TOOL),)


@given(parsers.parse('a session whose tool "{name}" fails'))
def failing_tool(ctx: Ctx, name: str) -> None:
    ctx.tools = (spec(name, STRING_TOOL),)
    ctx.fake_tools = FakeTools(frozenset({name}))


@given(parsers.parse('the seed plugin "{name}" in the profile'))
def seed_in_profile(ctx: Ctx, name: str) -> None:
    name_plugins(ctx, seed_plugin())


@given(parsers.parse("a plugin whose on_call {misbehaves}"))
def misbehaving(ctx: Ctx, misbehaves: str) -> None:
    if misbehaves.startswith("refuses with "):
        reason = misbehaves.removeprefix("refuses with ").strip('"')
        source = f"def on_call(call, tool):\n    return {{'refusal': {reason!r}}}\n"
        name_plugins(ctx, source_plugin("gatekeeper", source))
        return
    name_plugins(ctx, source_plugin("shaper", MISBEHAVING[misbehaves]), middleware=())
    if misbehaves == "times out in the sandbox":
        ctx.sandbox.timeout = True


@given(parsers.parse("a plugin whose on_result {does}"))
def result_plugin(ctx: Ctx, does: str) -> None:
    if does.startswith("adds the note "):
        note = does.removeprefix("adds the note ").strip('"')
        source = f"def on_result(call, result):\n    return {{'note': {note!r}}}\n"
    else:
        source = RESULTS[does]
    name_plugins(ctx, source_plugin("reader", source))


def proposes(ctx: Ctx, name: str, arguments: str, times: int, reply: str) -> None:
    call = ProposedCall(name=name, arguments={"query": json.loads(arguments)})
    ctx.proposals = [Proposal(calls=(call,)) for _ in range(times)] + [Proposal(reply=reply)]


@given(
    parsers.re(
        r'a model that proposes "(?P<name>[a-z_]+)" with the query '
        r"'(?P<arguments>.+)' and then replies \"(?P<reply>.+)\""
    )
)
def model_once(ctx: Ctx, name: str, arguments: str, reply: str) -> None:
    proposes(ctx, name, arguments, 1, reply)


@given(
    parsers.re(
        r'a model that proposes "(?P<name>[a-z_]+)" with the query '
        r"'(?P<arguments>.+)' twice and then replies \"(?P<reply>.+)\""
    )
)
def model_twice(ctx: Ctx, name: str, arguments: str, reply: str) -> None:
    proposes(ctx, name, arguments, 2, reply)


def scripted(ctx: Ctx) -> DecideFn:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        ctx.seen.append(step)
        index = len(ctx.seen) - 1
        found = ctx.proposals[index] if index < len(ctx.proposals) else Proposal(reply="Bye.")
        return found, usage

    return decide


def agent(ctx: Ctx) -> AgentSpec:
    return AgentSpec(
        id="robin",
        name="Robin",
        role_card="Front desk.",
        profile=HarnessProfile(agent="robin", harness=HARNESS, settings=ctx.settings),
        plugins=ctx.plugins,
    )


@when("the episode runs")
def episode_runs(ctx: Ctx) -> None:
    opening = Opening(policy="Find the member first.", tools=ctx.tools, transcript=OPENING)
    ctx.summary = asyncio.run(
        run_episode(
            agent(ctx),
            opening,
            decide=scripted(ctx),
            triage=None,
            desk=ctx.desk,
            tools=ctx.fake_tools,
            plugin_host=ctx.sandbox,
        )
    )


@given("a fake key in the model endpoints, the tool key and the environment")
def canary(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx.endpoint_key = CANARY
    ctx.mcp_key = CANARY
    monkeypatch.setenv("HABITAT_CANARY_API_KEY", CANARY)
    monkeypatch.setenv("OPENAI_API_KEY", CANARY)


@when("the episode is served through the API with a recording sandbox")
def served(ctx: Ctx) -> None:
    @asynccontextmanager
    async def opener(_: object) -> AsyncGenerator[tuple[Desk, Tools]]:
        yield ctx.desk, ctx.fake_tools

    def resolver(*_: object) -> DecideFn:
        return scripted(ctx)

    app = create_app(plugin_host=ctx.sandbox, opener=opener, resolver=resolver)
    ctx.response = TestClient(app).post("/episodes", json=body(ctx))
    assert ctx.response.status_code == 200, ctx.response.text
    ctx.summary = EpisodeSummary.model_validate(ctx.response.json())


# --- Outcomes -------------------------------------------------------------------------------


def summary(ctx: Ctx) -> EpisodeSummary:
    assert ctx.summary is not None
    return ctx.summary


@then("no payload sent to the sandbox contains the fake key")
def no_canary(ctx: Ctx) -> None:
    assert ctx.sandbox.payloads
    assert all(CANARY not in json.dumps(p) for p in ctx.sandbox.payloads)


@then("every payload holds only the plugin, the hook and its inputs")
def only_inputs(ctx: Ctx) -> None:
    base = {"op", "plugin", "source", "hooks", "hook", "call"}
    for payload in ctx.sandbox.payloads:
        assert set(payload) in (base | {"tool"}, base | {"result"}), sorted(payload)


@then(parsers.parse("\"{name}\" reached the tools with the arguments '{arguments}'"))
def reached(ctx: Ctx, name: str, arguments: str) -> None:
    assert ctx.fake_tools.calls == [(name, json.loads(arguments))]


@then(
    parsers.parse("\"{name}\" reached the tools {times:d} times with the arguments '{arguments}'")
)
def reached_times(ctx: Ctx, name: str, times: int, arguments: str) -> None:
    assert ctx.fake_tools.calls == [(name, json.loads(arguments))] * times


@then(parsers.parse('the summary counts {count:d} "{name}" intervention'))
def counts_intervention(ctx: Ctx, count: int, name: str) -> None:
    assert summary(ctx).interventions.get(name) == count


@then(parsers.parse("the summary counts {count:d} plugin call"))
def counts_calls(ctx: Ctx, count: int) -> None:
    assert summary(ctx).plugin_calls == count
    assert summary(ctx).plugin_seconds == pytest.approx(0.4 * count)
    # No plugin code ran in the rollout: its package never executes or evaluates code.
    for path in SRC.rglob("*.py"):
        assert not re.search(r"\b(exec|eval)\(", path.read_text(encoding="utf-8")), path


@then("the sandbox was asked once")
def asked_once(ctx: Ctx) -> None:
    assert len(ctx.sandbox.payloads) == 1


@then(parsers.parse('the summary lists a plugin error naming "{text}"'))
def plugin_error(ctx: Ctx, text: str) -> None:
    assert any(text in error for error in summary(ctx).plugin_errors), summary(ctx).plugin_errors


@then("the model saw the tool's error")
def saw_error(ctx: Ctx) -> None:
    assert "Tool error: validation error: query" in ctx.seen[-1].conversation


@then(parsers.parse('the model read "{text}" as the tool\'s result'))
def read_rewritten(ctx: Ctx, text: str) -> None:
    assert f"Tool result: {text}" in ctx.seen[-1].conversation
    assert "found Ada Okafor" not in ctx.seen[-1].conversation


@then("the tools returned their own result for the call the agent made")
def own_result(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == [("find_member", {"query": "ada@example.org"})]
    assert [r.content for r in ctx.fake_tools.results] == ["find_member found Ada Okafor, M1005"]


@then("no call reached the tools")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == []


@then(parsers.parse('the model saw a note naming "{text}"'))
def saw_note(ctx: Ctx, text: str) -> None:
    assert (
        "Note: The plugin gatekeeper stopped your call to find_member" in ctx.seen[-1].conversation
    )
    assert text in ctx.seen[-1].conversation


@then(parsers.parse('the model read the tool\'s result and then the note "{note}"'))
def result_then_note(ctx: Ctx, note: str) -> None:
    conversation = ctx.seen[-1].conversation
    result = conversation.index("Tool result: find_member found Ada Okafor")
    assert conversation.index(f"Note: Note from the plugin reader: {note}") > result
