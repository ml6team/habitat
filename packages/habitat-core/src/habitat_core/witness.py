"""Witness 1: the gateway's tool spans against the runtime's call log (design note 077).

The collector writes the gateway's spans to the trace store as OTLP JSON, one export per
line. `tool_spans` reads the `tools/call` spans that name a session; `divergence` walks a
record's agent-side calls and the session's forwarded spans in order and says where they
first disagree. Pure: the grader's shell reads the file and decides what a divergence means.
"""

import json
from collections.abc import Iterable, Sequence
from typing import cast

from pydantic import BaseModel, ConfigDict, JsonValue

from .episodes import HAND_OVER, CallLogEntry
from .otlp import attributes, records

SESSION_KEY = "habitat.session"
FORWARDED = 200


class ToolSpan(BaseModel):
    """One `tools/call` the gateway handled. `result` and `error` are absent when the gateway
    refused the call and forwarded nothing (HTTP 400, "Unknown tool")."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    session: str
    trace_id: str
    span_id: str
    start: int
    target: str
    tool: str
    arguments: JsonValue
    result: str | None
    error: bool | None
    status: int
    role: str | None = None


def _json(text: object) -> JsonValue:
    if not isinstance(text, str):
        return None
    try:
        return cast(JsonValue, json.loads(text))
    except ValueError:
        return text


# Design note 137 (B137.5): the gateway writes a JSON null in a call's arguments as Rust's unit.
GATEWAY_NULL = "()"


def _gateway_json(text: str) -> str:
    """`text` with every `()` outside a string literal written as `null`."""
    out: list[str] = []
    quoted = escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if quoted:
            out.append(char)
            follows_escape, escaped = escaped, char == "\\" and not escaped
            quoted = follows_escape or char != '"'
        elif text.startswith(GATEWAY_NULL, index):
            out.append("null")
            index += len(GATEWAY_NULL)
            continue
        else:
            quoted = char == '"'
            out.append(char)
        index += 1
    return "".join(out)


def _arguments(text: object) -> JsonValue:
    """A span's arguments: JSON, else JSON once the gateway's `()` is read as null, else the
    text as it stands, which matches no logged call."""
    found = _json(text)
    if isinstance(found, str) and GATEWAY_NULL in found:
        repaired = _json(_gateway_json(found))
        if not isinstance(repaired, str):
            return repaired
    return found


def _result(text: object) -> tuple[str | None, bool | None]:
    """The text the caller read from an MCP result, as the rollout joins it, and its flag."""
    parsed = _json(text)
    if not isinstance(parsed, dict):
        return (None, None) if text is None else (str(text), None)
    blocks = parsed.get("content")
    texts = [
        str(b.get("text", ""))
        for b in (blocks if isinstance(blocks, list) else [])
        if isinstance(b, dict) and b.get("type", "text") == "text"
    ]
    return "\n".join(texts), bool(parsed.get("isError", False))


def tool_spans(lines: Iterable[str]) -> tuple[ToolSpan, ...]:
    """Every gateway `tools/call` span in the lines that names a session."""
    spans: list[ToolSpan] = []
    for line in lines:
        for record in records(line, "resourceSpans", "scopeSpans", "spans"):
            found = attributes(record.get("attributes"))
            session = found.get(SESSION_KEY)
            status = found.get("http.status")
            if found.get("mcp.method.name") != "tools/call" or not isinstance(session, str):
                continue
            if status is None or "gen_ai.tool.name" not in found:
                continue
            result, error = _result(found.get("gen_ai.tool.call.result"))
            role = found.get("habitat.role")
            spans.append(
                ToolSpan(
                    session=session,
                    trace_id=str(record.get("traceId", "")),
                    span_id=str(record.get("spanId", "")),
                    start=int(str(record.get("startTimeUnixNano", "0"))),
                    target=str(found.get("mcp.target", "")),
                    tool=str(found["gen_ai.tool.name"]),
                    arguments=_arguments(found.get("gen_ai.tool.call.arguments")),
                    result=result,
                    error=error,
                    status=int(str(status)),
                    role=role if isinstance(role, str) else None,
                )
            )
    return tuple(spans)


def session_spans(spans: Iterable[ToolSpan], session: str) -> tuple[ToolSpan, ...]:
    """The calls the gateway forwarded naming `session`, in the order they started."""
    return tuple(
        sorted(
            (s for s in spans if s.session == session and s.status == FORWARDED),
            key=lambda s: (s.start, s.span_id),
        )
    )


def span_line(span: ToolSpan) -> str:
    """One span as the collector writes it: the inverse of `tool_spans`, for fixtures and
    the sample run."""

    def attribute(key: str, value: object) -> dict[str, object]:
        if isinstance(value, bool):
            return {"key": key, "value": {"boolValue": value}}
        if isinstance(value, int):
            return {"key": key, "value": {"intValue": str(value)}}
        return {"key": key, "value": {"stringValue": value}}

    attributes = [
        attribute("listener", "mcp"),
        attribute("http.status", span.status),
        attribute("protocol", "mcp"),
        attribute("mcp.method.name", "tools/call"),
        attribute("mcp.target", span.target),
        attribute("mcp.resource.type", "tool"),
        attribute("gen_ai.tool.name", span.tool),
        *([attribute("habitat.role", span.role)] if span.role is not None else []),
        attribute("gen_ai.tool.call.arguments", json.dumps(span.arguments)),
        *(
            [
                attribute(
                    "gen_ai.tool.call.result",
                    json.dumps(
                        {
                            "content": [{"type": "text", "text": span.result}],
                            "isError": bool(span.error),
                        }
                    ),
                )
            ]
            if span.result is not None
            else []
        ),
        attribute(SESSION_KEY, span.session),
    ]
    record: dict[str, object] = {
        "traceId": span.trace_id,
        "spanId": span.span_id,
        "name": "tools/call",
        "kind": 2,
        "startTimeUnixNano": str(span.start),
        "endTimeUnixNano": str(span.start + 1_000_000),
        "attributes": attributes,
        "status": {},
    }
    scope: dict[str, object] = {"scope": {"name": "agentgateway"}, "spans": [record]}
    return json.dumps({"resourceSpans": [{"resource": {}, "scopeSpans": [scope]}]})


def _matches(span: ToolSpan, entry: CallLogEntry, target: str) -> bool:
    seen = entry.shown if entry.shown is not None else entry.result
    return (
        span.target == target
        and span.tool == entry.call.name
        and span.arguments == entry.call.arguments
        and span.result == seen.content
        and span.error == seen.error
    )


def _skippable(span: ToolSpan) -> bool:
    """A forwarded call the runtime answered with an error and need not have logged: an ended
    session, a tool outside the session, another agent's call (notes 013 and 076); or
    Habitat's own `hand_over`, which moves a team session's seat and is never the pack's, so
    the call log leaves it out by design (note 133)."""
    return span.error is True or span.tool == HAND_OVER


def _mismatch(entry: CallLogEntry, span: ToolSpan | None, target: str) -> str:
    where = f"call {entry.seq} ({entry.call.name})"
    if span is not None and span.target == target and span.tool == entry.call.name:
        if span.arguments != entry.call.arguments:
            return f"{where}: the gateway recorded other arguments"
        return f"{where}: the gateway recorded another result"
    return f"{where}: no gateway span records it"


def divergence(calls: Sequence[CallLogEntry], spans: Sequence[ToolSpan], target: str) -> str | None:
    """Where the runtime's agent-side calls and the gateway's forwarded spans of the session
    (in start order, `session_spans`) first disagree; None when they agree. `target` is the
    gateway's name for the session's department."""
    position = 0
    for entry in (e for e in calls if e.call.side == "agent"):
        match = next(
            (i for i in range(position, len(spans)) if _matches(spans[i], entry, target)), None
        )
        if match is None:
            pending = next((s for s in spans[position:] if not _skippable(s)), None)
            return _mismatch(entry, pending, target)
        skipped = next((s for s in spans[position:match] if not _skippable(s)), None)
        if skipped is not None:
            return (
                f"the gateway forwarded a call to {skipped.tool} that the runtime's log leaves out"
            )
        position = match + 1
    rest = next((s for s in spans[position:] if not _skippable(s)), None)
    if rest is not None:
        return f"the gateway forwarded a call to {rest.tool} that the runtime's log leaves out"
    return None
