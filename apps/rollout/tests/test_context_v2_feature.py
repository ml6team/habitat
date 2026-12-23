"""Step definitions for features/context_v2.feature (design note 107 §3, ADR information-rule).
Offline: episodes are served through the rollout's own route with an in-memory desk and tools, a
scripted triage completion, and either a scripted resolve that records each step or the real
resolve, planner and verifier on DSPy's DummyLM, whose prompts a DSPy callback records."""

import asyncio
import re
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import dspy
import pytest
from dspy.utils.callback import BaseCallback
from fastapi.testclient import TestClient
from habitat_core.context import (
    AgentContext,
    Exemplar,
    ExemplarStep,
    Lesson,
    PlaybookItem,
    Scope,
    estimated_tokens,
    examples_text,
    items_text,
)
from habitat_core.digest import PolicyDigest, PolicyRule
from habitat_core.domain import Message, ModelEndpoint, ToolResult, ToolSpec
from habitat_core.episodes import EpisodeSummary
from habitat_core.harness import HarnessProfile, HarnessSettings
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.delivery import choose
from habitat_rollout.core.loop import Proposal, ProposedCall
from habitat_rollout.core.render import render, visible
from habitat_rollout.shell.modules import (
    FOLLOW,
    FOLLOW_DESC,
    POINTER,
    TRIAGE_INSTRUCTIONS,
    DecideFn,
    PlanCalls,
    Resolve,
    Step,
    Usages,
    Verify,
    dspy_tools,
    make_resolve,
    make_sub_agents,
    placed,
    resolve_signature,
)
from habitat_rollout.shell.ports import Desk, Exchange, Tools

scenarios("context_v2.feature")

HARNESS = "habitat.dspy_react"
ROLE = "agent.ava.resolve"
ROLE_CARD = "Retail agent."
POLICY = "Find the user first. Confirm a cancellation before making it."
TOOLS = ("find_user", "get_order", "cancel_order", "exchange_items")
PROCESSES: list[dict[str, str]] = [
    {"label": "cancel_order", "description": "Cancel a pending order."},
    {"label": "return", "description": "Return delivered items."},
]
OPENING = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="Please cancel my order #W1."),
)
RULES = (
    PolicyRule(
        id="R1",
        kind="precondition",
        text="Find the user before changing an order.",
        clauses=("policy.1",),
    ),
    PolicyRule(
        id="R2",
        kind="confirmation",
        text="Confirm a cancellation with the customer first.",
        clauses=("policy.2",),
    ),
)
INSTRUCTIONS = {
    "triage": "Name the customer's need.",
    "resolve": "Always quote the order id with its #.",
}
RESOLVE_ANSWER: dict[str, Any] = {"reply": "Done.", "tool_calls": '{"tool_calls": []}'}


def endpoint(role: str = ROLE) -> dict[str, JsonValue]:
    return {
        "role": role,
        "model": f"openai/{role}",
        "base_url": "http://gateway.invalid",
        "governed": True,
    }


def spec(name: str) -> ToolSpec:
    kind = "write" if name in ("cancel_order", "exchange_items") else "read"
    return ToolSpec.model_validate(
        {"name": name, "description": f"{name} tool.", "parameters": {}, "kind": kind}
    )


def item(
    item_id: str,
    department: str,
    process: str | None = None,
    tool: str | None = None,
    helpful: int = 0,
    harmful: int = 0,
) -> PlaybookItem:
    return PlaybookItem(
        id=item_id,
        type="strategy",
        scope=Scope(department=department, process=process, tool=tool),
        text=f"Advice {item_id}: look the order up before changing it.",
        source="reflection",
        episodes=("train-1",),
        helpful=helpful,
        harmful=harmful,
    )


def exemplar(exemplar_id: str, department: str) -> Exemplar:
    return Exemplar(
        id=exemplar_id,
        scope=Scope(department=department),
        request="Please cancel order #W1.",
        steps=(
            ExemplarStep(tool="get_order", arguments='{"order_id":"#W1"}'),
            ExemplarStep(tool="cancel_order", arguments='{"order_id":"#W1"}'),
        ),
        closing="Order #W1 is cancelled.",
        episode="train-2",
    )


def digest() -> PolicyDigest:
    return PolicyDigest(policy="sha256:" + "0" * 64, rules=RULES)


# --- Fakes ------------------------------------------------------------------------------------


class FakeDesk:
    """The customer leaves after the agent's first message."""

    def __init__(self) -> None:
        self.heard: list[str] = []

    async def say(self, content: str) -> Exchange:
        self.heard.append(content)
        return Exchange(turns=(), ended=True, termination="customer_stop")

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class FakeTools:
    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        return ToolResult(call_id=call_id, content=f"{name} ok")


class Recorder(BaseCallback):
    """Every prompt a DummyLM-backed module sends. The module calls a copy of the LM (note
    119), and the copy keeps the LM's callbacks."""

    def __init__(self) -> None:
        self.prompts: list[list[dict[str, Any]]] = []

    def on_lm_start(self, call_id: str, instance: Any, inputs: dict[str, Any]) -> None:
        self.prompts.append(list(inputs["messages"]))


def recording_lm(answers: list[dict[str, Any]], recorder: Recorder) -> dspy.BaseLM:
    lm = dspy.utils.DummyLM(answers)
    lm.callbacks = [recorder]
    return lm


HEADER = re.compile(r"^\[\[ ## (\w+) ## \]\]$", re.MULTILINE)


def headers(content: str) -> list[str]:
    return HEADER.findall(content)


def field_value(content: str, name: str) -> str:
    """A field's value in a user message: up to the next field or the answer instructions."""
    marker = f"[[ ## {name} ## ]]\n"
    start = content.index(marker) + len(marker)
    ends = [i for i in (content.find(e, start) for e in ("\n\n[[ ## ", "\n\nRespond")) if i >= 0]
    return content[start : min(ends)]


def objective(system: str) -> str:
    """The instructions as DSPy's chat adapter states them at the end of the system message."""
    return system.split("your objective is:", 1)[1].strip()


# --- The scenario's state ---------------------------------------------------------------------


class Ctx:
    def __init__(self) -> None:
        self.instructions: dict[str, str] = dict(INSTRUCTIONS)
        self.lessons: tuple[Lesson, ...] = ()
        self.digests: dict[str, PolicyDigest] = {}
        self.playbook: list[PlaybookItem] = []
        self.exemplars: list[Exemplar] = []
        self.guides: dict[str, str] = {}
        self.settings: dict[str, Any] = {}
        # The scenarios that do not name the episode's department are retail's.
        self.department: str | None = "retail"
        self.label: str | None = None
        self.steps = 1
        self.real_resolve = False
        self.seen: list[Step] = []
        self.offered: tuple[ToolSpec, ...] = ()
        self.summary: EpisodeSummary | None = None
        self.recorder = Recorder()
        self.prompts: dict[str, list[dict[str, Any]]] = {}
        self.response: Any = None
        self.described = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def context(ctx: Ctx) -> AgentContext:
    return AgentContext(
        agent="ava",
        harness=HARNESS,
        instructions=ctx.instructions,
        lessons=ctx.lessons,
        digests=ctx.digests,
        playbook=tuple(ctx.playbook),
        exemplars=tuple(ctx.exemplars),
        tool_guides=ctx.guides,
    )


def profile(ctx: Ctx) -> HarnessProfile | None:
    if not ctx.settings:
        return None
    settings = HarnessSettings.model_validate(ctx.settings)
    return HarnessProfile(agent="ava", harness=HARNESS, settings=settings)


def with_settings(ctx: Ctx, **values: object) -> None:
    ctx.settings = {**ctx.settings, **values}


def body(ctx: Ctx) -> dict[str, Any]:
    found = profile(ctx)
    return {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/retail",
        "agent": {
            "id": "ava",
            "name": "Ava",
            "role_card": ROLE_CARD,
            "harness": HARNESS,
            "modules": ["triage", "resolve"],
            "context": context(ctx).model_dump(mode="json"),
            "profile": found.model_dump(mode="json") if found else None,
        },
        "opening": {
            "policy": POLICY,
            "tools": [spec(name).model_dump(mode="json") for name in TOOLS],
            "transcript": [turn.model_dump(mode="json") for turn in OPENING],
            "processes": PROCESSES if ctx.label else [],
            **({"department": ctx.department} if ctx.department else {}),
        },
        "models": {
            "resolve": endpoint(),
            **({"triage": endpoint("agent.ava.triage")} if ctx.label else {}),
        },
    }


def scripted(ctx: Ctx) -> DecideFn:
    """Resolve calls `get_order` with a new order until its last step, then replies."""

    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        index = len(ctx.seen)
        ctx.seen.append(step)
        if index < ctx.steps - 1:
            call = ProposedCall(name="get_order", arguments={"order_id": f"#W{index}"})
            return Proposal(calls=(call,)), usage
        return Proposal(reply="Your order is cancelled."), usage

    return decide


def serve(ctx: Ctx) -> None:
    """One episode through `POST /episodes`: triage answers the scenario's label."""

    @asynccontextmanager
    async def opener(_: object) -> AsyncGenerator[tuple[Desk, Tools]]:
        yield FakeDesk(), FakeTools()

    def resolver(
        model: ModelEndpoint, offered: tuple[ToolSpec, ...], instructions: str | None, at: Any
    ) -> DecideFn:
        ctx.offered = offered
        if ctx.real_resolve:
            lm = recording_lm([RESOLVE_ANSWER], ctx.recorder)
            return make_resolve(model, offered, instructions, at, lm=lm)
        return scripted(ctx)

    def complete(
        model: ModelEndpoint, messages: tuple[Any, ...]
    ) -> tuple[str, Mapping[str, object], tuple[str, ...]]:
        return ctx.label or "", {}, ()

    app = create_app(complete=complete, opener=opener, resolver=resolver)
    ctx.response = TestClient(app).post("/episodes", json=body(ctx))
    assert ctx.response.status_code == 200, ctx.response.text
    ctx.summary = EpisodeSummary.model_validate(ctx.response.json())
    assert ctx.summary.error == "", ctx.summary.error


def summary(ctx: Ctx) -> EpisodeSummary:
    assert ctx.summary is not None
    return ctx.summary


def delivered_items(ctx: Ctx) -> tuple[str, ...]:
    return tuple(i for i in summary(ctx).context_items if i.startswith("p"))


# --- B107.8: a context without v2 sections ------------------------------------------------


@given(
    parsers.parse(
        'a context with instructions for "{first}" and "{second}" and the lesson "{text}"'
    )
)
def v1_context(ctx: Ctx, first: str, second: str, text: str) -> None:
    ctx.instructions = {first: INSTRUCTIONS[first], second: INSTRUCTIONS[second]}
    ctx.lessons = (Lesson(text=text, cites=("e1",)),)


@when("the resolve module is built for it")
def build_for_v1(ctx: Ctx) -> None:
    """The real resolve module, served for this context in a retail episode, once with the
    instructions in the system message and once in the last turn (note 041)."""
    ctx.real_resolve = True
    for at in ("system", "last_turn"):
        with_settings(ctx, instructions_at=at)
        serve(ctx)
        ctx.prompts[at] = ctx.recorder.prompts[-1]


def todays_signature(text: str, at: str) -> type[dspy.Signature]:
    """Note 041's construction, written out, not the code under test."""
    if at == "system":
        return Resolve.with_instructions(text)
    extended = Resolve.append(FOLLOW, dspy.InputField(desc=FOLLOW_DESC), type_=str)
    return extended.with_instructions(POINTER)


def described_fields(signature: type[dspy.Signature]) -> list[tuple[str, object, object]]:
    return [
        (name, field.json_schema_extra, field.annotation)
        for name, field in signature.fields.items()
    ]


@then("its signature's fields and instructions equal today's")
def todays_resolve(ctx: Ctx) -> None:
    text = INSTRUCTIONS["resolve"]
    for at, prompt in ctx.prompts.items():
        today = todays_signature(text, at)
        built = resolve_signature(text, at, ())  # type: ignore[arg-type]
        assert described_fields(built) == described_fields(today)
        assert built.instructions == today.instructions
        inputs = {
            "role_card": ROLE_CARD,
            "policy": POLICY,
            "lessons": "\n".join(f"{n}. {x.text}" for n, x in enumerate(ctx.lessons, start=1)),
            "intent": "",
            "conversation": render(visible(OPENING)),
            "tools": dspy_tools(ctx.offered),
            **({FOLLOW: text} if at != "system" else {}),
        }
        assert prompt == dspy.ChatAdapter().format(today, demos=[], inputs=inputs)
    assert summary(ctx).context_items == ()
    assert set(summary(ctx).context_tokens) == {"instructions", "lessons"}


@then(parsers.parse('its lessons input reads "{text}"'))
def lessons_read(ctx: Ctx, text: str) -> None:
    for prompt in ctx.prompts.values():
        assert field_value(prompt[-1]["content"], "lessons") == text


# --- Tool notes and guides ------------------------------------------------------------------


@given(parsers.parse('a profile with the tool note "{note}" for "{tool}"'))
def tool_note(ctx: Ctx, note: str, tool: str) -> None:
    with_settings(ctx, tool_notes={tool: note})


@given("a context without tool guides")
def no_guides(ctx: Ctx) -> None:
    ctx.guides = {}


@given(parsers.parse('a context with the guide "{text}" for "{tool}"'))
def a_guide(ctx: Ctx, text: str, tool: str) -> None:
    ctx.guides = {tool: text}


@when("the tools are offered")
def tools_offered(ctx: Ctx) -> None:
    serve(ctx)


def description(ctx: Ctx, name: str) -> str:
    return next(t.description for t in ctx.offered if t.name == name)


@then(parsers.parse('the description of "{name}" ends with "{text}"'))
def ends_with(ctx: Ctx, name: str, text: str) -> None:
    ctx.described = name
    assert description(ctx, name).startswith(f"{name} tool.")
    assert description(ctx, name).endswith(f"\n{text}")


@then(parsers.parse('it does not hold "{text}"'))
def does_not_hold(ctx: Ctx, text: str) -> None:
    assert text not in description(ctx, ctx.described)
    # The guide's tokens are the guide's alone, for the one offered tool it describes.
    assert summary(ctx).context_tokens["tool_guides"] == estimated_tokens(
        "\n".join(f"{tool}: {guide}" for tool, guide in ctx.guides.items())
    )


# --- B107.13: choosing by situation ------------------------------------------------------


@given(
    parsers.parse(
        'a playbook with a retail-wide item "{wide}", a retail cancel_order item "{cancel}", '
        'a retail return item "{ret}" and an airline item "{airline}"'
    )
)
def situated_playbook(ctx: Ctx, wide: str, cancel: str, ret: str, airline: str) -> None:
    ctx.playbook = [
        item(wide, "retail"),
        item(cancel, "retail", process="cancel_order"),
        item(ret, "retail", process="return"),
        item(airline, "airline"),
    ]


@given(
    parsers.parse(
        'three retail-wide items "{a}" counted {ah:d} and {ax:d}, "{b}" counted {bh:d} and '
        '{bx:d}, and "{c}" counted {ch:d} and {cx:d}'
    )
)
def counted_items(
    ctx: Ctx, a: str, ah: int, ax: int, b: str, bh: int, bx: int, c: str, ch: int, cx: int
) -> None:
    ctx.playbook = [
        item(a, "retail", helpful=ah, harmful=ax),
        item(b, "retail", helpful=bh, harmful=bx),
        item(c, "retail", helpful=ch, harmful=cx),
    ]


@given(parsers.parse('a retail item "{item_id}" scoped to the tool "{tool}"'))
def tool_item(ctx: Ctx, item_id: str, tool: str) -> None:
    ctx.playbook = [item(item_id, "retail", tool=tool)]


@given(parsers.parse('a profile that hides "{tool}"'))
def hides(ctx: Ctx, tool: str) -> None:
    with_settings(ctx, hidden_tools=[tool])


@given(
    parsers.parse(
        'the episode is in "{department}", triage chose "{label}", and every tool is offered'
    )
)
def triaged(ctx: Ctx, department: str, label: str) -> None:
    ctx.department, ctx.label = department, label


@given(parsers.parse('the episode is in "{department}" without triage'))
def untriaged(ctx: Ctx, department: str) -> None:
    ctx.department, ctx.label = department, None


@given(parsers.parse('a retail-wide item "{item_id}" and a retail exemplar "{exemplar_id}"'))
def item_and_exemplar(ctx: Ctx, item_id: str, exemplar_id: str) -> None:
    ctx.playbook = [item(item_id, "retail")]
    ctx.exemplars = [exemplar(exemplar_id, "retail")]


@given("a context with a retail-wide item and a retail exemplar")
def some_item_and_exemplar(ctx: Ctx) -> None:
    item_and_exemplar(ctx, "p1", "e-1a2b3c4d")


@when(parsers.parse("the items are chosen with playbook_k {k:d}"))
def chosen(ctx: Ctx, k: int) -> None:
    with_settings(ctx, playbook_k=k)
    serve(ctx)


@when(
    parsers.parse(
        'an episode in "{department}" runs with playbook_k {items:d} and exemplar_k {shown:d}'
    )
)
def runs_with_k(ctx: Ctx, department: str, items: int, shown: int) -> None:
    ctx.department = department
    with_settings(ctx, playbook_k=items, exemplar_k=shown)
    serve(ctx)


@when(parsers.parse('an episode in "{department}" runs three resolve steps'))
def runs_three_steps(ctx: Ctx, department: str) -> None:
    ctx.department, ctx.steps = department, 3
    serve(ctx)


@then(parsers.parse('the delivered items are "{first}" and "{second}" in that order'))
def delivered_in_order(ctx: Ctx, first: str, second: str) -> None:
    assert delivered_items(ctx) == (first, second)
    lines = ctx.seen[0].delivered["playbook"].splitlines()
    assert [line.split(" ", 1)[0] for line in lines] == [first, second]


@then("no item is delivered")
def no_item(ctx: Ctx) -> None:
    assert delivered_items(ctx) == ()
    assert all("playbook" not in step.delivered for step in ctx.seen)
    assert "hidden_tools" in ctx.settings
    # Not vacuous: with the tool offered, the same item is chosen.
    offered = choose(context(ctx), "retail", None, frozenset(TOOLS), 3, 2)
    assert tuple(i.id for i in offered.items) == tuple(i.id for i in ctx.playbook)


@then("resolve receives no playbook or examples input")
def no_playbook_or_examples(ctx: Ctx) -> None:
    assert ctx.seen
    assert all(step.delivered == {} for step in ctx.seen)
    assert summary(ctx).context_items == ()
    assert not {"playbook", "exemplars"} & set(summary(ctx).context_tokens)


@then("every step received the same playbook and examples inputs")
def same_inputs(ctx: Ctx) -> None:
    assert len(ctx.seen) == 3
    first = ctx.seen[0].delivered
    assert set(first) == {"playbook", "examples"}
    assert all(step.delivered == first for step in ctx.seen)


@then("the summary records the delivered item and exemplar ids")
def records_ids(ctx: Ctx) -> None:
    assert summary(ctx).context_items == ("p1", "e-1a2b3c4d")


@then("the summary records the playbook's and the examples' tokens")
def records_tokens(ctx: Ctx) -> None:
    tokens = summary(ctx).context_tokens
    assert tokens["playbook"] == estimated_tokens(items_text(ctx.playbook)) > 0
    assert tokens["exemplars"] == estimated_tokens(examples_text(ctx.exemplars)) > 0
    assert "digest" not in tokens


# --- B107.14: how each module receives it -------------------------------------------------


@given("a context with a retail digest, a delivered item and a delivered exemplar")
def full_context(ctx: Ctx) -> None:
    ctx.digests = {"retail": digest()}
    item_and_exemplar(ctx, "p1", "e-1a2b3c4d")


@when(parsers.parse('an episode in "{department}" runs'))
def runs_real_resolve(ctx: Ctx, department: str) -> None:
    ctx.department, ctx.real_resolve = department, True
    serve(ctx)


@then(parsers.parse('resolve receives the inputs "{first}", "{second}" and "{third}"'))
def resolve_inputs(ctx: Ctx, first: str, second: str, third: str) -> None:
    (prompt,) = ctx.recorder.prompts
    system, user = prompt[0]["content"], prompt[-1]["content"]
    own = ["role_card", "policy", "lessons", "intent", "conversation", "tools"]
    assert headers(user) == [*own, first, second, third]
    assert all(f"`{name}` (str)" in system for name in (first, second, third))
    assert field_value(user, "playbook") == items_text(ctx.playbook)
    assert field_value(user, "examples") == examples_text(ctx.exemplars)
    assert summary(ctx).context_items == ("p1", "e-1a2b3c4d")
    assert {"digest", "playbook", "exemplars"} <= set(summary(ctx).context_tokens)


@then(parsers.parse('"{name}" lists each rule as its id, its kind and its text'))
def lists_rules(ctx: Ctx, name: str) -> None:
    user = ctx.recorder.prompts[0][-1]["content"]
    assert field_value(user, name).splitlines() == [f"{r.id} [{r.kind}] {r.text}" for r in RULES]


@given(
    parsers.parse(
        'a context whose planner instructions are "{planner}" and whose verifier instructions '
        'are "{verifier}"'
    )
)
def sub_agent_instructions(ctx: Ctx, planner: str, verifier: str) -> None:
    ctx.instructions = {**INSTRUCTIONS, "planner": planner, "verifier": verifier}


@given("a retail digest")
def retail_digest(ctx: Ctx) -> None:
    ctx.digests = {"retail": digest()}


@when("the planner and the verifier are built for it")
def build_sub_agents(ctx: Ctx) -> None:
    """Both on the profile's sub-agents, as the episode route builds them, each called once."""
    answers = [
        {"calls": '["find_user", "cancel_order"]'},
        {"approve": "true", "reason": "The customer confirmed."},
    ]
    lm = recording_lm(answers, ctx.recorder)
    settings = HarnessSettings.model_validate({"sub_agents": ["planner", "verifier"]})
    model = ModelEndpoint(role=ROLE, model="dummy", base_url="http://x", governed=False)
    verify, plan = make_sub_agents(model, settings, context(ctx), "retail", lm=lm)
    assert verify is not None
    assert plan is not None

    async def run() -> None:
        _, usage = await plan(POLICY, "Customer: cancel #W1", tuple(spec(n) for n in TOOLS), {})
        call = ProposedCall(name="cancel_order", arguments={"order_id": "#W1"})
        await verify(POLICY, "Customer: yes, cancel it", call, usage)

    asyncio.run(run())


@then(parsers.parse('the planner\'s instructions are "{text}"'))
def planner_instructions(ctx: Ctx, text: str) -> None:
    system = ctx.recorder.prompts[0][0]["content"]
    assert objective(system) == text
    assert str(PlanCalls.instructions).split(".")[0] not in system


@then(parsers.parse('the verifier\'s instructions are "{text}" and it receives "{name}"'))
def verifier_instructions(ctx: Ctx, text: str, name: str) -> None:
    prompt = ctx.recorder.prompts[1]
    system, user = prompt[0]["content"], prompt[-1]["content"]
    assert objective(system) == text
    assert str(Verify.instructions).split(".")[0] not in system
    assert headers(user) == ["policy", "conversation", "proposed_call", name]
    assert field_value(user, name).splitlines() == [f"{r.id} [{r.kind}] {r.text}" for r in RULES]


# --- B107.8: the harness's defaults -------------------------------------------------------


@when(parsers.parse('the harness "{name}" is described'))
def describe(ctx: Ctx, name: str) -> None:
    ctx.response = TestClient(create_app()).get(f"/harness/{name}")


def names(text: str) -> list[str]:
    return [part.strip().strip('"') for part in text.replace(" and ", ", ").split(",")]


@then(parsers.parse("it lists the modules {modules} with their default instructions"))
def lists_modules(ctx: Ctx, modules: str) -> None:
    assert ctx.response.status_code == 200
    found = ctx.response.json()["modules"]
    # The seed context is unchanged: triage's and resolve's defaults only.
    assert found == {"triage": TRIAGE_INSTRUCTIONS, "resolve": str(Resolve.instructions)}
    assert sorted(found) == sorted(names(modules))


@then(parsers.parse("it lists the optional modules {modules} with theirs"))
def lists_optional(ctx: Ctx, modules: str) -> None:
    found = ctx.response.json()["optional"]
    assert sorted(found) == sorted(names(modules))
    assert found == {"planner": str(PlanCalls.instructions), "verifier": str(Verify.instructions)}


# --- Beyond the feature: the order of resolve's inputs, and no department -----------------


def test_delivered_sections_come_before_the_placed_instructions() -> None:
    """Design note 107 §3: after resolve's own inputs, before the placed instructions."""
    for at in ("last_turn", "both"):
        built = resolve_signature("Be exact.", at, ("examples", "policy_rules"))
        assert list(built.input_fields) == [
            *Resolve.input_fields,
            "policy_rules",
            "examples",
            FOLLOW,
        ]
        assert built.instructions == placed(Resolve, "Be exact.", at).instructions


def test_without_a_department_nothing_by_situation_is_delivered_but_guides_still_apply() -> None:
    ctx = Ctx()
    full_context(ctx)
    ctx.department = None
    ctx.guides = {"get_order": "Use it after find_user."}
    serve(ctx)
    assert all(step.delivered == {} for step in ctx.seen)
    assert summary(ctx).context_items == ()
    assert set(summary(ctx).context_tokens) == {"instructions", "tool_guides"}
    assert description(ctx, "get_order").endswith("\nGuide: Use it after find_user.")
