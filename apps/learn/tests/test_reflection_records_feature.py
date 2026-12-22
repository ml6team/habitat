"""Step definitions for features/reflection_records.feature (design note 102). Pure: the
reflective record of episodes built here."""

import pytest
from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.learning import JobResult, LearnSplit
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.reflective import records

from .archives import job

scenarios("reflection_records.feature")


class Ctx:
    def __init__(self) -> None:
        self.result: JobResult | None = None
        self.found: list[dict[str, object]] = []
        self.turns: tuple[Turn, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def with_transcript(transcript: tuple[Turn, ...], split: LearnSplit = "train") -> JobResult:
    base = job("1", split, "fail")
    record = base.archive.record.model_copy(update={"transcript": transcript})
    return base.model_copy(update={"archive": base.archive.model_copy(update={"record": record})})


def conversation(customer: int, agent: int, calls: int) -> tuple[Turn, ...]:
    turns: list[Turn] = []
    for i in range(max(customer, agent, calls)):
        if i < customer:
            turns.append(Message(role="customer", content=f"customer turn {i}"))
        if i < calls:
            turns.append(ToolCall(id=f"c{i}", name=f"tool_{i}", arguments={"n": i}))
            turns.append(ToolResult(call_id=f"c{i}", content=f"result {i}"))
        if i < agent:
            turns.append(Message(role="agent", content=f"agent turn {i}"))
    return tuple(turns)


def output(ctx: Ctx) -> str:
    (record,) = ctx.found
    return str(record["Generated Outputs"])


@given(parsers.parse("a validation episode in which the customer speaks {n:d} times"))
def validation_episode(ctx: Ctx, n: int) -> None:
    ctx.result = with_transcript(conversation(n, n, 0), "validation")


@given(
    parsers.parse(
        "a train episode in which the customer speaks {customer:d} times, the agent {agent:d} "
        "times, and the agent calls {calls:d} tools"
    )
)
def train_episode(ctx: Ctx, customer: int, agent: int, calls: int) -> None:
    ctx.turns = conversation(customer, agent, calls)
    ctx.result = with_transcript(ctx.turns)


@given(parsers.parse('a train episode whose customer\'s third turn says "{text}"'))
def third_turn(ctx: Ctx, text: str) -> None:
    turns = list(conversation(4, 4, 0))
    customers = [i for i, t in enumerate(turns) if isinstance(t, Message) and t.role == "customer"]
    turns[customers[2]] = Message(role="customer", content=text)
    ctx.result = with_transcript(tuple(turns))


@given(
    parsers.parse(
        "a train episode with a customer turn of {chars} characters and a tool result of "
        "{result_chars} characters"
    )
)
def long_turns(ctx: Ctx, chars: str, result_chars: str) -> None:
    ctx.result = with_transcript(
        (
            Message(role="customer", content="c" * int(chars.replace(",", ""))),
            ToolCall(id="c0", name="get_order_details", arguments={"order_id": "1"}),
            ToolResult(call_id="c0", content="r" * int(result_chars.replace(",", ""))),
            Message(role="agent", content="done"),
        )
    )


@given(parsers.parse("a train episode of {n:d} turns"))
def many_turns(ctx: Ctx, n: int) -> None:
    ctx.turns = tuple(
        Message(role="customer" if i % 2 == 0 else "agent", content=f"turn {i}") for i in range(n)
    )
    ctx.result = with_transcript(ctx.turns)


@given(parsers.parse('a train episode whose summary names the intent "{intent}"'))
def with_intent(ctx: Ctx, intent: str) -> None:
    base = job("1", "train", "fail")
    assert base.archive.summary is not None
    summary = base.archive.summary.model_copy(update={"intent": intent})
    ctx.result = base.model_copy(
        update={"archive": base.archive.model_copy(update={"summary": summary})}
    )


@when(parsers.parse('its record for "{module}" is built'))
def built(ctx: Ctx, module: str) -> None:
    assert ctx.result is not None
    ctx.found = records([ctx.result], module)


@then("there is no record")
def no_record(ctx: Ctx) -> None:
    assert ctx.found == []


@then(
    parsers.parse(
        "the record's output holds {customer:d} customer turns, {agent:d} agent turns, "
        "{calls:d} tool calls and {results:d} tool results in the order they happened"
    )
)
def in_order(ctx: Ctx, customer: int, agent: int, calls: int, results: int) -> None:
    lines = output(ctx).splitlines()
    kinds = [line.split(":", 1)[0] for line in lines]
    assert kinds.count("Customer") == customer
    assert kinds.count("Agent") == agent
    assert sum(k.startswith("Agent called") for k in kinds) == calls
    assert sum(k in ("Tool result", "Tool error") for k in kinds) == results
    expected = [
        "Customer" if isinstance(t, Message) and t.role == "customer"
        else "Agent" if isinstance(t, Message)
        else "Agent called" if isinstance(t, ToolCall)
        else "Tool result"
        for t in ctx.turns
    ]  # fmt: skip
    found = ["Agent called" if k.startswith("Agent called") else k for k in kinds]
    assert found == expected


@then(parsers.parse('the record\'s output holds "{text}"'))
def holds(ctx: Ctx, text: str) -> None:
    assert text in output(ctx)


@then(parsers.parse("the customer turn shows its first {n:d} characters and a clip mark"))
def customer_clipped(ctx: Ctx, n: int) -> None:
    line = next(x for x in output(ctx).splitlines() if x.startswith("Customer:"))
    assert line == f"Customer: {'c' * n} [...]"


@then(parsers.parse("the tool result shows its first {n:d} characters and a clip mark"))
def result_clipped(ctx: Ctx, n: int) -> None:
    line = next(x for x in output(ctx).splitlines() if x.startswith("Tool result:"))
    assert line == f"Tool result: {'r' * n} [...]"


@then(parsers.parse("the record's output holds the first {first:d} and the last {last:d} turns"))
def start_and_end(ctx: Ctx, first: int, last: int) -> None:
    lines = output(ctx).splitlines()
    shown = [line for line in lines if line.startswith(("Customer:", "Agent:"))]
    total = len(ctx.turns)
    expected = [*range(first), *range(total - last, total)]
    assert [int(line.rsplit(" ", 1)[1]) for line in shown] == expected


@then(parsers.parse("a line between them says {n:d} turns were left out"))
def gap_line(ctx: Ctx, n: int) -> None:
    lines = output(ctx).splitlines()
    assert f"[{n} turns left out]" in lines
    assert lines.index(f"[{n} turns left out]") == 10


@then(parsers.parse('the record\'s output is "{text}"'))
def output_is(ctx: Ctx, text: str) -> None:
    assert output(ctx) == text


@then("its inputs are the department and the customer's opening")
def inputs(ctx: Ctx) -> None:
    (record,) = ctx.found
    assert record["Inputs"] == {
        "department": "retail",
        "customer's opening": "I want to exchange order #W2378156.",
    }
