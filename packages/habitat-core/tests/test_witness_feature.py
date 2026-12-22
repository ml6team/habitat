"""Step definitions for features/witness.feature (design note 077)."""

import json

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import ToolCall, ToolResult
from habitat_core.episodes import CallLogEntry, append_call
from habitat_core.witness import (
    ToolSpan,
    divergence,
    session_spans,
    span_line,
    tool_spans,
)

scenarios("witness.feature")

SESSION = "5e55a0c1d2e3f4a5b6c7d8e9f0a1b2c3"
TARGET = "retail"
CALLS: tuple[tuple[str, dict[str, JsonValue], str], ...] = (
    ("get_order_details", {"order_id": "#W1"}, '{"status": "pending"}'),
    ("cancel_pending_order", {"order_id": "#W1", "reason": "no longer needed"}, "cancelled"),
)


def log_of(calls: tuple[tuple[str, dict[str, JsonValue], str], ...]) -> tuple[CallLogEntry, ...]:
    log: tuple[CallLogEntry, ...] = ()
    state = "s0"
    for index, (name, arguments, content) in enumerate(calls):
        after = f"s{index + 1}" if name.startswith("cancel") else state
        log = append_call(
            log,
            ToolCall(id=f"a{index}", name=name, arguments=arguments),
            ToolResult(call_id=f"a{index}", content=content),
            before=state,
            after=after,
        )
        state = after
    return log


def span_of(
    index: int,
    tool: str,
    arguments: JsonValue,
    result: str | None,
    *,
    error: bool = False,
    status: int = 200,
    session: str = SESSION,
) -> ToolSpan:
    return ToolSpan(
        session=session,
        trace_id="ab" * 16,
        span_id=f"{index:016x}",
        start=1_791_556_440_000_000_000 + index * 1_000_000,
        target=TARGET,
        tool=tool,
        arguments=arguments,
        result=result,
        error=None if result is None else error,
        status=status,
        role="agent.ava",
    )


def spans_of(calls: tuple[tuple[str, dict[str, JsonValue], str], ...]) -> list[ToolSpan]:
    return [
        span_of(i, name, arguments, content) for i, (name, arguments, content) in enumerate(calls)
    ]


class Ctx:
    def __init__(self) -> None:
        self.log = log_of(CALLS)
        self.spans: list[ToolSpan] = []
        self.lines: list[str] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def found(ctx: Ctx) -> str | None:
    return divergence(ctx.log, session_spans(ctx.spans, SESSION), TARGET)


@given(parsers.parse('a session in "{department}" whose agent looked up an order and cancelled it'))
def session(ctx: Ctx, department: str) -> None:
    assert department == TARGET
    assert len(ctx.log) == 2


@given("gateway spans for every call the agent made")
def spans_for_calls(ctx: Ctx) -> None:
    ctx.spans = spans_of(CALLS)


@given("a forwarded call the runtime answered with an error and never logged")
def refused_by_runtime(ctx: Ctx) -> None:
    ctx.spans.append(
        span_of(9, "cancel_pending_order", {"order_id": "#W2"}, "Error: session ended", error=True)
    )


@given("a call the gateway refused before forwarding it")
def refused_by_gateway(ctx: Ctx) -> None:
    ctx.spans.append(span_of(8, "modify_user_address", {"user_id": "u1"}, None, status=400))


@given("spans of another session and a tools listing")
def other_spans(ctx: Ctx) -> None:
    ctx.spans.append(
        span_of(7, "cancel_pending_order", {"order_id": "#W9"}, "cancelled", session="f" * 32)
    )
    listing = json.loads(span_line(span_of(6, "get_order_details", {}, "x")))
    attributes = listing["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]
    for attribute in attributes:
        if attribute["key"] == "mcp.method.name":
            attribute["value"] = {"stringValue": "tools/list"}
    ctx.spans.extend(tool_spans([json.dumps(listing)]))


@when("a cancellation the agent never made is appended to the log")
def forged(ctx: Ctx) -> None:
    last = ctx.log[-1]
    ctx.log = append_call(
        ctx.log,
        ToolCall(id="a2", name="cancel_pending_order", arguments={"order_id": "#W7"}),
        ToolResult(call_id="a2", content="cancelled"),
        before=last.after,
        after="s9",
    )


@when("the log leaves out the lookup")
def leaves_out(ctx: Ctx) -> None:
    ctx.log = log_of(CALLS[1:])


@when("the log records the cancellation with another order")
def other_order(ctx: Ctx) -> None:
    name, arguments, content = CALLS[1]
    ctx.log = log_of((CALLS[0], (name, {**arguments, "order_id": "#W3"}, content)))


@when("the log records the lookup with another result")
def other_result(ctx: Ctx) -> None:
    name, arguments, _ = CALLS[0]
    ctx.log = log_of(((name, arguments, '{"status": "delivered"}'), CALLS[1]))


@when("the trace store holds the gateway's spans for the session in the collector's format")
def collector_format(ctx: Ctx) -> None:
    ctx.lines = [span_line(span) for span in spans_of(CALLS)]


NULL_CALL: tuple[str, dict[str, JsonValue], str] = (
    "modify_pending_order_items",
    {"order_id": "#W1", "item_ids": ["1"], "new_item_ids": ["2"], "payment_method_id": None},
    "Error: Payment method not found",
)


@given(parsers.parse('the gateway\'s span of a call with a null argument, written as "{unit}"'))
def null_span(ctx: Ctx, unit: str) -> None:
    """The gateway writes a JSON null as Rust's unit, `()`, in the span's arguments (24 Oct
    2026, task 72): the attribute is then not JSON."""
    name, _, content = NULL_CALL
    text = (
        '{"payment_method_id": ' + unit + ', "item_ids": ["1"], "order_id": "#W1", '
        '"new_item_ids": ["2"]}'
    )
    span = span_of(0, name, None, content)
    line = json.loads(span_line(span))
    record = line["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    for attribute in record["attributes"]:
        if attribute["key"] == "gen_ai.tool.call.arguments":
            attribute["value"] = {"stringValue": text}
    ctx.spans = list(tool_spans([json.dumps(line)]))


@when("the log records that call with the null argument")
def null_logged(ctx: Ctx) -> None:
    ctx.log = log_of((NULL_CALL,))


@when("the log records that call with another order and the null argument")
def null_other_order(ctx: Ctx) -> None:
    name, arguments, content = NULL_CALL
    ctx.log = log_of(((name, {**arguments, "order_id": "#W3"}, content),))


@then(parsers.parse('the spans and the log diverge at that call: "{text}"'))
def diverge_at(ctx: Ctx, text: str) -> None:
    reason = found(ctx)
    assert reason is not None
    assert text in reason
    assert reason.startswith("call "), reason


@then(parsers.parse('the spans and the log diverge: "{text}"'))
def diverge(ctx: Ctx, text: str) -> None:
    reason = found(ctx)
    assert reason is not None
    assert text in reason


@then("the spans and the log agree")
def agree(ctx: Ctx) -> None:
    assert found(ctx) is None


@then(parsers.parse("the session has {n:d} forwarded tool spans"))
def forwarded(ctx: Ctx, n: int) -> None:
    assert len(session_spans(ctx.spans, SESSION)) == n


@then("the parsed spans carry the session, target, tool, arguments, result and status")
def parsed(ctx: Ctx) -> None:
    spans = tool_spans(ctx.lines)
    assert spans == tuple(spans_of(CALLS))
    assert divergence(ctx.log, session_spans(spans, SESSION), TARGET) is None


NAMES = st.sampled_from(("get_order_details", "cancel_pending_order", "find_user_id_by_email"))
ARGUMENTS = st.dictionaries(
    st.sampled_from(("order_id", "user_id", "reason")),
    st.one_of(st.text(max_size=8), st.integers(-5, 5), st.booleans()),
    max_size=3,
)


@then("for any sequence of agent calls, spans made from the log agree with it")
def law() -> None:
    @settings(max_examples=60, deadline=None)
    @hypothesis_given(
        calls=st.lists(st.tuples(NAMES, ARGUMENTS, st.text(max_size=12)), max_size=6),
        errors=st.lists(st.booleans(), min_size=6, max_size=6),
    )
    def check(calls: list[tuple[str, dict[str, JsonValue], str]], errors: list[bool]) -> None:
        log: tuple[CallLogEntry, ...] = ()
        for index, (name, arguments, content) in enumerate(calls):
            result = ToolResult(call_id=f"a{index}", content=content, error=errors[index])
            log = append_call(
                log, ToolCall(id=f"a{index}", name=name, arguments=arguments), result, "s", "s"
            )
        spans = [
            span_of(i, e.call.name, e.call.arguments, e.result.content, error=e.result.error)
            for i, e in enumerate(log)
        ]
        lines = [span_line(span) for span in reversed(spans)]
        assert divergence(log, session_spans(tool_spans(lines), SESSION), TARGET) is None

    check()


def test_b1336_a_handover_the_log_leaves_out_is_not_a_divergence() -> None:
    """Design note 133: the gateway forwards a team's `hand_over`; the call log leaves it out by
    design, so the witness skips it and still checks every pack call around it."""
    log = log_of(CALLS)
    lookup, cancel = spans_of(CALLS)
    handover = span_of(5, "hand_over", {"to": "jun", "note": "cancel #W1"}, "Handed over to Jun")
    spans = [lookup, handover, cancel.model_copy(update={"span_id": f"{9:016x}"})]
    assert divergence(log, spans, TARGET) is None
    assert divergence(log, [lookup, handover], TARGET) is not None
