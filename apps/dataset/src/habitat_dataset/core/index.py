"""The index of interactions (design note 159 §2a and §4, B159.31): an episode's archive and
its place give one row per message and per tool call, in order.

The archive is read as plain JSON (note 150's episode archive: `record.transcript` holds
messages, calls and results in order; `record.calls` names the calling agent of a team). An
archive's turns carry no time of their own, so every row's `at` is its episode's start, and
`ordinal` keeps the order.
"""

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

Kind = Literal["message", "tool_call"]
Speaker = Literal["customer", "agent", "person", "tool"]


@dataclass(frozen=True)
class Place:
    """Where an episode sits in the record: what the archive itself does not say."""

    run: str
    case_id: str
    episode: str
    trace_id: str
    at: datetime
    step: int | None = None
    experiment: str | None = None
    experiment_run: int | None = None
    loop: int | None = None
    department: str | None = None
    process: str | None = None
    agent: str | None = None


@dataclass(frozen=True)
class ToolSpan:
    """A tool call's span of the episode's trace, in order of start."""

    span_id: str
    tool: str


@dataclass(frozen=True)
class Interaction:
    """One row of `harness.interactions`."""

    trace_id: str
    span_id: str | None
    run: str
    case_id: str
    episode: str | None
    step: int | None
    turn: int | None
    ordinal: int
    experiment: str | None
    experiment_run: int | None
    loop: int | None
    department: str | None
    process: str | None
    agent: str | None
    kind: Kind
    speaker: Speaker
    tool: str | None
    failed: bool
    at: datetime
    content: str


def _maps(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [cast(Mapping[str, Any], v) for v in cast(list[object], value) if isinstance(v, Mapping)]


def _span_ids(calls: Sequence[Mapping[str, Any]], spans: Sequence[ToolSpan]) -> dict[str, str]:
    """A call's span id, by the call's id. The archive holds no span id, so the nth call of a
    tool is matched to the nth span of that tool, and only when the trace holds as many spans
    of the tool as the archive holds calls of it; otherwise the row has none."""
    called = Counter(str(c.get("name")) for c in calls)
    traced = Counter(s.tool for s in spans)
    queues = {
        tool: [s.span_id for s in spans if s.tool == tool]
        for tool in called
        if called[tool] == traced[tool]
    }
    found: dict[str, str] = {}
    for call in calls:
        queue = queues.get(str(call.get("name")))
        if queue:
            found[str(call.get("id"))] = queue.pop(0)
    return found


def call_content(tool: str, arguments: object, result: str | None) -> str:
    """A tool call's text in the index: the tool, its arguments, then what it returned."""
    head = f"{tool} {json.dumps(arguments, sort_keys=True, ensure_ascii=False)}"
    return head if result is None else f"{head}\n{result}"


def interactions(
    archive: Mapping[str, Any], place: Place, spans: Sequence[ToolSpan] = ()
) -> tuple[Interaction, ...]:
    """B159.31: one row per message and per tool call of the archive, in order, each with the
    episode's trace id, its place, its speaker and its content.

    - A call and its result are one row, at the call's position; `failed` is the result's
      error.
    - A message of the system is no interaction (an interaction is between a customer, an
      agent and a person) and gets no row.
    - A turn is note 150 §5's, read from the transcript: a message opens one, and a tool call
      belongs to the open turn of its side or opens one.
    - A tool call's speaker is `tool`; its `agent` is the agent that called, none for a call
      of the customer's side.
    """
    record = cast(Mapping[str, Any], archive.get("record") or {})
    transcript = _maps(record.get("transcript"))
    lead = str(archive.get("agent") or place.agent or "") or None
    callers = {
        str(cast(Mapping[str, Any], entry.get("call") or {}).get("id")): str(entry["agent"])
        for entry in _maps(record.get("calls"))
        if entry.get("agent")
    }
    results = {str(t.get("call_id")): t for t in transcript if t.get("kind") == "result"}
    span_of = _span_ids([t for t in transcript if t.get("kind") == "call"], spans)

    def row(
        turn: int, kind: Kind, speaker: Speaker, agent: str | None, content: str, **more: Any
    ) -> Interaction:
        return Interaction(
            trace_id=place.trace_id, run=place.run, case_id=place.case_id, episode=place.episode,
            step=place.step, turn=turn, ordinal=len(rows), experiment=place.experiment,
            experiment_run=place.experiment_run, loop=place.loop, department=place.department,
            process=place.process, agent=agent, kind=kind, speaker=speaker, at=place.at,
            content=content, span_id=more.get("span_id"), tool=more.get("tool"),
            failed=bool(more.get("failed", False)),
        )  # fmt: skip

    rows: list[Interaction] = []
    turn = 0
    open_side: str | None = None
    for item in transcript:
        kind = item.get("kind")
        if kind == "message" and item.get("role") in ("agent", "customer"):
            side = str(item["role"])
            turn += 1
            open_side = side
            speaker: Speaker = "agent" if side == "agent" else "customer"
            agent = lead if side == "agent" else None
            rows.append(row(turn, "message", speaker, agent, str(item.get("content", ""))))
        elif kind == "call":
            side = str(item.get("side") or "agent")
            if open_side != side:
                turn += 1
                open_side = side
            call_id = str(item.get("id"))
            result = results.get(call_id)
            tool = str(item.get("name"))
            rows.append(
                row(
                    turn, "tool_call", "tool",
                    callers.get(call_id, lead) if side == "agent" else None,
                    call_content(
                        tool, item.get("arguments") or {},
                        None if result is None else str(result.get("content", "")),
                    ),
                    span_id=span_of.get(call_id), tool=tool,
                    failed=bool(result.get("error")) if result is not None else False,
                )
            )  # fmt: skip
    return tuple(rows)
