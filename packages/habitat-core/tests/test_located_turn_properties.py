"""Properties of the located turn on drawn records (design note 141 §1, B141.5; note 144
§10.1, B144.36)."""

from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.episodes import EpisodeRecord
from habitat_core.weakness import agent_actions, located_turn

from .episode_scripts import CANCEL, RETURN, TRANSFER, TRANSFERS, WRITES, Script

TOOLS = (
    "get_order_details",
    "find_user_id_by_email",
    "cancel_pending_order",
    "return_delivered_order_items",
    "transfer_to_human_agents",
    "hand_over",
)
ARGUMENTS: tuple[dict[str, JsonValue], ...] = (
    {"order_id": "#W1"},
    {"order_id": "#W1", "reason": "no longer needed"},
    {"order_id": "#W1", "item_ids": ["i2", "i1"], "payment_method_id": "pm1"},
    {"order_id": "#W2", "item_ids": ["i3"], "payment_method_id": "pm1"},
    {"to": "jun", "note": "over to you"},
    {},
)
step = st.one_of(
    st.tuples(st.just("customer"), st.sampled_from(("#W1 please", "i1 and i2", "yes"))),
    st.tuples(st.just("reply"), st.sampled_from(("Sure.", "Done.", "Anything else?"))),
    st.tuples(
        st.just("call"),
        st.tuples(st.sampled_from(TOOLS), st.sampled_from(ARGUMENTS), st.booleans()),
    ),
)


@st.composite
def records(draw: st.DrawFn) -> EpisodeRecord:
    script = Script(
        seats=draw(st.sampled_from(((), ("gus", "jun")))),
        termination=draw(st.sampled_from(("customer_stop", "loop_guard"))),
    )
    for kind, value in draw(st.lists(step, max_size=14)):
        if kind == "customer":
            assert isinstance(value, str)
            script.customer(value)
        elif kind == "reply":
            assert isinstance(value, str)
            script.reply(value)
        else:
            assert isinstance(value, tuple)
            name, arguments, error = value
            script.call(name, arguments, "error" if error else "ok", error=error)
    return script.record()


expectations = st.sampled_from(((CANCEL,), (RETURN,), (TRANSFER,), (CANCEL, RETURN), ()))


@given(record=records(), expected=expectations, passed=st.booleans())
def test_b141_5_the_same_record_always_gives_the_same_answer(
    record: EpisodeRecord, expected: tuple[ToolCall, ...], passed: bool
) -> None:
    first = located_turn(record, expected, passed, writes=WRITES, transfers=TRANSFERS)
    copied = EpisodeRecord.model_validate_json(record.model_dump_json())
    again = located_turn(copied, expected, passed, writes=WRITES, transfers=TRANSFERS)
    assert first == again


@given(record=records(), expected=expectations, passed=st.booleans())
def test_b141_5_a_located_turn_is_one_of_the_agents_actions(
    record: EpisodeRecord, expected: tuple[ToolCall, ...], passed: bool
) -> None:
    found = located_turn(record, expected, passed, writes=WRITES, transfers=TRANSFERS)
    if found is None:
        return
    transcript = record.transcript
    actions = agent_actions(transcript)
    if found.turn == len(transcript):
        # B144.36: a missing write's decision after the visit's last new information, at the
        # transcript's end: the next action number, after a tool result or a customer message
        # the customer did not close the visit on.
        assert found.kind == "missing_write"
        assert found.action == len(actions) + 1
        last = transcript[-1]
        assert isinstance(last, ToolResult) or (
            isinstance(last, Message)
            and last.role == "customer"
            and record.termination != "customer_stop"
        )
        # A successful hand-over's result moves the seat: it is not new information.
        if isinstance(last, ToolResult):
            called = [t for t in transcript if isinstance(t, ToolCall) and t.id == last.call_id]
            assert called[-1].name != "hand_over" or last.error
    else:
        assert found.turn in actions
        assert actions.index(found.turn) + 1 == found.action
        acted = transcript[found.turn]
        assert isinstance(acted, Message | ToolCall)
    if passed:
        assert found.kind in ("decisive_write", "kept")
    else:
        assert found.kind not in ("decisive_write", "kept")
    assert (found.seat is not None) == bool(record.seats)
    assert found.seat is None or found.seat in record.seats
    assert found.text
