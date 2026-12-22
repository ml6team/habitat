"""Step definitions for features/triage.feature (design note 044)."""

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.triage import (
    ChatMessage,
    Process,
    intent_of,
    parse_label,
    process_problems,
    triage_messages,
)

scenarios("triage.feature")

RETAIL = (
    Process(label="cancel_order", description="Cancel a pending order"),
    Process(label="return_items", description="Return delivered items"),
    Process(label="inform", description="Answer a question; change nothing"),
    Process(label="transfer", description="Hand the customer to a person"),
)
SECRET = "order #W123 is pending, paid with gift card 4471"


class Ctx:
    def __init__(self) -> None:
        self.processes: tuple[Process, ...] = ()
        self.problems: tuple[str, ...] = ()
        self.opening: tuple[Turn, ...] = ()
        self.prompts: list[tuple[ChatMessage, ChatMessage]] = []
        self.label: str | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        'a catalogue with the labels "{a}", "{b}" and "{c}" and no "inform" or "transfer"'
    )
)
def broken(ctx: Ctx, a: str, b: str, c: str) -> None:
    ctx.processes = tuple(Process(label=label, description="Something") for label in (a, b, c))


@given(
    parsers.parse('the retail catalogue "cancel_order", "return_items", "inform" and "transfer"')
)
def retail(ctx: Ctx) -> None:
    ctx.processes = RETAIL


@given("an opening where the customer checked their order on their side and asked to cancel it")
def opening(ctx: Ctx) -> None:
    ctx.opening = (
        Message(role="agent", content="Hi! How can I help you today?"),
        ToolCall(id="c0", name="check_order", arguments={}, side="customer"),
        ToolResult(call_id="c0", content=SECRET),
        Message(role="customer", content="Please cancel my order, I ordered it by mistake."),
    )


@when("the catalogue is checked")
def checked(ctx: Ctx) -> None:
    ctx.problems = process_problems(ctx.processes)


@when("the triage prompt is built twice")
def built(ctx: Ctx) -> None:
    ctx.prompts = [
        triage_messages("Choose the process.", ctx.processes, ctx.opening) for _ in range(2)
    ]


@when(parsers.parse('the model answers "{answer}"'))
def answers(ctx: Ctx, answer: str) -> None:
    ctx.label = parse_label(answer, ctx.processes)


@then(parsers.parse('the problems name the duplicate "{label}"'))
def duplicate(ctx: Ctx, label: str) -> None:
    assert any(label in p and "more than once" in p for p in ctx.problems), ctx.problems


@then(parsers.parse('the problems name the label "{label}"'))
def bad_label(ctx: Ctx, label: str) -> None:
    assert any(label in p and "identifier" in p for p in ctx.problems), ctx.problems


@then(parsers.parse('the problems name the missing "{first}" and "{second}"'))
def missing(ctx: Ctx, first: str, second: str) -> None:
    assert f"no {first!r} process" in ctx.problems
    assert f"no {second!r} process" in ctx.problems


@then("there are no problems")
def no_problems(ctx: Ctx) -> None:
    assert ctx.problems == ()


@then("both prompts are the same")
def same(ctx: Ctx) -> None:
    assert ctx.prompts[0] == ctx.prompts[1]


@then("the system message names every label once")
def every_label(ctx: Ctx) -> None:
    system = ctx.prompts[0][0]
    assert system.role == "system"
    for process in ctx.processes:
        assert system.content.count(f"- {process.label}:") == 1


@then("no message contains the result of the customer's tool call")
def hidden(ctx: Ctx) -> None:
    for message in ctx.prompts[0]:
        assert SECRET not in message.content
    assert "(The customer used check_order on their side.)" in ctx.prompts[0][1].content


@then(parsers.parse('the parsed label is "{label}"'))
def parsed(ctx: Ctx, label: str) -> None:
    assert ctx.label == (label or None)


@then('the parsed label is ""')
def parsed_none(ctx: Ctx) -> None:
    assert ctx.label is None


def test_intent_is_a_suggestion_for_a_write_process_only() -> None:
    """B132.6: a write process reaches resolve as a hypothesis; transfer and inform not at all."""
    assert intent_of(RETAIL, "cancel_order") == (
        "The customer's first message suggests: cancel_order (Cancel a pending order)"
    )
    assert intent_of(RETAIL, "transfer") == ""
    assert intent_of(RETAIL, "inform") == ""
    assert intent_of(RETAIL, None) == ""
    assert intent_of(RETAIL, "refund") == ""


@hypothesis_given(st.text(max_size=80))
def test_a_parsed_label_is_always_declared(answer: str) -> None:
    """B044.8 as a property: whatever the model says, the label is declared or none."""
    found = parse_label(answer, RETAIL)
    assert found is None or found in {p.label for p in RETAIL}


@hypothesis_given(st.sampled_from([p.label for p in RETAIL]), st.sampled_from(["", " ", "\n", "."]))
def test_a_bare_label_parses_to_itself(label: str, edge: str) -> None:
    assert parse_label(f"{edge}{label.upper()}{edge}", RETAIL) == label
