"""The loop's state at the end of a recorded prefix (design note 141 §2): what one decision
asked again starts from. Pure."""

from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.episodes import HAND_OVER

from habitat_rollout.core.loop import LoopState, seat_start, seeded_state

GREETING = Message(role="agent", content="Hi! How can I help you today?")
ASKED = Message(role="customer", content="Cancel my order #W1.")


def lookup(call_id: str, order: str = "#W1", error: bool = False) -> tuple[Turn, ...]:
    return (
        ToolCall(id=call_id, name="get_order_details", arguments={"order_id": order}),
        ToolResult(call_id=call_id, content="not found" if error else "pending", error=error),
    )


def test_an_opening_alone_starts_a_fresh_loop() -> None:
    assert seeded_state((GREETING, ASKED)) == LoopState()


def test_a_failed_batch_with_no_reply_since_awaits_its_reminder() -> None:
    state = seeded_state((GREETING, ASKED, *lookup("a0", error=True)))
    assert (state.steps, state.tool_calls, state.called) == (1, 1, ("get_order_details",))
    assert state.tool_error
    assert not state.reminded
    assert state.last_call is not None
    assert state.repeats == 1


def test_a_reply_after_a_failed_batch_had_its_reminder_and_resets_the_guard() -> None:
    replied = Message(role="agent", content="I could not find it. Anything else?")
    state = seeded_state((GREETING, ASKED, *lookup("a0", error=True), replied))
    assert state.reminded
    assert state.checklist_done
    assert state.last_call is None
    assert state.steps == 2


def test_the_same_lookup_twice_in_a_row_counts_as_a_repeat() -> None:
    state = seeded_state((GREETING, ASKED, *lookup("a0"), ASKED, *lookup("a1")))
    assert state.repeats == 2
    assert state.tool_calls == 2


def test_a_seat_handed_the_conversation_starts_its_own_loop() -> None:
    handed = (
        ToolCall(id="a1", name=HAND_OVER, arguments={"to": "jun", "note": "a return"}),
        ToolResult(call_id="a1", content="Handed over."),
        Message(role="system", content="[Handover] Gus to Jun: a return"),
    )
    turns = (GREETING, ASKED, *lookup("a0"), *handed, *lookup("a1", "#W2"))
    assert seat_start(turns) == 2 + 2 + 2
    state = seeded_state(turns)
    assert (state.tool_calls, state.called) == (1, ("get_order_details",))


def test_a_refused_handover_keeps_the_seat_and_its_loop() -> None:
    refused = (
        ToolCall(id="a1", name=HAND_OVER, arguments={"to": "nobody", "note": ""}),
        ToolResult(call_id="a1", content="no colleague named 'nobody'", error=True),
    )
    turns = (GREETING, ASKED, *lookup("a0"), *refused)
    assert seat_start(turns) == 1
    assert seeded_state(turns).tool_calls == 2
