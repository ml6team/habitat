"""A session's lines, each in one voice (design note 151 §1 and §1a). Pure.

Every line of a trace is the customer's, the agent's, its reasoning, a tool's, a hand-over or
the end. An agent's model and tool calls between two lines of another voice are one chain:
the thoughts before its tool calls, with the reply it wrote beside each (a note: the customer
never saw it), and the tool calls themselves. Only the reply of an answer that calls no tool is
said. An answer with no reply in either of the harness's forms is a hop the harness could not
read; consecutive ones fold into one line. A triage call is a reasoning line, never said.

The lines are read from the recorded calls with their payloads, or, when none were recorded,
from the episode's archive, so a page draws one shape and parses no message.
"""

import json
import re
from collections.abc import Iterable, Sequence
from typing import Literal

from pydantic import Field, JsonValue

from habitat_core.domain import Message, ToolCall, ToolResult, Value
from habitat_core.trace_record import Call, ordered, speaker_of

STOP = "###STOP###"
HAND_OVER = "hand_over"
NANOS = 1_000_000_000

Voice = Literal["customer", "agent", "reasoning", "tool", "handover", "end"]
Kind = Literal["said", "note", "thought", "sorted", "unread", "failed"]

_REPLY = re.compile(r"\[\[ ## reply ## \]\]\s*(.*?)\s*(?:\[\[ ## |\Z)", re.S)
_TOOLS = re.compile(r"\[\[ ## tool_calls ## \]\]\s*(.*?)\s*(?:\[\[ ## |\Z)", re.S)
_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Line(Value):
    """One line of a session in one voice. `chain` numbers the chain a reasoning or tool line
    belongs to; `count` is how many calls a folded line stands for; `spans` the recorded calls
    it comes from (none from the archive)."""

    voice: Voice
    kind: Kind | None = None
    chain: int | None = None
    agent: str | None = None
    text: str | None = None
    count: int = Field(default=1, ge=1)
    spans: tuple[str, ...] = ()
    reasoning_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None
    tool: str | None = None
    arguments: dict[str, JsonValue] | None = None
    result: str | None = None
    failed: bool = False
    to: str | None = None


# Reading payloads


def _loads(text: str | None) -> object:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def message_text(answered: str | None) -> str:
    """A model call's answer as text: its messages joined, whatever their recorded shape."""
    found = _loads(answered)
    if isinstance(found, str):
        return found
    if isinstance(found, list):
        parts: list[str] = []
        for item in found:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                content = item.get("content")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                if isinstance(content, str):
                    parts.append(content)
                else:
                    for part in item.get("parts") or []:  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                        if isinstance(part, dict) and isinstance(part.get("content"), str):  # pyright: ignore[reportUnknownMemberType]
                            parts.append(part["content"])  # pyright: ignore[reportUnknownArgumentType]
        return "".join(parts)
    return "" if found is None else json.dumps(found)


def answer_of(text: str) -> tuple[str | None, bool]:
    """The reply and whether the answer calls a tool, from the harness's answer form or its
    JSON form; no reply when the answer is in neither."""
    reply = _REPLY.search(text)
    if reply is not None:
        tools = _TOOLS.search(text)
        return reply.group(1).strip(), tools is not None and _calls_tools(tools.group(1))
    found = _loads(text.strip())
    if isinstance(found, dict) and "reply" in found:
        said = found.get("reply")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        calls = found.get("tool_calls")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        return (said.strip() if isinstance(said, str) else ""), calls not in (None, [], {})
    return None, False


def _calls_tools(body: str) -> bool:
    found = _loads(body.strip())
    if isinstance(found, dict):
        found = found.get("tool_calls")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return isinstance(found, list) and len(found) > 0  # pyright: ignore[reportUnknownArgumentType]


def tool_result(answered: str | None) -> tuple[str, bool]:
    """A tool call's result as text and whether it says it is an error (MCP `isError`)."""
    found = _loads(answered)
    if isinstance(found, dict):
        content = found.get("content")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        texts: list[str] = []
        if isinstance(content, list):
            for part in content:  # pyright: ignore[reportUnknownVariableType]
                if isinstance(part, dict) and isinstance(part.get("text"), str):  # pyright: ignore[reportUnknownMemberType]
                    texts.append(part["text"])  # pyright: ignore[reportUnknownArgumentType]
        return "\n".join(texts), found.get("isError") is True  # pyright: ignore[reportUnknownMemberType]
    if found is None:
        return "", False
    return found if isinstance(found, str) else json.dumps(found), False


def _arguments(sent: str | None) -> dict[str, JsonValue]:
    found = _loads(sent)
    return found if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _seconds(call: Call) -> float:
    return round(max(call.ended_ns - call.started_ns, 0) / NANOS, 3)


def _sum(values: Iterable[int | None]) -> int | None:
    held = [value for value in values if value is not None]
    return sum(held) if held else None


def _counted(tokens: int | None) -> int | None:
    return tokens if tokens else None


# The lines


class _Lines:
    """Lines as they are read. An agent's work waits until a line of another voice settles it:
    then its last reply that calls no tool is said, when the customer or a hand-over follows,
    and every other model and tool call is a hop of a chain."""

    def __init__(self) -> None:
        self.lines: list[Line] = []
        self.work: list[Line] = []
        self.chains = 0

    def add(self, line: Line) -> None:
        self.settle(speaks=False)
        self.lines.append(line)

    def settle(self, speaks: bool) -> None:
        said = (
            max((i for i, line in enumerate(self.work) if line.voice == "agent"), default=-1)
            if speaks
            else -1
        )
        chain: int | None = None
        for index, line in enumerate(self.work):
            if index == said:
                self.lines.append(line)
                chain = None
                continue
            if line.voice == "agent":
                line = line.model_copy(update={"voice": "reasoning", "kind": "thought"})
            if chain is None:
                self.chains += 1
                chain = self.chains
            line = line.model_copy(update={"chain": chain})
            last = self.lines[-1] if self.lines else None
            if (
                line.kind == "unread"
                and last is not None
                and last.kind == "unread"
                and last.chain == chain
            ):
                self.lines[-1] = last.model_copy(
                    update={
                        "count": last.count + 1,
                        "spans": (*last.spans, *line.spans),
                        "reasoning_tokens": _sum((last.reasoning_tokens, line.reasoning_tokens)),
                        "output_tokens": _sum((last.output_tokens, line.output_tokens)),
                        "seconds": round((last.seconds or 0) + (line.seconds or 0), 3),
                    }
                )
                continue
            self.lines.append(line)
        self.work = []


def _customer(held: _Lines, text: str, spans: tuple[str, ...], ended: bool) -> bool:
    """The customer's words, and the end when they hold the stop mark; after the end, its note
    for its next visit. Answers whether the conversation has ended."""
    held.settle(speaks=not ended)
    if ended:
        if text.strip():
            held.add(Line(voice="customer", kind="note", text=text.strip(), spans=spans))
        return True
    words = text.replace(STOP, "").strip()
    if words:
        held.add(Line(voice="customer", kind="said", text=words, spans=spans))
    if STOP in text:
        held.add(Line(voice="end"))
        return True
    return False


def _model(call: Call, agent: str | None, kind: Kind | None, text: str | None = None) -> Line:
    """A model call's line: the agent's words when it has no kind, else a reasoning line."""
    return Line(
        voice="agent" if kind is None else "reasoning",
        kind=kind,
        agent=agent,
        text=text,
        spans=(call.span,),
        reasoning_tokens=_counted(call.reasoning_tokens),
        output_tokens=call.output_tokens,
        seconds=_seconds(call),
    )


def lines_of_calls(calls: Sequence[Call], customer_messages: int | None = None) -> tuple[Line, ...]:
    """A session's lines from its recorded calls with their payloads, in order of start. With
    `customer_messages`, the count of the customer's messages in the episode's archive, the
    customer's answered calls after that many are its note for its next visit, even when the
    conversation ended without the stop mark (a visit that ran out of steps)."""
    held = _Lines()
    ended = False
    spoken = 0
    for call in ordered(calls):
        speaker, agent, part = speaker_of(call.role)
        if call.kind == "model" and speaker == "customer":
            if not call.failed:
                spoken += 1
                over = customer_messages is not None and spoken > customer_messages
                ended = _customer(held, message_text(call.answered), (call.span,), ended or over)
            continue
        if call.kind == "model":
            if call.failed:
                held.work.append(_model(call, agent, "failed"))
                continue
            text = message_text(call.answered)
            if part == "triage":
                label = text.strip()
                held.add(_model(call, agent, "sorted", label if _LABEL.match(label) else None))
                continue
            reply, calls_tools = answer_of(text)
            if reply is None:
                held.work.append(_model(call, agent, "unread"))
            elif calls_tools or not reply:
                held.work.append(_model(call, agent, "thought", reply or None))
            else:
                held.work.append(_model(call, agent, None, reply))
            continue
        arguments = _arguments(call.sent)
        if call.tool == HAND_OVER:
            held.settle(speaks=True)
            held.add(_handover(arguments, agent, (call.span,), _seconds(call)))
            continue
        result, error = tool_result(call.answered)
        held.work.append(
            Line(
                voice="tool",
                agent=agent,
                spans=(call.span,),
                seconds=_seconds(call),
                tool=call.tool,
                arguments=arguments,
                result=result,
                failed=call.failed or error,
            )
        )
    held.settle(speaks=False)
    return tuple(held.lines)


def _handover(
    arguments: dict[str, JsonValue],
    agent: str | None,
    spans: tuple[str, ...],
    seconds: float | None,
) -> Line:
    to = arguments.get("to")
    note = arguments.get("note")
    return Line(
        voice="handover",
        agent=agent,
        to=to if isinstance(to, str) else None,
        text=note if isinstance(note, str) else None,
        spans=spans,
        seconds=seconds,
    )


def lines_of_transcript(transcript: Sequence[Message | ToolCall | ToolResult]) -> tuple[Line, ...]:
    """An unrecorded session's lines from its archive's transcript: the same voices, with no
    reasoning (the archive holds none) and no recorded call. Every agent message was said."""
    held = _Lines()
    ended = False
    at: dict[str, int] = {}
    for turn in transcript:
        if isinstance(turn, Message):
            if turn.role == "customer":
                ended = _customer(held, turn.content, (), ended)
                at = {}
            elif turn.role == "agent" and turn.content.strip():
                held.work.append(Line(voice="agent", text=turn.content.strip()))
                held.settle(speaks=True)
                at = {}
        elif isinstance(turn, ToolCall):
            if turn.name == HAND_OVER:
                held.settle(speaks=True)
                held.add(_handover(turn.arguments, None, (), None))
                at = {}
                continue
            at[turn.id] = len(held.work)
            held.work.append(
                Line(
                    voice="tool",
                    agent=None if turn.side == "agent" else turn.side,
                    tool=turn.name,
                    arguments=dict(turn.arguments),
                )
            )
        elif isinstance(turn, ToolResult):  # pyright: ignore[reportUnnecessaryIsInstance]
            index = at.get(turn.call_id)
            if index is not None and index < len(held.work):
                held.work[index] = held.work[index].model_copy(
                    update={"result": turn.content, "failed": turn.error}
                )
    held.settle(speaks=False)
    return tuple(held.lines)
