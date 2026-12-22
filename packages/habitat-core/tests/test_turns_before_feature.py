"""Step definitions for features/turns_before.feature (design note 144 §10, B144.37)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.scenarios import TURN_WIDTH, turns_before

scenarios("turns_before.feature")

LONG = "x" * 400


def _call(n: int, name: str, side: str = "agent", **arguments: str) -> ToolCall:
    return ToolCall(id=f"c{n}", name=name, arguments=dict(arguments), side=side)  # type: ignore[arg-type]


TRANSCRIPT: tuple[Turn, ...] = (
    Message(role="system", content="The airline's policy. " * 30),
    Message(role="customer", content="I need to change my flight to Paris."),
    _call(2, "get_user_details", user_id="mia_1"),
    ToolResult(call_id="c2", content='{"name": "Mia"}'),
    Message(role="agent", content="Which reservation would you like to change?"),
    Message(role="customer", content="HSR97W, please."),
    _call(6, "get_reservation_details", reservation_id="HSR97W"),
    ToolResult(call_id="c6", content=LONG),
    _call(8, "search_direct_flight", origin="JFK", destination="CDG"),
    ToolResult(call_id="c8", content="[]"),
    Message(role="agent", content="There is no direct flight on that day."),
    Message(role="customer", content="Can you try another way?"),
    _call(12, "toggle_airplane_mode", side="customer"),
    ToolResult(call_id="c12", content="airplane mode off", error=True),
    Message(role="agent", content="Let me look again."),
    Message(role="customer", content="Thank you."),
    _call(16, "transfer_to_human_agents", summary="no flight found"),
    ToolResult(call_id="c16", content="transferred"),
    Message(role="agent", content="You are being transferred."),
    Message(role="customer", content="Goodbye."),
)


class Ctx:
    def __init__(self) -> None:
        self.transcript: tuple[Turn, ...] = ()
        self.found: tuple[str, ...] = ()
        self.index = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a recorded visit of 20 turns, the policy first, one tool result 400 characters long")
def visit(ctx: Ctx) -> None:
    assert len(TRANSCRIPT) == 20
    ctx.transcript = TRANSCRIPT


@when(parsers.parse("the turns before its turn {index:d} are read"))
def read(ctx: Ctx, index: int) -> None:
    ctx.index = index
    ctx.found = turns_before(ctx.transcript, index)


@then(parsers.parse("they are the {count:d} turns before it, in order, the policy left out"))
def before(ctx: Ctx, count: int) -> None:
    assert len(ctx.found) == count
    assert not any("policy" in line for line in ctx.found)
    if ctx.index == 3:
        assert ctx.found == (
            "customer: I need to change my flight to Paris.",
            'agent calls get_user_details({"user_id": "mia_1"})',
        )
    elif ctx.index == len(TRANSCRIPT):
        # B144.36: a decision at the transcript's end, its prefix the whole transcript.
        assert ctx.found[0] == (
            'agent calls search_direct_flight({"origin": "JFK", "destination": "CDG"})'
        )
        assert ctx.found[-1] == "customer: Goodbye."
    else:
        assert ctx.found[0] == "agent: Which reservation would you like to change?"
        assert ctx.found[-1] == "customer: Thank you."


@then("each reads who said, called or answered what, at most 300 characters")
def in_words(ctx: Ctx) -> None:
    assert TURN_WIDTH == 300
    assert all(len(line) <= 300 for line in ctx.found)
    assert 'agent calls get_reservation_details({"reservation_id": "HSR97W"})' in ctx.found
    long = next(line for line in ctx.found if line.startswith("result: xxx"))
    assert len(long) == 300
    assert long.endswith("...")
    assert "result: []" in ctx.found
    assert "customer calls toggle_airplane_mode({})" in ctx.found
    assert "error: airplane mode off" in ctx.found
