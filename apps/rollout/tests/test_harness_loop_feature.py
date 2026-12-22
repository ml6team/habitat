"""Step definitions for features/harness_loop.feature (design note 015). Offline."""

import asyncio
from collections.abc import Callable
from typing import ClassVar

import pytest
from habitat_core.domain import Message, ModelEndpoint, ToolResult, ToolSpec
from habitat_core.episodes import EpisodeSummary, Usage
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.core.loop import LoopSettings, Proposal, ProposedCall
from habitat_rollout.shell.episode import AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import Step, Usages, language_model, make_resolve
from habitat_rollout.shell.ports import Exchange

from .model_server import ModelServer, serving

scenarios("harness_loop.feature")

ROLE = "agent.ava.resolve"


class FakeDesk:
    def __init__(self, answers: list[Exchange]) -> None:
        self.answers = answers
        self.heard: list[str] = []

    async def say(self, content: str) -> Exchange:
        self.heard.append(content)
        if self.answers:
            return self.answers.pop(0)
        return Exchange(turns=(Message(role="customer", content="ok"),), ended=False)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class FakeTools:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        self.calls.append(name)
        return ToolResult(call_id=call_id, content=f"{name} ok")


Script = Callable[[int, Step], Proposal]


class Ctx:
    def __init__(self) -> None:
        self.tools: tuple[ToolSpec, ...] = ()
        self.settings = LoopSettings(max_steps=12)
        self.script: Script = lambda i, s: Proposal(reply="Goodbye")
        self.desk = FakeDesk([])
        self.fake_tools = FakeTools()
        self.seen: list[Step] = []
        self.summary: EpisodeSummary | None = None
        self.model = ""
        self.engine = ""
        self.endpoint: ModelEndpoint | None = None
        self.server = ModelServer()
        self.budget = 0
        self.proposal = Proposal()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def spec(name: str) -> ToolSpec:
    return ToolSpec(name=name, description=name, parameters={}, kind="read")


@given(parsers.parse('a session whose tools are "{first}" and "{second}"'))
def session_tools(ctx: Ctx, first: str, second: str) -> None:
    ctx.tools = (spec(first), spec(second))


@given(parsers.parse("a step budget of {steps:d}"))
def budget(ctx: Ctx, steps: int) -> None:
    ctx.settings = LoopSettings(max_steps=steps)


@given(parsers.parse('a model that proposes "{name}" and then replies "{reply}"'))
def unknown_then_reply(ctx: Ctx, name: str, reply: str) -> None:
    ctx.script = lambda i, s: (
        Proposal(calls=(ProposedCall(name=name),)) if i == 0 else Proposal(reply=reply)
    )
    ctx.desk = FakeDesk([Exchange(turns=(), ended=True, termination="customer_stop")])


@given(parsers.parse('a model that proposes "{name}" with order "{order}" every step'))
def same_call(ctx: Ctx, name: str, order: str) -> None:
    ctx.script = lambda i, s: Proposal(calls=(ProposedCall(name=name, arguments={"order": order}),))


@given(parsers.parse('a model that proposes "{name}" with a new order every step'))
def new_calls(ctx: Ctx, name: str) -> None:
    ctx.script = lambda i, s: Proposal(
        calls=(ProposedCall(name=name, arguments={"order": f"W{i}"}),)
    )


@given(
    parsers.parse(
        'a model that proposes "{name}" with order "{order}" and the reply "{reply}" together'
    )
)
def calls_and_reply(ctx: Ctx, name: str, order: str, reply: str) -> None:
    def script(i: int, s: Step) -> Proposal:
        if i == 0:
            return Proposal(
                reply=reply, calls=(ProposedCall(name=name, arguments={"order": order}),)
            )
        return Proposal(reply="Bye")

    ctx.script = script
    ctx.desk = FakeDesk([Exchange(turns=(), ended=True, termination="customer_stop")])


@given(parsers.parse('a customer who answers "{answer}" and then stops'))
def answering_customer(ctx: Ctx, answer: str) -> None:
    ctx.desk = FakeDesk(
        [
            Exchange(turns=(Message(role="customer", content=answer),), ended=False),
            Exchange(turns=(), ended=True, termination="customer_stop"),
        ]
    )


@given(parsers.parse('a model that replies "{reply}" and then calls "{name}" with order "{order}"'))
def reply_then_call(ctx: Ctx, reply: str, name: str, order: str) -> None:
    def script(i: int, s: Step) -> Proposal:
        if i == 0:
            return Proposal(reply=reply)
        if i == 1:
            return Proposal(calls=(ProposedCall(name=name, arguments={"order": order}),))
        return Proposal(reply="Thanks")

    ctx.script = script


@given("a customer who stops after the first reply")
def stopping_customer(ctx: Ctx) -> None:
    ctx.desk = FakeDesk([Exchange(turns=(), ended=True, termination="customer_stop")])


@given(parsers.parse('a model that replies "{reply}"'))
def replies(ctx: Ctx, reply: str) -> None:
    ctx.script = lambda i, s: Proposal(reply=reply)


@when("the episode runs")
def run(ctx: Ctx) -> None:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        index = len(ctx.seen)
        ctx.seen.append(step)
        prior = usage.get(ROLE, Usage(role=ROLE, calls=0, input_tokens=0, output_tokens=0))
        counted = prior.model_copy(
            update={"calls": prior.calls + 1, "input_tokens": prior.input_tokens + 10}
        )
        return ctx.script(index, step), {**usage, ROLE: counted}

    opening = Opening(
        policy="Be kind.",
        tools=ctx.tools,
        transcript=(
            Message(role="agent", content="Hi! How can I help you today?"),
            Message(role="customer", content="Hello, I need help with an order."),
        ),
        settings=ctx.settings,
    )
    agent = AgentSpec(id="ava", name="Ava", role_card="Retail agent.")
    ctx.summary = asyncio.run(
        run_episode(agent, opening, decide=decide, triage=None, desk=ctx.desk, tools=ctx.fake_tools)
    )


def summary(ctx: Ctx) -> EpisodeSummary:
    assert ctx.summary is not None
    return ctx.summary


@then("no call reached the tools")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fake_tools.calls == []


@then(parsers.parse('the model saw an error observation naming "{name}"'))
def saw_error(ctx: Ctx, name: str) -> None:
    assert f"Note: Error: no tool named {name}" in ctx.seen[1].conversation


@then(parsers.parse('the episode ended with "{reason}"'))
def ended_with(ctx: Ctx, reason: str) -> None:
    assert summary(ctx).termination == reason


@then(parsers.parse('"{name}" reached the tools once'))
def once(ctx: Ctx, name: str) -> None:
    assert ctx.fake_tools.calls == [name]


@then(parsers.parse("{count:d} calls reached the tools"))
def count_calls(ctx: Ctx, count: int) -> None:
    assert len(ctx.fake_tools.calls) == count


@then(parsers.parse('the customer never heard "{text}"'))
def never_heard(ctx: Ctx, text: str) -> None:
    assert text not in ctx.desk.heard


@given(parsers.parse('a governed endpoint for the role "{role}"'))
def governed(ctx: Ctx, role: str) -> None:
    ctx.endpoint = ModelEndpoint(
        role=role,
        model=f"openai/{role}",
        base_url="http://gateway:4000/v1",
        api_key="vk",
        governed=True,
    )


@when("its language model is built")
def build_lm(ctx: Ctx) -> None:
    assert ctx.endpoint is not None
    lm = language_model(ctx.endpoint)
    ctx.model = lm.model
    ctx.engine = str(getattr(lm, "_engine_spec", ""))


@then("it is called through LiteLLM, as the customer simulator is")
def litellm_engine(ctx: Ctx) -> None:
    assert ctx.engine == "litellm"


@then(parsers.parse('the model name is "{name}"'))
def model_name(ctx: Ctx, name: str) -> None:
    assert ctx.model == name


@then(parsers.parse('the model\'s second step saw "{text}"'))
def second_step(ctx: Ctx, text: str) -> None:
    assert f"Customer: {text}" in ctx.seen[1].conversation


@then("the episode has no termination of its own")
def no_termination(ctx: Ctx) -> None:
    assert summary(ctx).termination is None


@then(parsers.parse('the summary reports {steps:d} step and usage for "{role}"'))
def reports(ctx: Ctx, steps: int, role: str) -> None:
    assert summary(ctx).steps == steps
    assert [u.role for u in summary(ctx).usage] == [role]
    assert summary(ctx).usage[0].calls == 1


# --- Design note 124 §2: malformed calls and each call's prompt tokens -----------------------


@given(parsers.parse('a model that proposes "{name}", then nothing, then replies "{reply}"'))
def unknown_empty_reply(ctx: Ctx, name: str, reply: str) -> None:
    script = (Proposal(calls=(ProposedCall(name=name),)), Proposal(), Proposal(reply=reply))
    ctx.script = lambda i, s: script[min(i, len(script) - 1)]
    ctx.desk = FakeDesk([Exchange(turns=(), ended=True, termination="customer_stop")])


@given(parsers.parse('a model that proposes "{name}" and then replies "{reply}"'))
def known_then_reply(ctx: Ctx, name: str, reply: str) -> None:
    unknown_then_reply(ctx, name, reply)


@then(parsers.parse("the summary records {rejected:d} rejected call and {empty:d} empty step"))
def malformed(ctx: Ctx, rejected: int, empty: int) -> None:
    found = summary(ctx)
    assert (found.rejected_calls, found.empty_steps) == (rejected, empty)


@then("the summary carries no rejected call and no empty step")
def clean(ctx: Ctx) -> None:
    dumped = summary(ctx).model_dump(mode="json")
    assert "rejected_calls" not in dumped
    assert "empty_steps" not in dumped


class Folded:
    usage: ClassVar[dict[str, Usage]] = {}


@given(parsers.parse("a role that already made one timed call of {tokens:d} input tokens"))
def one_call(ctx: Ctx, tokens: int) -> None:
    from habitat_rollout.core.render import CallTiming, add_usage

    report = {"m": {"prompt_tokens": tokens, "completion_tokens": 10}}
    Folded.usage = add_usage({}, ROLE, report, CallTiming(seconds=2.0))


@when(parsers.parse("a second call of {tokens:d} input tokens is folded in with its timing"))
def second_call(ctx: Ctx, tokens: int) -> None:
    from habitat_rollout.core.render import CallTiming, add_usage

    report = {"m": {"prompt_tokens": tokens, "completion_tokens": 10}}
    Folded.usage = add_usage(Folded.usage, ROLE, report, CallTiming(seconds=0.5))


@then(parsers.parse("the role's prompts are {first:d} and {second:d}, beside two latencies"))
def prompts(ctx: Ctx, first: int, second: int) -> None:
    usage = Folded.usage[ROLE]
    assert usage.prompts == (first, second)
    assert len(usage.latencies) == 2


# --- Design note 124, amendment §5: a vLLM route's thinking budget on the call ----------------


@given(
    parsers.parse(
        "a model server and an endpoint whose parameters carry a thinking budget of {budget:d}"
    )
)
def budget_endpoint(ctx: Ctx, budget: int) -> None:
    ctx.server = ModelServer()
    ctx.budget = budget


@when("the language model is called once")
def call_once(ctx: Ctx) -> None:
    with serving(ctx.server) as server:
        endpoint = ModelEndpoint(
            role=ROLE, model=f"openai/{ROLE}", base_url=server.url, api_key="vk",
            params={"temperature": 0, "extra_body": {"thinking_token_budget": ctx.budget}},
            governed=True,
        )  # fmt: skip
        language_model(endpoint)("Hello")


@then(parsers.parse('the request body asked for "{field}" {value:d}'))
def asked_for(ctx: Ctx, field: str, value: int) -> None:
    (body,) = ctx.server.bodies
    assert body[field] == value, body


# --- A prompt over the context window (design note 130 §4) -----------------------------------

OVERFLOW: dict[str, object] = {
    "error": {
        "message": (
            "This model's maximum context length is 16384 tokens. However, you requested "
            "17210 tokens (16186 in the messages, 1024 in the completion). Please reduce the "
            "length of the messages or completion."
        ),
        "type": "BadRequestError",
        "param": None,
        "code": 400,
    }
}


@given("a model whose prompt has outgrown its context window")
def overflowing(ctx: Ctx) -> None:
    ctx.script = lambda i, s: Proposal(overflow=True)


@given("a model server that refuses every prompt as longer than its context window")
def overflow_server(ctx: Ctx) -> None:
    ctx.server = ModelServer(statuses=[400], refusal=OVERFLOW)


@when("resolve takes one step on it")
def one_step(ctx: Ctx) -> None:
    with serving(ctx.server) as server:
        endpoint = ModelEndpoint(
            role=ROLE, model=f"openai/{ROLE}", base_url=server.url, api_key="vk",
            params={"temperature": 0}, governed=True,
        )  # fmt: skip
        decide = make_resolve(endpoint, (spec("find_order"),))
        step = Step(
            role_card="Retail agent.", policy="Be kind.", intent="cancel",
            conversation="customer: cancel W1",
        )  # fmt: skip

        async def once() -> tuple[Proposal, Usages]:
            return await decide(step, {})

        ctx.proposal, _ = asyncio.run(once())


@then("the step's proposal is an overflow with no reply and no call")
def is_overflow(ctx: Ctx) -> None:
    assert ctx.proposal.overflow
    assert ctx.proposal.reply == ""
    assert ctx.proposal.calls == ()
