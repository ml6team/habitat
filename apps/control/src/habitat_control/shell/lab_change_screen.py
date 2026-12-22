"""Design note 166, part 1: a change set's screen at recorded decisions, in the shell.

`change_screen` asks the changed agent for its next action at the failure points of its
diagnosis's learning tasks and at the agent's guard points, plays no episode, and returns the
screen's record (`ScreenRan` with its change set and its reading). The start's answers at a
point are asked `START_ASKS` times, once a configuration: a point an earlier screen of the
same start configuration asked is read from its record (B166.7). The changed configuration is
asked in rounds of five, a point only while its counts are between the bounds (B166.8).
The reading is `habitat_core.change_screen`'s; this module decides nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

from habitat_core.change_screen import (
    START_ASKS,
    PointReading,
    against_itself,
    ambiguous,
    ask_size,
    guard_order,
    guard_size,
    point_going,
    point_reading,
    readable,
    rights,
    risk_tools,
    rounds,
    screen_reading,
    screen_refusal,
    unreadable_reading,
)
from habitat_core.classes import base_task, task_part
from habitat_core.events import ChangeSetRecorded, ScenariosRan, ScreenRan
from habitat_core.lab_types import (
    SCREENED_FAILURES,
    ActionClass,
    LabConfig,
    PointAnswers,
    ScreenPoint,
    VisitRecord,
)
from habitat_core.scenarios import point_key
from habitat_core.screen import answers_at

from habitat_control.shell.lab import ScreenAsk, Screened
from habitat_control.shell.lab_scenarios import (
    StartRecord,
    _recorded,  # pyright: ignore[reportPrivateUsage]
    _scenarios,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from habitat_control.shell.lab import LabRunner

# The meter's work a change set's screen is tagged with.
WORK = "screen-change-set"
# How many guard candidates the start is asked at for each guard point wanted, so candidates
# that are not readable leave enough that are.
CANDIDATES_A_POINT = 2


class DecisionsExecutor(Protocol):
    """What a change set's screen asks of the executor scoped to its agent: the agent's
    right decisions in visits it passed, and answers at recorded decisions."""

    def guard_candidates(self, visits: Sequence[VisitRecord]) -> tuple[ScreenPoint, ...]: ...

    def screen(self, ask: ScreenAsk) -> Screened: ...


@dataclass(frozen=True, slots=True)
class ScreenOf:
    """What a change set's screen is asked with: the loop and the step it is recorded under,
    the agent and its store, the loop's configuration and the one with the change set, the
    class's learning visits and the tasks it holds out, the agent's survey, and the sizes."""

    loop: int
    step: int
    agent: str
    store: str
    current: LabConfig
    candidate: LabConfig
    changed: ChangeSetRecorded
    learning: tuple[VisitRecord, ...]
    held_out: tuple[str, ...]
    survey: tuple[VisitRecord, ...]
    start: StartRecord
    asks: int
    guard: int
    margin: int
    # Design note 169, part 7 (B169.26): under version 2, the start is asked a second time at
    # the screened points and read against itself.
    again: bool = False


def screen_of(runner: "LabRunner", change_set: str) -> ScreenRan | None:
    """The screen this run recorded for a change set; none when it had none."""
    return next(
        (s for s in _recorded(runner, ScreenRan) if s.change_set == change_set), None
    )  # fmt: skip


def _failure_points(of: ScreenOf) -> list[ScreenPoint]:
    """The failure points of the diagnosis's learning tasks: each failed learning visit's
    located decision, of the kinds a decision can show."""
    return [
        ScreenPoint(
            episode=v.episode, department=v.store, task_id=v.task, seed=0, failure=True,
            turn=v.failure.turn, run=v.run, agent=of.agent,
        )
        for v in of.learning
        if v.outcome != "pass" and v.failure is not None
        and v.failure.turn.kind in SCREENED_FAILURES
    ]  # fmt: skip


def _passed(of: ScreenOf) -> list[VisitRecord]:
    """B166.2: the visits the agent passed with the configuration in effect: its survey's,
    then its visits in the start's run of the processes and in the reference's plays."""
    plays = (of.start.journeys, *of.start.plays, *of.start.reference)
    seen: set[str] = set()
    found: list[VisitRecord] = []
    visits = (*of.survey, *(v for play in plays for j in play for v in j.visits))
    for visit in visits:
        if visit.outcome == "pass" and of.agent in visit.agents and visit.episode not in seen:
            seen.add(visit.episode)
            found.append(visit)
    return found


def _known(runner: "LabRunner", start: LabConfig, own: StartRecord) -> dict[str, PointAnswers]:
    """B166.7: the start's answers the record holds for this start configuration, by point:
    this run's screens, its chain's, then those of the record's other runs of the same start
    configuration and baseline condition version. A point's first record stands."""
    executor = _scenarios(runner)
    screens = list(_recorded(runner, ScreenRan))
    for _, log in executor.chain_logs():
        screens.extend(e.payload for e in log if isinstance(e.payload, ScreenRan))
    mine = next((r for r in _recorded(runner, ScenariosRan) if r.purpose == "start"), None)
    if mine is not None and mine.source:
        for measured in executor.recorded_measurements():
            if measured.config == own.config and measured.baseline == mine.source:
                screens.extend(measured.screens)
    found: dict[str, PointAnswers] = {}
    for screen in screens:
        if screen.change_set is None or screen.start != start:
            continue
        for point, answers in zip(screen.start_points, screen.start_answers, strict=True):
            found.setdefault(point_key(point), answers)
    return found


def _known_again(runner: "LabRunner", start: LabConfig) -> dict[str, PointAnswers]:
    """B169.26: the start's second answers the run and its chain recorded for this start
    configuration, by point: asked once a configuration and point, then read."""
    screens = list(_recorded(runner, ScreenRan))
    for _, log in _scenarios(runner).chain_logs():
        screens.extend(e.payload for e in log if isinstance(e.payload, ScreenRan))
    found: dict[str, PointAnswers] = {}
    for screen in screens:
        if screen.change_set is None or screen.start != start or not screen.start_again:
            continue
        for point, answers in zip(screen.points, screen.start_again, strict=True):
            found.setdefault(point_key(point), answers)
    return found


def change_screen(runner: "LabRunner", of: ScreenOf) -> ScreenRan:
    """B166.1 to B166.8: the screen of one change set, made and returned as its record."""
    began = runner.clock()
    scoped = cast(DecisionsExecutor, _scenarios(runner).for_agent(of.agent, of.store))
    start, candidate = of.current.of_agent(of.agent), of.candidate.of_agent(of.agent)
    failures = _failure_points(of)
    parts = _scenarios(runner).partitions(of.agent, of.store)
    passed = _passed(of)
    # B166.2: never a held-out task: the class's own, and any the partitions hold out or seal.
    held = {
        *(base_task(t) for t in of.held_out),
        *(
            base_task(v.task) for v in passed
            if task_part(v.task, parts) in ("held_out", "sealed")
        ),
    }  # fmt: skip
    wanted = guard_size(of.guard)
    # B169.16: under version 2 every candidate is read for the risks, so they are asked for
    # even when no guard point is wanted.
    every = scoped.guard_candidates(passed) if wanted or of.again else ()
    candidates = (
        guard_order(every, held)[: CANDIDATES_A_POINT * wanted] if wanted else ()
    )  # fmt: skip
    known = _known(runner, start, of.start)
    tokens = 0
    # The start, asked once a configuration at each point (B166.7).
    need = [p for p in (*failures, *candidates) if point_key(p) not in known]
    asked: tuple[PointAnswers, ...] = ()
    if need:
        runner.progress(
            f"learning loop {of.loop}: the screen asks the start {START_ASKS} times at "
            f"{len(need)} decisions the record holds no answer of its for"
        )
        found = scoped.screen(
            ScreenAsk(
                step=of.step, start=start, variants=(start,), points=tuple(need),
                asks=START_ASKS, work=WORK, alone=True,
            )
        )  # fmt: skip
        asked = found.answers[0]
        tokens += found.tokens
        known.update({point_key(p): a for p, a in zip(need, asked, strict=True)})

    def start_classes(point: ScreenPoint) -> tuple[ActionClass, ...]:
        return known[point_key(point)].candidate_classes

    # B166.3: a guard point is a candidate the start answers right often enough.
    guards: list[ScreenPoint] = []
    unreadable: list[PointReading] = []
    for point in candidates:
        if len(guards) >= wanted:
            break
        classes = start_classes(point)
        if readable(rights(point.turn.kind, classes), len(classes)):
            guards.append(point)
        else:
            unreadable.append(unreadable_reading(point, classes))
    points = (*failures, *guards)
    # The change, asked in rounds of five, a point only while its counts are open (B166.8).
    classes_of: dict[str, list[ActionClass]] = {point_key(p): [] for p in points}
    said: dict[str, list[str]] = {point_key(p): [] for p in points}
    used: dict[str, int] = dict.fromkeys(classes_of, 0)
    going = list(points)
    first = 0
    for size in rounds(ask_size(of.asks)):
        if not going:
            break
        runner.progress(
            f"learning loop {of.loop}: the screen asks the changed agent {size} times at "
            f"{len(going)} decisions"
        )
        found = scoped.screen(
            ScreenAsk(
                step=of.step, start=start, variants=(candidate,), points=tuple(going),
                asks=size, work=WORK, first=first, alone=True,
            )
        )  # fmt: skip
        tokens += found.tokens
        for point, answers in zip(going, found.answers[0], strict=True):
            key = point_key(point)
            classes_of[key].extend(answers.candidate_classes)
            said[key].extend(answers.candidate_answers)
            used[key] += answers.candidate_tokens
        first += size
        going = [
            p for p in going
            if point_going(
                p.turn.kind, p.failure, start_classes(p), classes_of[point_key(p)], of.margin
            )
        ]  # fmt: skip
    read = [
        point_reading(
            p, start_classes(p), classes_of[point_key(p)], said[point_key(p)], of.margin
        )
        for p in points
    ]  # fmt: skip
    reading = screen_reading(
        [*read, *unreadable], tuple(c.surface for c in of.changed.change_set.changes)
    )
    screened = [p for p in points if classes_of[point_key(p)]]
    again: tuple[PointAnswers, ...] = ()
    itself = None
    is_ambiguous = False
    if of.again:
        # B169.26: the start asked a second time at the screened points (once a start
        # configuration and point), and read against itself by the same rule.
        known_again = _known_again(runner, start)
        need_again = [p for p in screened if point_key(p) not in known_again]
        if need_again:
            runner.progress(
                f"learning loop {of.loop}: the screen asks the start a second time, "
                f"{START_ASKS} times at {len(need_again)} decisions, to read it against itself"
            )
            found = scoped.screen(
                ScreenAsk(
                    step=of.step, start=start, variants=(start,), points=tuple(need_again),
                    asks=START_ASKS, work=WORK, first=START_ASKS, alone=True,
                )
            )  # fmt: skip
            tokens += found.tokens
            known_again.update(
                {point_key(p): a for p, a in zip(need_again, found.answers[0], strict=True)}
            )
        again = tuple(known_again[point_key(p)] for p in screened)
        itself = against_itself(
            [(p, start_classes(p), known_again[point_key(p)].candidate_classes) for p in screened],
            of.margin,
        )
        is_ambiguous = ambiguous(reading, itself)
    answers = tuple(
        # Both arms at the change's asks: the start's first answers of its ten beside them.
        answers_at(
            index, p.turn.kind,
            (start_classes(p) * 2)[: len(classes_of[point_key(p)])],
            classes_of[point_key(p)],
            candidate_tokens=used[point_key(p)],
            candidate_answers=said[point_key(p)],
        )
        for index, p in enumerate(points)
        if classes_of[point_key(p)]
    )  # fmt: skip
    return ScreenRan(
        step=of.step, attempt=1, variant=1, candidate=candidate, start=start,
        points=tuple(p for p in points if classes_of[point_key(p)]), answers=answers,
        fixes=reading.fixes, breaks=reading.breaks,
        screened_out=screen_refusal(reading) is not None, tokens=tokens,
        seconds=round(max(0.0, runner.clock() - began), 3), reason=reading.text,
        change_set=of.changed.record, loop=of.loop, reading=reading,
        start_points=tuple(need), start_answers=asked,
        start_again=again, itself=itself, ambiguous=is_ambiguous,
        risks=risk_tools((*every, *failures)) if of.again else (),
    )  # fmt: skip
