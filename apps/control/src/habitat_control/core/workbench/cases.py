"""The Cases page's projections (design note 150 §6): the list and one case. Pure.

A case is addressed by the run that played it (B150.18) and listed once, under that run. The
list holds every finished case and every case handed to a person, newest first; its counts
equal the rows under each filter, and an outcome not verified is counted as right nowhere
(B150.39). A case of a loop that adopted has another way: the case with the same journey in
the loop's other run of the processes, at the same step (B150.19).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from habitat_core.domain import Message, ToolCall
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import LocatedFailure

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record
from habitat_control.core.workbench.reading import CaseFact, RunReading, StepFact
from habitat_control.core.workbench.types import (
    ActionLine,
    CaseCounts,
    CaseDetail,
    CaseDetailStep,
    CaseFilter,
    CaseListRow,
    CasesPage,
    CaseStep,
    Decided,
    OtherWay,
    PlayedAs,
)
from habitat_control.core.workbench.words import (
    action_text,
    humanised,
    listed,
    located_why,
    process_title,
    tool_words,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
Key = tuple[str, str]


@dataclass(frozen=True)
class Played:
    """Where the record's cases were played: the loop's number and the arm of each case that
    was played in one, the pairs of a loop that adopted (each case with its other way), and
    the located failures the runs of the processes recorded."""

    loops: Mapping[Key, int] = field(default_factory=dict[Key, int])
    arms: Mapping[Key, PlayedAs] = field(default_factory=dict[Key, PlayedAs])
    # A case's other way: the other case's key, and the arm that one was played as.
    pairs: Mapping[Key, tuple[Key, PlayedAs]] = field(
        default_factory=dict[Key, tuple[Key, PlayedAs]]
    )
    located: Mapping[Key, LocatedFailure] = field(default_factory=dict[Key, LocatedFailure])


def played_of(record: Record) -> Played:
    """Read every experiment's loops for where each case was played. A case of a loop's
    `after` is the new way of that loop; the case of its `start` with the same journey is the
    old way, and each is the other's other way, only when the loop adopted."""
    loops: dict[Key, int] = {}
    arms: dict[Key, PlayedAs] = {}
    pairs: dict[Key, tuple[Key, PlayedAs]] = {}
    located: dict[Key, LocatedFailure] = {}
    for reading in record.readings.values():
        located.update(reading.located)
    for row in record.rows:
        reading = record.readings.get(row.run)
        if reading is None:
            continue
        if row.part == "baseline":
            for case in reading.cases:
                arms.setdefault((row.run, case.case), "baseline")
            continue
        if row.part == "proof":
            for case in reading.cases:
                arms.setdefault((row.run, case.case), "fresh")
            continue
        if row.part != "loop":
            continue
        for case in reading.cases:
            loops[(row.run, case.case)] = row.position
        loop = reading.loop
        finished = loop.finished
        adopted = finished is not None and bool(finished.adopted)
        if loop.after is None:
            continue

        def key_of(run: str, episode: str) -> Key | None:
            held = record.readings.get(run)
            case = held.case_of(episode) if held is not None else None
            return (run, case) if case is not None else None

        news = {
            j.journey: key_of(j.visits[0].run, j.visits[0].episode) for j in loop.after.journeys
        }
        for key in news.values():
            if key is not None:
                arms[key] = "new"
        if not adopted or loop.start is None:
            continue
        for journey in loop.start.journeys:
            old = key_of(journey.visits[0].run, journey.visits[0].episode)
            new = news.get(journey.journey)
            if old is None or new is None:
                continue
            pairs[new] = (old, "old")
            # A start's case keeps the pair of the loop it was the new way of.
            pairs.setdefault(old, (new, "new"))
    return Played(loops=loops, arms=arms, pairs=pairs, located=located)


def _located(step: StepFact, run: str, played: Played) -> LocatedFailure | None:
    if step.located is not None:
        return step.located
    return played.located.get((run, step.episode)) if step.episode is not None else None


def step_why(
    step: StepFact,
    run: str,
    played: Played,
    declared: Declared,
    archive: EpisodeArchive | None = None,
) -> str:
    """Why a step went wrong, in a line: where the grader located the failure (on the grade,
    else on the visit of a run of the processes, else in the archive), else the check."""
    located = _located(step, run, played)
    if located is None and archive is not None and archive.grade.turn is not None:
        turn = archive.grade.turn
        located = LocatedFailure(kind=turn.kind, tool=turn.tool, action=turn.action)
    said = located_why(declared, step.department, located) if located is not None else ""
    if said:
        return said
    return step.check[:1].upper() + step.check[1:] if step.check else ""


def case_why(
    case: CaseFact,
    played: Played,
    declared: Declared,
    archives: Mapping[str, EpisodeArchive] | None = None,
) -> str:
    if case.outcome == "to_person":
        return "Waits for a person"
    if case.outcome == "wrong":
        step = next((s for s in case.steps if s.step == case.decided), None)
        if step is None:
            return ""
        archive = (archives or {}).get(step.archive or "")
        return step_why(step, case.run, played, declared, archive)
    if case.outcome == "not_verified":
        step = next((s for s in case.steps if s.outcome == "not_verified"), None)
        check = step.check if step is not None else ""
        return check[:1].upper() + check[1:] if check else "Ended without a grade"
    return ""


def case_title(case: CaseFact, reading: RunReading, declared: Declared) -> str:
    """The recorded title, else the process's; a case in no process reads as the department
    it was at."""
    process = case.process or (case.journey.split("~")[0] if case.journey else None)
    titled = process_title(declared, process, case.title)
    if titled:
        return titled
    department = case.steps[0].department if case.steps else ""
    return reading.departments.get(department) or humanised(department)


def case_row(
    case: CaseFact,
    reading: RunReading,
    played: Played,
    declared: Declared,
    archives: Mapping[str, EpisodeArchive] | None = None,
) -> CaseListRow:
    assert case.outcome is not None
    key = (case.run, case.case)
    decided = case.decided
    return CaseListRow(
        run=case.run,
        case=case.case,
        number=case.number,
        title=case_title(case, reading, declared),
        process=case.process or (case.journey.split("~")[0] if case.journey else None),
        outcome=case.outcome,
        why=case_why(case, played, declared, archives),
        finished_at=case.finished_at,
        loop=played.loops.get(key),
        played_as=played.arms.get(key),
        steps=tuple(
            CaseStep(
                step=step.step,
                department=step.department,
                agent=step.agent,
                person=step.person,
                outcome=step.outcome,
                decided=step.step == decided,
            )
            for step in case.steps
        ),
    )


def _when(case: CaseFact) -> datetime:
    times = [case.finished_at, *(s.ended_at or s.started_at for s in case.steps)]
    return max((t for t in times if t is not None), default=EPOCH)


def is_practice(case: CaseFact, reading: RunReading) -> bool:
    """Whether the case is a learning loop's own practice: a lone episode its learners or its
    environment search played. A loop's cases are those of its runs of the processes (note
    147, check 3); its practice is listed nowhere, and stays addressable by its run."""
    in_loop = reading.loop.start is not None or reading.loop.finished is not None
    return in_loop and case.journey is None


def listed_cases(
    readings: Sequence[RunReading], agent: str | None = None
) -> tuple[tuple[CaseFact, RunReading], ...]:
    """Every finished case and every case handed to a person of the runs, newest first; with
    `agent`, those with a step of that agent. A learning loop's practice episodes are none
    of them."""
    found = [
        (case, reading)
        for reading in readings
        for case in reading.cases
        if case.outcome is not None
        and not is_practice(case, reading)
        and (agent is None or any(step.agent == agent for step in case.steps))
    ]
    found.sort(key=lambda held: (_when(held[0]), held[0].run, held[0].number), reverse=True)
    return tuple(found)


def cases_page(
    readings: Sequence[RunReading],
    played: Played,
    declared: Declared,
    *,
    agent: str | None = None,
    chosen: CaseFilter = "all",
    after: str | None = None,
    limit: int = 50,
) -> CasesPage:
    """`/api/cases`. `after` is the number of rows already shown, as `next_after` gave it."""
    held = listed_cases(readings, agent)
    counts = CaseCounts(
        all=len(held),
        wrong=sum(case.outcome == "wrong" for case, _ in held),
        not_verified=sum(case.outcome == "not_verified" for case, _ in held),
        to_person=sum(case.outcome == "to_person" for case, _ in held),
    )
    shown = [(c, r) for c, r in held if chosen == "all" or c.outcome == chosen]
    start = int(after) if after is not None and after.isdigit() else 0
    page = shown[start : start + limit]
    return CasesPage(
        counts=counts,
        cases=tuple(case_row(case, reading, played, declared) for case, reading in page),
        next_after=str(start + limit) if start + limit < len(shown) else None,
    )


def action_lines(
    archive: EpisodeArchive | None, department: str, declared: Declared
) -> tuple[ActionLine, ...]:
    """What an agent did in a session, in order: the messages it received and sent and its
    actions, each action as its tool's title and main arguments (note 147 §3)."""
    if archive is None:
        return ()
    failed = {entry.call.id: entry.result.error for entry in archive.record.calls}
    lines: list[ActionLine] = []
    for turn in archive.record.transcript:
        if isinstance(turn, Message):
            if turn.role == "system" or not turn.content:
                continue
            kind = "sent" if turn.role == "agent" else "received"
            lines.append(ActionLine(kind=kind, text=turn.content))
        elif isinstance(turn, ToolCall) and turn.side == "agent":
            lines.append(
                ActionLine(
                    kind="action",
                    text=action_text(declared, department, turn.name, turn.arguments),
                    tool=turn.name,
                    title=declared.title(department, turn.name),
                    arguments=dict(turn.arguments),
                    undoable=declared.undoable(department, turn.name),
                    failed=bool(failed.get(turn.id, False)),
                )
            )
    return tuple(lines)


def did(step: StepFact, archive: EpisodeArchive | None, declared: Declared) -> str:
    """What was done at a step, in a line: the changes it made, by their tools' titles."""
    if step.person:
        return "A person took it over"
    if archive is None:
        return "Handed it to a person" if step.handed else ""
    changed = [
        tool_words(declared, step.department, entry.call.name)
        for entry in archive.record.calls
        if entry.before != entry.after and not entry.result.error
    ]
    made = list(dict.fromkeys(changed))
    said = listed(made) if made else "Changed nothing"
    return f"{said}, then handed it to a person" if step.handed else said


def case_detail(
    case: CaseFact,
    reading: RunReading,
    played: Played,
    declared: Declared,
    *,
    archives: Mapping[str, EpisodeArchive],
    recorded: Mapping[str, tuple[int, int]],
    other: tuple[CaseFact, PlayedAs] | None = None,
) -> CaseDetail:
    """`/api/cases/{case}`: the case's path, what was done at the step that decided it and
    why, and its other way at the same step."""
    # The row is the list's, word for word; why the deciding step went wrong may say more
    # here, where the step's archive is read (an older lone episode's located failure).
    row = case_row(case, reading, played, declared)
    steps = tuple(
        CaseDetailStep(
            **shown.model_dump(),
            episode=step.episode,
            did=did(step, archives.get(step.archive or ""), declared),
            recorded=step.episode is not None and step.episode in recorded,
        )
        for shown, step in zip(row.steps, case.steps, strict=True)
    )
    decided = None
    at = case.decided
    if at is not None:
        step = case.steps[at]
        decided = Decided(
            step=at,
            lines=action_lines(archives.get(step.archive or ""), step.department, declared),
            why=case_why(case, played, declared, archives),
        )
    other_way = None
    if other is not None and (reached := other[0].outcome) is not None:
        found, arm = other
        same = at if at is not None else found.decided
        if same is None or same >= len(found.steps):
            same = len(found.steps) - 1
        step = found.steps[same] if 0 <= same < len(found.steps) else None
        other_way = OtherWay(
            run=found.run,
            case=found.case,
            played_as=arm,
            outcome=reached,
            lines=action_lines(archives.get(step.archive or ""), step.department, declared)
            if step is not None
            else (),
        )
    return CaseDetail(row=row, steps=steps, decided=decided, other_way=other_way)


def other_case(case: CaseFact, played: Played, record: Record) -> tuple[CaseFact, PlayedAs] | None:
    """The case's other way (B150.19), or none when it was played one way."""
    pair = played.pairs.get((case.run, case.case))
    if pair is None:
        return None
    (run, name), arm = pair
    reading = record.readings.get(run)
    found = reading.case(name) if reading is not None else None
    return (found, arm) if found is not None else None
