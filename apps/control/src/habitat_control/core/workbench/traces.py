"""The trace's projections over the trace record (design note 150 §5 and §6). Pure.

A session's turns are read from its recorded calls by `habitat_core.trace_record.turns`: an
answered model call opens a turn, the failed attempts before it fold under it, and the tool
calls it led to follow. A session with no recorded call answers `recorded: false` with its
conversation from the episode's archive (B147.5). `complete` says whether the record holds
at least as many answered model calls per role as the episode's archive counted.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.episodes import EpisodeArchive
from habitat_core.trace_record import Call as RecordedCall
from habitat_core.trace_record import turns as turns_of
from habitat_core.voices import Line, lines_of_calls, lines_of_transcript

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.reading import CaseFact
from habitat_control.core.workbench.types import (
    Call,
    CaseTrace,
    ConversationLine,
    RoleTotals,
    SessionTrace,
    TraceLine,
    TraceSession,
    TraceTurn,
)
from habitat_control.core.workbench.words import action_text

NANOS = 1_000_000_000


def _at(nanos: int) -> datetime:
    seconds, rest = divmod(nanos, NANOS)
    return datetime.fromtimestamp(seconds, tz=UTC).replace(microsecond=rest // 1000)


def _seconds(call: RecordedCall) -> float:
    return round(max(call.ended_ns - call.started_ns, 0) / NANOS, 3)


def call_view(
    call: RecordedCall, department: str, declared: Declared, payloads: bool = True
) -> Call:
    """A recorded call as a page reads it: a tool call with its title and whether it can be
    undone, from the workspace's policy (none without one); its payload only when asked."""
    tool = call.kind == "tool"
    return Call(
        span=call.span,
        kind=call.kind,
        role=call.role,
        started_at=_at(call.started_ns),
        seconds=_seconds(call),
        failed=call.failed,
        http_status=call.http_status,
        model=call.model,
        input_tokens=call.input_tokens,
        cached_input_tokens=call.cached_input_tokens,
        output_tokens=call.output_tokens,
        reasoning_tokens=call.reasoning_tokens,
        tool=call.tool,
        title=declared.title(department, call.tool) if tool else None,
        undoable=declared.undoable(department, call.tool) if tool else None,
        sent=call.sent if payloads else None,
        answered=call.answered if payloads else None,
    )


def _line(line: Line, department: str, declared: Declared) -> TraceLine:
    title = declared.title(department, line.tool) if line.voice == "tool" else None
    return TraceLine(**line.model_dump(), title=title)


def customer_messages(archive: EpisodeArchive | None) -> int | None:
    """How many messages the customer said in the episode's archive; none without one."""
    if archive is None:
        return None
    return sum(
        1
        for turn in archive.record.transcript
        if isinstance(turn, Message) and turn.role == "customer"
    )


def lines_of(
    calls: Sequence[RecordedCall],
    archive: EpisodeArchive | None,
    department: str,
    declared: Declared,
) -> tuple[TraceLine, ...]:
    """The session in voices (note 151): from its recorded calls with their payloads, or,
    with none recorded, from its archive's transcript."""
    if calls:
        found = lines_of_calls(calls, customer_messages(archive))
    elif archive is not None:
        found = lines_of_transcript(archive.record.transcript)
    else:
        found = ()
    return tuple(_line(line, department, declared) for line in found)


def totals_of(calls: Sequence[RecordedCall]) -> tuple[RoleTotals, ...]:
    """Per role, its model calls' sums (B150.40)."""
    held: dict[str, list[RecordedCall]] = {}
    for call in calls:
        if call.kind == "model":
            held.setdefault(call.role or "", []).append(call)
    return tuple(
        RoleTotals(
            role=role,
            calls=len(found),
            input_tokens=sum(c.input_tokens or 0 for c in found),
            cached_input_tokens=sum(c.cached_input_tokens or 0 for c in found),
            output_tokens=sum(c.output_tokens or 0 for c in found),
            reasoning_tokens=sum(c.reasoning_tokens or 0 for c in found),
            seconds=round(sum(_seconds(c) for c in found), 3),
        )
        for role, found in sorted(held.items())
    )


def archive_counts(archive: EpisodeArchive) -> dict[str, int]:
    """The model calls the episode's archive counted, per role. A role's model option
    (`agent.dev.resolve@<option>`) is no part of the role a span carries."""
    usage = list(archive.summary.usage) if archive.summary is not None else []
    if archive.record.customer_usage is not None:
        usage.append(archive.record.customer_usage)
    found: dict[str, int] = {}
    for held in usage:
        role = held.role.split("@")[0]
        found[role] = found.get(role, 0) + held.calls
    return found


def complete_of(
    calls: Sequence[RecordedCall], archive: EpisodeArchive | None, playing: bool
) -> bool | None:
    """Whether the record holds as many answered model calls per role as the archive counted
    (a harness's retries may make it more); none while playing, and none when no archive says
    what to expect."""
    if playing or archive is None:
        return None
    answered: dict[str, int] = {}
    for call in calls:
        if call.kind == "model" and not call.failed:
            answered[call.role or ""] = answered.get(call.role or "", 0) + 1
    return all(answered.get(role, 0) >= count for role, count in archive_counts(archive).items())


def conversation_of(
    archive: EpisodeArchive | None, department: str, declared: Declared
) -> tuple[ConversationLine, ...]:
    """A session's conversation from its archive's turns, with no model calls (B147.5)."""
    if archive is None:
        return ()
    lines: list[ConversationLine] = []
    for turn in archive.record.transcript:
        if isinstance(turn, Message):
            if turn.role != "system" and turn.content:
                lines.append(ConversationLine(speaker=turn.role, text=turn.content))
        elif isinstance(turn, ToolCall):
            if turn.side == "agent":
                said = action_text(declared, department, turn.name, turn.arguments)
                lines.append(ConversationLine(speaker="tool", text=said))
        elif isinstance(turn, ToolResult):  # pyright: ignore[reportUnnecessaryIsInstance]
            lines.append(ConversationLine(speaker="tool", text=turn.content))
    return tuple(lines)


def session_trace(
    run: str,
    episode: str,
    department: str,
    calls: Sequence[RecordedCall],
    declared: Declared,
    *,
    archive: EpisodeArchive | None = None,
    playing: bool = False,
    after: int | None = None,
    payloads: bool = True,
) -> SessionTrace:
    """`/api/episodes/{episode}/trace`. `calls` are all the session's recorded calls with
    their payloads; the turns carry them only when `payloads`. With `after`, the turns hold
    only the calls that started later, numbered as in the whole session, so a page adds them
    to what it has; the totals, `complete` and the lines are the whole session's."""
    lines = lines_of(calls, archive, department, declared)
    if not calls:
        return SessionTrace(
            run=run,
            episode=episode,
            recorded=False,
            playing=playing,
            conversation=conversation_of(archive, department, declared),
            next_after=str(after) if after is not None else None,
            lines=lines,
        )
    turns = tuple(
        TraceTurn(
            turn=turn.turn,
            speaker=turn.speaker,
            agent=turn.agent,
            part=turn.part,
            failed=turn.failed,
            calls=tuple(
                call_view(call, department, declared, payloads)
                for call in turn.calls
                if after is None or call.started_ns > after
            ),
        )
        for turn in turns_of(calls)
    )
    return SessionTrace(
        run=run,
        episode=episode,
        recorded=True,
        playing=playing,
        complete=complete_of(calls, archive, playing),
        totals=totals_of(calls),
        turns=tuple(turn for turn in turns if turn.calls),
        next_after=str(max(call.started_ns for call in calls)),
        lines=lines,
    )


def case_trace(
    case: CaseFact,
    *,
    calls: Mapping[str, Sequence[RecordedCall]],
    archives: Mapping[str, EpisodeArchive],
    running: bool = False,
) -> CaseTrace:
    """`/api/cases/{case}/trace`: the case's sessions, one per step, with their counts of
    recorded calls. A person's step has no episode and no trace."""
    sessions: list[TraceSession] = []
    for step in case.steps:
        held = calls.get(step.episode or "", ())
        playing = running and step.episode is not None and not step.ended
        seconds = None
        if step.started_at is not None and step.ended_at is not None:
            seconds = round((step.ended_at - step.started_at).total_seconds(), 3)
        sessions.append(
            TraceSession(
                step=step.step,
                episode=step.episode,
                department=step.department,
                agent=step.agent,
                person=step.person,
                started_at=step.started_at,
                ended_at=step.ended_at,
                seconds=seconds,
                model_calls=sum(call.kind == "model" for call in held),
                tool_calls=sum(call.kind == "tool" for call in held),
                playing=playing,
                complete=complete_of(held, archives.get(step.archive or ""), playing)
                if held
                else None,
            )
        )
    return CaseTrace(
        run=case.run,
        case=case.case,
        recorded=any(s.model_calls or s.tool_calls for s in sessions),
        sessions=tuple(sessions),
    )
