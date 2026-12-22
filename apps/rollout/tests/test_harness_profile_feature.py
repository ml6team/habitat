"""Step definitions for features/harness_profile.feature (design note 041). Offline: a scripted
model and verifier, an in-memory desk and tools, DSPy's chat adapter without a model."""

import asyncio
import json
from collections.abc import Callable
from typing import Any, cast

import dspy
import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message, ToolResult, ToolSpec
from habitat_core.episodes import EpisodeSummary, Usage, Veto
from habitat_core.harness import HarnessProfile, HarnessSettings
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.harness import UNREADABLE, Review, offered_tools
from habitat_rollout.core.loop import (
    CHECKLIST_NOTE,
    LOOKUP_NOTE,
    RETRY_NOTE,
    LoopSettings,
    Proposal,
    ProposedCall,
    follow_note,
    plan_note,
    settings_of,
)
from habitat_rollout.shell.episode import HARNESS, AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import (
    FOLLOW,
    Resolve,
    Step,
    Usages,
    dspy_tools,
    make_verifier,
    resolve_predictor,
)
from habitat_rollout.shell.ports import Exchange

scenarios("harness_profile.feature")

ROLE = "agent.ava.resolve"
OPENING = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="Hello, I need help with an order."),
)


class FakeDesk:
    def __init__(self, answers: list[Exchange]) -> None:
        self.answers = answers
        self.heard: list[str] = []

    async def say(self, content: str) -> Exchange:
        self.heard.append(content)
        if self.answers:
            return self.answers.pop(0)
        return Exchange(turns=(), ended=True, termination="customer_stop")

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class FakeTools:
    def __init__(self, failing: frozenset[str] = frozenset()) -> None:
        self.failing = failing
        self.calls: list[tuple[str, dict[str, JsonValue]]] = []

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        self.calls.append((name, arguments))
        if name in self.failing:
            return ToolResult(call_id=call_id, content="validation error: query", error=True)
        return ToolResult(call_id=call_id, content=f"{name} ok")


Script = Callable[[int, Step], Proposal]


class Ctx:
    def __init__(self) -> None:
        self.tools: tuple[ToolSpec, ...] = ()
        self.settings: HarnessSettings | None = None
        self.script: Script = lambda i, s: Proposal(reply="Goodbye")
        self.desk = FakeDesk([])
        self.fake_tools = FakeTools()
        self.seen: list[Step] = []
        self.summary: EpisodeSummary | None = None
        self.veto_reason: str | None = None
        self.reviewed: list[str] = []
        self.offered: tuple[ToolSpec, ...] = ()
        self.agent = "ava"
        self.harness = HARNESS
        self.profile: dict[str, Any] | None = None
        self.response: Any = None
        self.instructions = ""
        self.messages: list[dict[str, Any]] = []
        self.processes: tuple[Any, ...] = ()
        self.approved: bool | None = None
        self.review: Review | None = None
        self.unreadable = False
        self.compared: dict[str, Any] = {}
        self.planned: tuple[str, ...] | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def spec(name: str, kind: str = "read", parameters: dict[str, JsonValue] | None = None) -> ToolSpec:
    return ToolSpec.model_validate(
        {"name": name, "description": f"{name} tool.", "parameters": parameters or {}, "kind": kind}
    )


def with_settings(ctx: Ctx, **values: object) -> None:
    current = ctx.settings.model_dump() if ctx.settings else {}
    ctx.settings = HarnessSettings.model_validate({**current, **values})


# --- Sessions and profiles ------------------------------------------------------------------


@given(parsers.parse('a session whose tools are "{first}" and "{second}"'))
def session_tools(ctx: Ctx, first: str, second: str) -> None:
    ctx.tools = (spec(first), spec(second), spec("lookup_own_account").model_copy(
        update={"side": "customer"}))  # fmt: skip


@given(parsers.parse('a session whose tools are "{read}" and the write "{write}"'))
def session_with_write(ctx: Ctx, read: str, write: str) -> None:
    ctx.tools = (spec(read), spec(write, "write"))


@given(parsers.parse('a session whose tool "{name}" takes a string "{argument}"'))
def string_tool(ctx: Ctx, name: str, argument: str) -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {argument: {"type": "string", "title": argument.title()}},
        "required": [argument],
    }
    ctx.tools = (spec(name, parameters=schema),)


@given(parsers.parse('a session whose tool "{name}" takes an integer "{argument}"'))
def integer_tool(ctx: Ctx, name: str, argument: str) -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {argument: {"type": "integer"}},
        "required": [argument],
    }
    ctx.tools = (spec(name, parameters=schema),)


@then(parsers.parse("the model saw the note to look things up first {times:d} times"))
def lookup_notes(ctx: Ctx, times: int) -> None:
    assert ctx.seen[-1].conversation.count("You have not called any tool yet") == times


@then(parsers.parse('the note names "{named}" and not "{other}"'))
def note_names(ctx: Ctx, named: str, other: str) -> None:
    notes = [
        line for line in ctx.seen[-1].conversation.splitlines() if "not called any tool" in line
    ]
    assert notes
    assert all(named in line and other not in line for line in notes)
    assert LOOKUP_NOTE not in ctx.seen[-1].conversation


@then(parsers.parse('the summary counts {count:d} interventions by "{name}"'))
def counts_many(ctx: Ctx, count: int, name: str) -> None:
    assert summary(ctx).interventions == {name: count}


@then(parsers.parse('the summary counts {first:d} interventions by "{a}" and {second:d} by "{b}"'))
def counts_two(ctx: Ctx, first: int, a: str, second: int, b: str) -> None:
    assert summary(ctx).interventions == {a: first, b: second}


@given("a profile with the planner")
def with_planner(ctx: Ctx) -> None:
    with_settings(ctx, sub_agents=["planner"])


@given(parsers.parse('a profile with the planner and the middleware "{name}"'))
def planner_and_middleware(ctx: Ctx, name: str) -> None:
    with_settings(ctx, sub_agents=["planner"], middleware=["loop_guard", name])


@given(parsers.parse('a planner that plans "{names}"'))
def plans(ctx: Ctx, names: str) -> None:
    ctx.planned = tuple(name.strip() for name in names.split(","))


@given(parsers.parse('a model that replies, calls "{name}", then replies "{reply}" every step'))
def reply_call_reply(ctx: Ctx, name: str, reply: str) -> None:
    def script(i: int, s: Step) -> Proposal:
        if i == 0:
            return Proposal(reply="Which order is it?")
        if i == 1:
            return Proposal(calls=(ProposedCall(name=name, arguments={"order": "W1"}),))
        return Proposal(reply=reply)

    ctx.script = script


@then("the model saw no plan")
def no_plan(ctx: Ctx) -> None:
    assert all("Your plan:" not in step.conversation for step in ctx.seen)


@then(parsers.parse('the model saw the plan "{text}"'))
def saw_plan(ctx: Ctx, text: str) -> None:
    assert ctx.seen[0].conversation.count(text) == 1
    assert text == plan_note(("find_order", "cancel_order"))


@then(parsers.parse('the model saw notes naming the planned tools "{first}" then "{second}"'))
def follow_notes(ctx: Ctx, first: str, second: str) -> None:
    conversation = ctx.seen[-1].conversation
    assert conversation.index(follow_note(first)) < conversation.index(follow_note(second))
    assert conversation.count(follow_note(first)) == 1
    assert conversation.count(follow_note(second)) == 1


@then("the summary counts no intervention")
def no_intervention(ctx: Ctx) -> None:
    assert summary(ctx).interventions == {}


@given(parsers.parse('a session whose tool "{name}" fails'))
def failing_tool(ctx: Ctx, name: str) -> None:
    ctx.tools = (spec(name),)
    ctx.fake_tools = FakeTools(frozenset({name}))


@given(parsers.parse('a profile that hides "{name}"'))
def hides(ctx: Ctx, name: str) -> None:
    with_settings(ctx, hidden_tools=[name])


@given(parsers.parse("a profile with a step limit of {steps:d} and every middleware on"))
def every_middleware(ctx: Ctx, steps: int) -> None:
    with_settings(
        ctx,
        max_steps=steps,
        middleware=["argument_repair", "end_checklist", "loop_guard", "retry_before_reply"],
    )


@given(parsers.parse("a profile with a step limit of {steps:d} and no middleware"))
def no_middleware(ctx: Ctx, steps: int) -> None:
    with_settings(ctx, max_steps=steps, middleware=[])


@given(parsers.parse('a profile with the middleware "{name}"'))
def one_middleware(ctx: Ctx, name: str) -> None:
    with_settings(ctx, middleware=["loop_guard", name])


@given("a profile with the verifier")
def with_verifier(ctx: Ctx) -> None:
    with_settings(ctx, sub_agents=["verifier"])


@given(parsers.parse('a profile with the note "{note}" for "{name}" and a note for "{other}"'))
def with_notes(ctx: Ctx, note: str, name: str, other: str) -> None:
    with_settings(ctx, tool_notes={name: note, other: "Refund everything."})


# --- Scripted models ------------------------------------------------------------------------


@given(
    parsers.parse('a model that proposes "{name}" with order "{order}" and then replies "{reply}"')
)
def call_then_reply(ctx: Ctx, name: str, order: str, reply: str) -> None:
    ctx.script = lambda i, s: (
        Proposal(calls=(ProposedCall(name=name, arguments={"order": order}),))
        if i == 0
        else Proposal(reply=reply)
    )


@given(parsers.parse('a model that proposes "{name}" with a new order every step'))
def new_calls(ctx: Ctx, name: str) -> None:
    ctx.script = lambda i, s: Proposal(
        calls=(ProposedCall(name=name, arguments={"order": f"W{i}"}),)
    )


@given(parsers.parse('a model that proposes "{name}" with order "{order}" every step'))
def same_call(ctx: Ctx, name: str, order: str) -> None:
    ctx.script = lambda i, s: Proposal(calls=(ProposedCall(name=name, arguments={"order": order}),))


@given(
    parsers.parse(
        'a model that proposes "{name}" with the query \'{query}\' and then replies "{reply}"'
    )
)
def query_then_reply(ctx: Ctx, name: str, query: str, reply: str) -> None:
    value: JsonValue = json.loads(query)
    ctx.script = lambda i, s: (
        Proposal(calls=(ProposedCall(name=name, arguments={"query": value}),))
        if i == 0
        else Proposal(reply=reply)
    )


@given(parsers.parse('a model that calls "{first}", then "{second}", then replies "{reply}"'))
def two_calls(ctx: Ctx, first: str, second: str, reply: str) -> None:
    def script(i: int, s: Step) -> Proposal:
        if i == 0:
            return Proposal(calls=(ProposedCall(name=first, arguments={"order": "W1"}),))
        if i == 1:
            return Proposal(calls=(ProposedCall(name=second, arguments={"order": "W1"}),))
        return Proposal(reply=reply)

    ctx.script = script


@given(parsers.parse('a model that calls "{name}" and then replies "{reply}" every step'))
def call_then_replies(ctx: Ctx, name: str, reply: str) -> None:
    ctx.script = lambda i, s: (
        Proposal(calls=(ProposedCall(name=name, arguments={"query": "ada"}),))
        if i == 0
        else Proposal(reply=reply)
    )


@given(parsers.parse('a model that replies "{reply}" every step'))
def replies_always(ctx: Ctx, reply: str) -> None:
    ctx.script = lambda i, s: Proposal(reply=reply)


@given(parsers.parse('a customer who answers "{answer}" twice and then stops'))
def answers_twice(ctx: Ctx, answer: str) -> None:
    said = Exchange(turns=(Message(role="customer", content=answer),), ended=False)
    ctx.desk = FakeDesk([said, said, Exchange(turns=(), ended=True, termination="customer_stop")])


@given(parsers.parse('a verifier that vetoes every write because "{reason}"'))
def vetoing(ctx: Ctx, reason: str) -> None:
    ctx.veto_reason = reason


@given("a verifier whose answers cannot be read")
def unreadable(ctx: Ctx) -> None:
    ctx.unreadable = True


# --- Running ----------------------------------------------------------------------------


def profile_of(ctx: Ctx) -> HarnessProfile | None:
    if ctx.settings is None:
        return None
    return HarnessProfile(agent="ava", harness=HARNESS, settings=ctx.settings)


def episode(ctx: Ctx, profile: HarnessProfile | None) -> EpisodeSummary:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        index = len(ctx.seen)
        ctx.seen.append(step)
        prior = usage.get(ROLE, Usage(role=ROLE, calls=0, input_tokens=0, output_tokens=0))
        counted = prior.model_copy(
            update={"calls": prior.calls + 1, "input_tokens": prior.input_tokens + 10}
        )
        return ctx.script(index, step), {**usage, ROLE: counted}

    async def verify(
        policy: str, conversation: str, call: ProposedCall, usage: Usages
    ) -> tuple[Review, Usages]:
        ctx.reviewed.append(call.name)
        if ctx.unreadable:
            return UNREADABLE, usage
        if ctx.veto_reason is None:
            return Review(approve=True), usage
        return Review(approve=False, reason=ctx.veto_reason), usage

    async def planner(
        policy: str, conversation: str, tools: tuple[ToolSpec, ...], usage: Usages
    ) -> tuple[tuple[str, ...], Usages]:
        return ctx.planned or (), usage

    opening = Opening(policy="Be kind.", tools=ctx.tools, transcript=OPENING)
    agent = AgentSpec(id="ava", name="Ava", role_card="Retail agent.", profile=profile)
    return asyncio.run(
        run_episode(
            agent,
            opening,
            decide=decide,
            triage=None,
            desk=ctx.desk,
            tools=ctx.fake_tools,
            verify=verify,
            plan=planner if ctx.planned is not None else None,
        )
    )


@when("the episode runs")
def runs(ctx: Ctx) -> None:
    profile = profile_of(ctx)
    ctx.offered = offered_tools(ctx.tools, profile.settings if profile else HarnessSettings())
    ctx.summary = episode(ctx, profile)


def summary(ctx: Ctx) -> EpisodeSummary:
    assert ctx.summary is not None
    return ctx.summary


@then(parsers.parse('"{name}" is not among the offered tools'))
def not_offered(ctx: Ctx, name: str) -> None:
    assert name not in {t.name for t in ctx.offered}


@then("no call reached the tools")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == []


@then(parsers.parse('the model saw an error observation naming "{name}"'))
def saw_error(ctx: Ctx, name: str) -> None:
    assert f"Note: Error: no tool named {name}" in ctx.seen[1].conversation


@then(parsers.parse('the episode ended with "{reason}"'))
def ended_with(ctx: Ctx, reason: str) -> None:
    assert summary(ctx).termination == reason


@then(parsers.parse("{count:d} calls reached the tools"))
def count_calls(ctx: Ctx, count: int) -> None:
    assert len(ctx.fake_tools.calls) == count


@then(parsers.parse("\"{name}\" reached the tools with the arguments '{arguments}'"))
def reached_with(ctx: Ctx, name: str, arguments: str) -> None:
    assert ctx.fake_tools.calls == [(name, json.loads(arguments))]


@then(parsers.parse('"{name}" reached the tools once'))
def reached_once(ctx: Ctx, name: str) -> None:
    assert [n for n, _ in ctx.fake_tools.calls] == [name]


@then(parsers.parse('the model saw a note naming "{text}"'))
def saw_note(ctx: Ctx, text: str) -> None:
    assert any("Note: " in s.conversation and text in s.conversation for s in ctx.seen)


@then(parsers.parse('the verifier reviewed "{name}" only'))
def reviewed_only(ctx: Ctx, name: str) -> None:
    assert ctx.reviewed == [name]


@then(parsers.parse('the summary counts {count:d} intervention by "{name}"'))
def counts(ctx: Ctx, count: int, name: str) -> None:
    assert summary(ctx).interventions == {name: count}


@then("the model saw the reminder to retry once")
def reminder_once(ctx: Ctx) -> None:
    assert ctx.seen[-1].conversation.count(RETRY_NOTE) == 1


@then(parsers.parse('the customer heard "{text}"'))
def heard(ctx: Ctx, text: str) -> None:
    assert ctx.desk.heard == [text]


@then("the model saw the checklist once")
def checklist_once(ctx: Ctx) -> None:
    assert ctx.seen[-1].conversation.count(CHECKLIST_NOTE) == 1
    assert summary(ctx).interventions == {"end_checklist": 1}


@then(parsers.parse('the customer heard "{text}" {times:d} times'))
def heard_times(ctx: Ctx, text: str, times: int) -> None:
    assert ctx.desk.heard == [text] * times


# --- The API: profiles that do not fit the agent -----------------------------------------


@given(parsers.parse('an agent "{agent}" on the harness "{harness}"'))
def an_agent(ctx: Ctx, agent: str, harness: str) -> None:
    ctx.agent, ctx.harness = agent, harness


@given(parsers.parse('a profile of "{owner}"'))
def profile_of_owner(ctx: Ctx, owner: str) -> None:
    ctx.profile = HarnessProfile(agent=owner, harness=ctx.harness).model_dump(mode="json")


@given(parsers.parse('a profile of "{owner}" for the harness "{harness}"'))
def profile_for_harness(ctx: Ctx, owner: str, harness: str) -> None:
    ctx.profile = HarnessProfile(agent=owner, harness=harness).model_dump(mode="json")


@when("the episode is requested")
def requested(ctx: Ctx) -> None:
    body = {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/retail",
        "agent": {
            "id": ctx.agent,
            "name": "Ava",
            "role_card": "An agent.",
            "harness": ctx.harness,
            "modules": ["resolve"],
            "profile": ctx.profile,
        },
        "opening": {"policy": "Be kind.", "tools": [], "transcript": []},
        "models": {
            "resolve": {
                "role": ROLE,
                "model": f"openai/{ROLE}",
                "base_url": "http://gateway.invalid",
                "governed": True,
            }
        },
    }
    ctx.response = TestClient(create_app()).post("/episodes", json=body)


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.response.status_code == 422
    assert text in ctx.response.text


# --- The verifier on a model that does not answer in its fields ---------------------------


@given("a verifier model that answers with text that is not its fields")
def garbled_verifier(ctx: Ctx) -> None:
    ctx.compared["lm"] = dspy.utils.DummyLM([{"nonsense": "?"}] * 4)


@when(parsers.parse('it reviews the write "{name}"'))
def reviews(ctx: Ctx, name: str) -> None:
    from habitat_core.domain import ModelEndpoint

    endpoint = ModelEndpoint(role=ROLE, model="dummy", base_url="http://x", governed=False)
    verify = make_verifier(endpoint, lm=ctx.compared["lm"])

    async def review() -> tuple[Review, Usages]:
        return await verify("Be kind.", "Customer: hi", ProposedCall(name=name), {})

    ctx.review, _ = asyncio.run(review())


@then("the write is vetoed as unreadable")
def vetoed_unreadable(ctx: Ctx) -> None:
    assert ctx.review is not None
    assert ctx.review.approve is False
    assert ctx.review.readable is False
    assert "could not be read" in ctx.review.reason


@then(parsers.parse('the summary records a veto of "{name}" for "{reason}"'))
def records_veto(ctx: Ctx, name: str, reason: str) -> None:
    assert summary(ctx).vetoes == (Veto(tool=name, reason=reason),)


@then(parsers.parse('the summary records a veto of "{name}" whose answer could not be read'))
def records_unreadable(ctx: Ctx, name: str) -> None:
    (veto,) = summary(ctx).vetoes
    assert (veto.tool, veto.readable) == (name, False)
    assert "could not be read" in veto.reason
    dumped = summary(ctx).model_dump(mode="json")
    assert dumped["vetoes"] == [veto.model_dump(mode="json")]


# --- Instruction placement, through DSPy's own adapter -----------------------------------


def signature_of(predictor: dspy.Predict) -> type[dspy.Signature]:
    return cast(type[dspy.Signature], predictor.signature)


def _tools() -> list[dspy.Tool]:
    return dspy_tools((spec("find_order"),))


RESOLVE_INPUTS: dict[str, Any] = {
    "role_card": "Retail agent.",
    "policy": "POLICY TEXT",
    "lessons": "none",
    "intent": "cancel an order",
    "conversation": "CONVERSATION TEXT",
}


@given(parsers.parse('the resolve instructions "{text}"'))
@given(parsers.parse('the triage instructions "{text}"'))
def instructions(ctx: Ctx, text: str) -> None:
    ctx.instructions = text


def format_resolve(instructions: str | None, placement: str) -> list[dict[str, Any]]:
    from habitat_rollout.shell.modules import placement_inputs

    predictor = resolve_predictor(instructions, placement)  # type: ignore[arg-type]
    text = instructions or str(signature_of(resolve_predictor(None)).instructions)
    inputs = {**RESOLVE_INPUTS, "tools": _tools(), **placement_inputs(text, placement)}  # type: ignore[arg-type]
    return dspy.ChatAdapter().format(signature_of(predictor), demos=[], inputs=inputs)


@when(parsers.parse('the resolve prompt is formatted with the instructions at "{placement}"'))
def format_resolve_prompt(ctx: Ctx, placement: str) -> None:
    ctx.messages = format_resolve(ctx.instructions, placement)


@when(
    parsers.parse('the triage prompt is built for a profile with the instructions at "{placement}"')
)
def build_triage_prompt(ctx: Ctx, placement: str) -> None:
    """Through the rollout's own triage call, with a completion that records its messages."""
    from habitat_core.domain import ModelEndpoint
    from habitat_core.triage import Process

    from habitat_rollout.shell.triage import make_triage

    seen: list[tuple[Any, ...]] = []

    def complete(
        endpoint: ModelEndpoint, messages: tuple[Any, ...]
    ) -> tuple[str, dict[str, Any], tuple[str, ...]]:
        seen.append(messages)
        return "renew", {}, ()

    processes = (Process(label="renew", description="Renew a loan."),)
    endpoint = ModelEndpoint(
        role="agent.ava.triage", model="m", base_url="http://x", governed=False
    )
    triage = make_triage(endpoint, ctx.instructions, processes, complete)
    asyncio.run(triage(OPENING, {}))  # type: ignore[arg-type]
    ctx.messages = [m.model_dump() for m in seen[0]]
    ctx.processes = processes
    assert placement == "last_turn"


def _yes(text: str) -> bool:
    assert text in ("yes", "no")
    return text == "yes"


@then(parsers.parse("the instructions are in the system message: {answer}"))
def in_system(ctx: Ctx, answer: str) -> None:
    system = ctx.messages[0]
    assert system["role"] == "system"
    assert (ctx.instructions in system["content"]) == _yes(answer)


@then(
    parsers.parse(
        "the instructions follow the conversation and the tools in the last user message: {answer}"
    )
)
def in_last_turn(ctx: Ctx, answer: str) -> None:
    last = ctx.messages[-1]
    assert last["role"] == "user"
    content = last["content"]
    found = ctx.instructions in content
    assert found == _yes(answer)
    if found:
        position = content.index(ctx.instructions)
        assert content.index("CONVERSATION TEXT") < position
        assert content.index("[[ ## tools ## ]]") < position
        assert content.index("Respond with the corresponding output fields") > position


@then("it is the trained triage prompt for those instructions")
def trained_prompt(ctx: Ctx) -> None:
    from habitat_core.triage import triage_messages

    expected = triage_messages(ctx.instructions, ctx.processes, OPENING)
    assert ctx.messages == [m.model_dump() for m in expected]
    assert FOLLOW not in str(ctx.messages)


# --- Tool notes ----------------------------------------------------------------------------


@when("the tools are offered")
def tools_offered(ctx: Ctx) -> None:
    assert ctx.settings is not None
    ctx.offered = offered_tools(ctx.tools, ctx.settings)


def description(ctx: Ctx, name: str) -> str:
    return next(t.description for t in ctx.offered if t.name == name)


@then(parsers.parse('the description of "{name}" ends with "{note}"'))
def ends_with(ctx: Ctx, name: str, note: str) -> None:
    assert description(ctx, name).startswith(f"{name} tool.")
    assert description(ctx, name).endswith(note)


@then(parsers.parse('the description of "{name}" is unchanged'))
def unchanged(ctx: Ctx, name: str) -> None:
    assert description(ctx, name) == f"{name} tool."


# --- The default profile is today's harness ------------------------------------------------


@when("the default profile and no profile are compared")
def compare(ctx: Ctx) -> None:
    ctx.settings = HarnessSettings()


@then("the resolve prompts are identical to the harness's own")
def same_prompts(ctx: Ctx) -> None:
    defaults = HarnessSettings()
    inputs = {**RESOLVE_INPUTS, "tools": _tools()}
    adapter = dspy.ChatAdapter()
    for instructions in (None, "Quote the order id with its #."):
        # Phase 4's construction, written out, not the code under test.
        today = Resolve.with_instructions(instructions) if instructions else Resolve
        profiled = signature_of(resolve_predictor(instructions, defaults.instructions_at))
        assert adapter.format(profiled, demos=[], inputs=inputs) == adapter.format(
            today, demos=[], inputs=inputs
        )


@then("the offered tools are the session's agent-side tools, unchanged")
def same_tools(ctx: Ctx) -> None:
    offered = offered_tools(ctx.tools, HarnessSettings())
    assert offered == tuple(t for t in ctx.tools if t.side == "agent")

    def shown(tools: list[dspy.Tool]) -> list[tuple[object, object, object]]:
        return [(t.name, str(t.desc), t.args) for t in tools]

    assert shown(dspy_tools(offered)) == shown(dspy_tools(ctx.tools))


@then("the loop settings are a step budget of 40 and a guard of 3 repeats")
def same_loop(ctx: Ctx) -> None:
    assert settings_of(HarnessSettings()) == LoopSettings()
    assert (LoopSettings().max_steps, LoopSettings().repeat_limit) == (40, 3)


@then("a scripted episode makes the same calls and the same summary under both")
def same_episode(ctx: Ctx) -> None:
    def script(i: int, s: Step) -> Proposal:
        if i < 2:
            return Proposal(calls=(ProposedCall(name="find_order", arguments={"order": "W1"}),))
        return Proposal(reply="Your order is on its way. Anything else?")

    outcomes: list[tuple[object, ...]] = []
    for profile in (None, HarnessProfile(agent="ava", harness=HARNESS)):
        ctx.seen, ctx.fake_tools, ctx.script = [], FakeTools(), script
        ctx.desk = FakeDesk([Exchange(turns=(), ended=True, termination="customer_stop")])
        found = episode(ctx, profile)
        outcomes.append(
            (found, tuple(ctx.fake_tools.calls), tuple(s.conversation for s in ctx.seen))
        )
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0].interventions == {}  # type: ignore[union-attr]


# --- The seed --------------------------------------------------------------------------------


@when(parsers.parse('the harness "{name}" is described'))
def describe(ctx: Ctx, name: str) -> None:
    ctx.response = TestClient(create_app()).get(f"/harness/{name}")


@then("it serves the default profile beside the modules")
def serves_profile(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200
    body = ctx.response.json()
    assert sorted(body["modules"]) == ["resolve", "triage"]
    assert HarnessSettings.model_validate(body["profile"]) == HarnessSettings()
