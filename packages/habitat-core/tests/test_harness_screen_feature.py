"""Step definitions for features/harness_screen.feature (design note 166: the screen's spec,
a reading counted by task, the guard points and a screen's reading)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.arm_record import recorded_arm
from habitat_core.change_screen import (
    PointReading,
    ScreenReading,
    guard_order,
    guard_size,
    point_going,
    point_reading,
    readable,
    reading_lines,
    rounds,
    screen_reading,
    screen_refusal,
)
from habitat_core.events import VisitsReplayed
from habitat_core.harness_clock import Tick, loop_clock
from habitat_core.harness_loop import (
    ChangeSetInHand,
    LoopState,
    PlanInHand,
    fixed_next,
    legal_moves,
    move_problem,
)
from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.lab_types import (
    ActionClass,
    LabConfig,
    LocatedTurn,
    ReplayVerdict,
    ScreenPoint,
    VisitRecord,
    VisitTarget,
)
from habitat_core.scenarios import replay_verdict

scenarios("../features/harness_screen.feature")


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    changed: list[VisitRecord] = field(default_factory=list[VisitRecord])
    unchanged: list[VisitRecord] = field(default_factory=list[VisitRecord])
    verdict: ReplayVerdict | None = None
    records: list[VisitsReplayed] = field(default_factory=list[VisitsReplayed])
    arm: Any = None
    asked: list[str] = field(default_factory=list[str])
    state: LoopState | None = None
    candidates: list[ScreenPoint] = field(default_factory=list[ScreenPoint])
    held_out: set[str] = field(default_factory=set[str])
    ordered: tuple[ScreenPoint, ...] = ()
    readings: list[PointReading] = field(default_factory=list[PointReading])
    reading: ScreenReading | None = None
    point: tuple[bool, int] = (False, 0)
    ticks: list[Tick] = field(default_factory=list[Tick])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _spec(**harness: Any) -> dict[str, Any]:
    return {
        "version": 0, "kind": "layers", "subject": "scenarios", "chain": True,
        "seeds": [0, 1, 2], "lab_runner": "claude-code", "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "reference_plays": 10,
        "harness": {"agents": ["kai", "dev"], **harness},
    }  # fmt: skip


# --- B166.9, B166.1: the spec ---------------------------------------------------------------------


@given("a harness spec with a screen and no check")
def screen_alone(ctx: Ctx) -> None:
    ctx.spec = _spec(screen={})


@given("a harness spec with a screen, a check and the arm played ahead")
def screen_ahead(ctx: Ctx) -> None:
    ctx.spec = _spec(screen={}, check={"plays": 5}, ahead=True)


@given(parsers.parse("a harness spec with a check and a screen whose {name} is {value:d}"))
def screen_field(ctx: Ctx, name: str, value: int) -> None:
    ctx.spec = _spec(screen={name: value}, check={"plays": 5})


@given("a harness spec with a check and no screen")
def no_screen(ctx: Ctx) -> None:
    ctx.spec = _spec(check={"plays": 5})


@given("a harness spec with a check and an empty screen")
def empty_screen(ctx: Ctx) -> None:
    ctx.spec = _spec(screen={}, check={"plays": 5})


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "harness.yaml")


@then(parsers.re(r'it is refused at "(?P<name>[^"]+)", saying "(?P<words>[^"]*)"'))
def refused(ctx: Ctx, name: str, words: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    found = [p for p in ctx.loaded if name in p.path]
    assert found, ctx.loaded
    assert any(words in p.message for p in found), found


@then("it loads, and its record names no screen")
def no_field(ctx: Ctx) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert "screen" not in ctx.loaded.model_dump(mode="json")["harness"]


@then(
    parsers.parse(
        "it loads with a screen of {asks:d} asks, {guard:d} guard points and a margin of {margin:d}"
    )
)
def sizes(ctx: Ctx, asks: int, guard: int, margin: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.harness is not None
    screen = ctx.loaded.harness.screen
    assert screen is not None
    assert (screen.asks, screen.guard, screen.margin) == (asks, guard, margin)


# --- B166.12: one pair a task ---------------------------------------------------------------------


def _visit(task: int, replay: int, passed: bool) -> VisitRecord:
    return VisitRecord(
        store="airline", task=str(task), agent="dev", episode=f"e-{task}-{replay}-{passed}",
        run="r", outcome="pass" if passed else "fail", seconds=300.0,
    )  # fmt: skip


def _task(ctx: Ctx, task: int, with_change: int, without: int, replays: int = 3) -> None:
    ctx.changed += [_visit(task, r, r < with_change) for r in range(replays)]
    ctx.unchanged += [_visit(task, r, r < without) for r in range(replays)]


@given(
    parsers.parse(
        "held-out replays of 6 tasks 3 times a side: the change won every replay of {won:d} "
        "tasks, lost every replay of {lost:d} and tied {tied:d}"
    )
)
def six_tasks(ctx: Ctx, won: int, lost: int, tied: int) -> None:
    assert won + lost + tied == 6
    shapes = [(3, 0)] * won + [(0, 3)] * lost + [(3, 3)] * tied
    for task, (mine, theirs) in enumerate(shapes):
        _task(ctx, task, mine, theirs)


@given(
    "held-out replays of 2 tasks 3 times a side where the change passed 2 and 1 replays and "
    "the start 1 and 1"
)
def two_tasks(ctx: Ctx) -> None:
    _task(ctx, 0, 2, 1)
    _task(ctx, 1, 1, 1)


@when(parsers.parse("they are judged by task for the {route} route with a margin of {margin:f}"))
def judged_by_task(ctx: Ctx, route: str, margin: float) -> None:
    ctx.verdict = replay_verdict(
        ctx.changed, ctx.unchanged, route, margin=margin, by_task=True  # type: ignore[arg-type]
    )  # fmt: skip


@when(parsers.parse("they are judged for the {route} route with a margin of {margin:f}"))
def judged(ctx: Ctx, route: str, margin: float) -> None:
    ctx.verdict = replay_verdict(ctx.changed, ctx.unchanged, route, margin=margin)  # type: ignore[arg-type]


@then(parsers.parse('the change is not adopted, and the words read "{words}"'))
def not_adopted(ctx: Ctx, words: str) -> None:
    assert ctx.verdict is not None
    assert not ctx.verdict.adopted
    assert ctx.verdict.text == words


@then(parsers.parse('the change is adopted, and the words read "{words}"'))
def adopted(ctx: Ctx, words: str) -> None:
    assert ctx.verdict is not None
    assert ctx.verdict.adopted
    assert ctx.verdict.text == words


@then(
    parsers.parse(
        "the verdict holds {wins:d} pairs won and {losses:d} lost, and {won:d} tasks won, "
        "{lost:d} lost and {tied:d} tied"
    )
)
def holds_both(ctx: Ctx, wins: int, losses: int, won: int, lost: int, tied: int) -> None:
    v = ctx.verdict
    assert v is not None
    assert (v.wins, v.losses) == (wins, losses)
    assert (v.tasks_won, v.tasks_lost, v.tasks_tied) == (won, lost, tied)


@then(parsers.parse("the verdict holds {won:d} task won, {lost:d} lost and {tied:d} tied"))
def holds_tasks(ctx: Ctx, won: int, lost: int, tied: int) -> None:
    v = ctx.verdict
    assert v is not None
    assert (v.tasks_won, v.tasks_lost, v.tasks_tied) == (won, lost, tied)


@then("the verdict's record names no task count")
def no_tasks(ctx: Ctx) -> None:
    assert ctx.verdict is not None
    assert not any(k.startswith("tasks_") for k in ctx.verdict.model_dump(mode="json"))


# --- Part 2 (B166.10, B166.11): the arm without the change, from the record -----------------------

CONFIG = LabConfig(context="sha256:" + "a" * 64, harness=None)


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def _survey_target(task: str) -> VisitTarget:
    return VisitTarget(
        scenario="survey", journey="", visit=0, store="telecom", task=task, run="r-survey",
        episode=f"survey-{task}", agent="kai",
    )  # fmt: skip


def _plays(task: str, run: str, replays: int) -> tuple[VisitRecord, ...]:
    return tuple(
        VisitRecord(
            store="telecom", task=task, agent="kai", episode=f"{run}-{task}-r{n}", run=run,
            outcome="pass", seconds=300.0,
        )
        for n in range(1, replays + 1)
    )  # fmt: skip


def _record(
    targets: list[VisitTarget], run: str, replays: int, read_from: tuple[str, ...] = ()
) -> VisitsReplayed:
    arm = tuple(_plays(t.task, run, replays) for t in targets)
    verdict = replay_verdict(
        [v for t in arm for v in t], [v for t in arm for v in t], "quality", margin=0.2
    )
    return VisitsReplayed(
        step=0, layer="prompt", agent="kai", candidate=CONFIG, targets=tuple(targets),
        changed=arm, unchanged=arm, verdict=verdict, purpose="trial", unchanged_from=read_from,
    )  # fmt: skip


@given(
    parsers.parse('recorded replays of tasks "{tasks}" {replays:d} times each in the run "{run}"')
)
def recorded(ctx: Ctx, tasks: str, replays: int, run: str) -> None:
    ctx.records.append(_record([_survey_target(t) for t in _names(tasks)], run, replays))


@given(
    parsers.parse(
        'recorded replays of tasks "{tasks}" {replays:d} times each in the run "{run}" whose arm '
        'was read from "{source}"'
    )
)
def recorded_read(ctx: Ctx, tasks: str, replays: int, run: str, source: str) -> None:
    ctx.records.append(
        _record([_survey_target(t) for t in _names(tasks)], run, replays, read_from=(source,))
    )


def _visit_target(episode: str) -> VisitTarget:
    return VisitTarget(
        scenario="cancelled_trip", journey="cancelled_trip~scenarios", visit=0, store="airline",
        task="42", run="r-start", episode=episode, agent="dev",
    )  # fmt: skip


@given(
    parsers.parse(
        'recorded replays of the cancelled trip\'s Airline visit, of the play "{episode}", '
        '{replays:d} times in the run "{run}"'
    )
)
def recorded_visit(ctx: Ctx, episode: str, replays: int, run: str) -> None:
    ctx.records.append(_record([_visit_target(episode)], run, replays))


@when(
    parsers.parse('the arm without the change is read for tasks "{tasks}" {replays:d} times each')
)
def read_arm(ctx: Ctx, tasks: str, replays: int) -> None:
    ctx.asked = _names(tasks)
    ctx.arm = recorded_arm([_survey_target(t) for t in ctx.asked], replays, ctx.records)


@when(
    parsers.parse(
        'the arm without the change is read for that visit of the play "{episode}" {replays:d} '
        "times"
    )
)
def read_visit_arm(ctx: Ctx, episode: str, replays: int) -> None:
    ctx.arm = recorded_arm([_visit_target(episode)], replays, ctx.records)


@then("no arm is read")
def no_arm(ctx: Ctx) -> None:
    assert ctx.arm is None


@then(parsers.parse("the arm holds {replays:d} plays of each task, in the order asked"))
def arm_whole(ctx: Ctx, replays: int) -> None:
    arm, _ = ctx.arm
    assert [[v.task for v in target] for target in arm] == [[t] * replays for t in ctx.asked]


@then(parsers.parse('each task\'s plays are "{first}" twice and then "{second}" once'))
def newest_first(ctx: Ctx, first: str, second: str) -> None:
    arm, _ = ctx.arm
    for target in arm:
        assert [v.run for v in target] == [first, first, second]


@then(parsers.parse('the arm names the runs "{runs}"'))
def arm_runs(ctx: Ctx, runs: str) -> None:
    _, named = ctx.arm
    assert list(named) == _names(runs)


# --- Part 1: the move and the table of moves (B166.6, B166.9) -------------------------------------

CHANGE_SET = "sha256:" + "c" * 64
PLAN = "sha256:" + "d" * 64
DIAGNOSIS = "sha256:" + "e" * 64


def _state(*, screen: bool, seen: str | None = None) -> LoopState:
    return LoopState(
        surveyed=True, diagnosed=True, agents=("kai",), screen=screen,
        plans=(PlanInHand(record=PLAN, diagnosis=DIAGNOSIS, implemented=True),),
        change_sets=(
            ChangeSetInHand.model_validate(
                {"record": CHANGE_SET, "diagnosis": DIAGNOSIS, "plan": PLAN, "agent": "kai",
                 "screen": seen}
            ),
        ),
    )  # fmt: skip


@given("a loop's state without a screen that holds a change set written in this loop")
def state_without(ctx: Ctx) -> None:
    ctx.state = _state(screen=False)


@given("a loop's state under a screen that holds a change set written in this loop")
def state_with(ctx: Ctx) -> None:
    ctx.state = _state(screen=True)


@given("a loop's state under a screen that holds a change set whose screen broke a guard point")
def state_broken(ctx: Ctx) -> None:
    ctx.state = _state(screen=True, seen="breaks")


@when("its screen holds")
def screen_holds(ctx: Ctx) -> None:
    ctx.state = _state(screen=True, seen="holds")


def _legal(ctx: Ctx) -> list[str]:
    assert ctx.state is not None
    return [m.move for m in legal_moves(ctx.state)]


@then('the legal moves hold no "screen"')
def no_screen_move(ctx: Ctx) -> None:
    assert "screen" not in _legal(ctx)


@then('the legal moves hold "implement", "trial" and "run_loop", and no second screen of it')
def all_legal(ctx: Ctx) -> None:
    assert {"implement", "trial", "run_loop"} <= set(_legal(ctx))
    assert "screen" not in _legal(ctx)
    assert ctx.state is not None
    for move in ("trial", "run_loop"):
        assert move_problem(move, {"change_set": CHANGE_SET}, ctx.state) is None
    assert "has had its screen" in (
        move_problem("screen", {"change_set": CHANGE_SET}, ctx.state) or ""
    )
    assert move_problem("implement", {"plan": PLAN}, ctx.state) is None


@then(parsers.parse('a screen of that change set is refused, saying "{words}"'))
def screen_refused(ctx: Ctx, words: str) -> None:
    assert ctx.state is not None
    assert words in (move_problem("screen", {"change_set": CHANGE_SET}, ctx.state) or "")


@then(
    parsers.parse('a screen of that change set with {name} {value:d} is refused, saying "{words}"')
)
def size_refused(ctx: Ctx, name: str, value: int, words: str) -> None:
    assert ctx.state is not None
    found = move_problem("screen", {"change_set": CHANGE_SET, name: value}, ctx.state)
    assert words.strip() in (found or "")


@then(parsers.parse('the fixed order\'s next move is "{move}"'))
def next_is(ctx: Ctx, move: str) -> None:
    assert ctx.state is not None
    found, arguments = fixed_next(ctx.state)
    assert found == move
    assert arguments.get("change_set") == CHANGE_SET


@then("the fixed order's next move is not a trial of that change set")
def next_is_no_trial(ctx: Ctx) -> None:
    assert ctx.state is not None
    found, _ = fixed_next(ctx.state)
    assert found not in ("trial", "run_loop", "screen")


# --- Part 1: the guard points (B166.2, B166.3) ----------------------------------------------------


def _decision(task: str, tool: str | None, n: int) -> ScreenPoint:
    return ScreenPoint(
        episode=f"e-{task}-{n}", department="airline", task_id=task, seed=0, failure=False,
        turn=LocatedTurn(
            kind="decisive_write" if tool else "kept", action=5, turn=9, tool=tool, text=""
        ),
        run="r", agent="dev",
    )  # fmt: skip


@given(
    parsers.parse('right decisions of the tasks "{tasks}" where the tasks "{held}" are held out')
)
def decisions_of(ctx: Ctx, tasks: str, held: str) -> None:
    ctx.candidates = [_decision(task, "book", n) for n, task in enumerate(_names(tasks))]
    ctx.held_out = set(_names(held))


@given(parsers.parse('right decisions at the tools "{tools}" and one kept turn'))
def decisions_at(ctx: Ctx, tools: str) -> None:
    ctx.candidates = [
        _decision("kept-task", None, 99),
        *(_decision(f"task-{n}", tool, n) for n, tool in enumerate(_names(tools))),
    ]


@when("the guard points are ordered")
def ordered(ctx: Ctx) -> None:
    ctx.ordered = guard_order(ctx.candidates, ctx.held_out)


@then(parsers.parse('the guard points are of the tasks "{tasks}"'))
def guard_tasks(ctx: Ctx, tasks: str) -> None:
    assert [p.task_id for p in ctx.ordered] == _names(tasks)


@then(
    parsers.parse(
        'the first {count:d} guard points are at "{tools}" and the kept turn follows them'
    )
)
def tools_first(ctx: Ctx, count: int, tools: str) -> None:
    assert [p.turn.tool for p in ctx.ordered[:count]] == _names(tools)
    assert ctx.ordered[count].turn.kind == "kept"
    assert len(ctx.ordered) == len(ctx.candidates)


@then(
    parsers.parse(
        "a guard candidate answered right {right:d} times of {asks:d} by the start is not readable"
    )
)
def not_readable(right: int, asks: int) -> None:
    assert not readable(right, asks)


@then(parsers.parse("one answered right {right:d} times of {asks:d} is readable"))
def is_readable(right: int, asks: int) -> None:
    assert readable(right, asks)


@then(parsers.parse("a guard of {asked:d} points is {most:d} points, and one of {small:d} is 8"))
def guard_ceiling(asked: int, most: int, small: int) -> None:
    assert guard_size(asked) == most
    assert guard_size(small) == small


# --- Part 1: the reading (B166.1, B166.4, B166.5) -------------------------------------------------


def _mix(right: int, asks: int, good: ActionClass, bad: ActionClass) -> list[ActionClass]:
    return [*(good for _ in range(right)), *(bad for _ in range(asks - right))]


@given(
    parsers.parse(
        'a failure point of task "{task}" where the start is right {start:d} times of 10 and '
        "the change {right:d} of {asks:d}"
    )
)
def failure_point(ctx: Ctx, task: str, start: int, right: int, asks: int) -> None:
    point = ScreenPoint(
        episode=f"e-{task}", department="telecom", task_id=task, seed=0, failure=True,
        turn=LocatedTurn(kind="transfer", action=4, turn=7, text=""), run="r", agent="kai",
    )  # fmt: skip
    ctx.readings.append(
        point_reading(
            point, _mix(start, 10, "message", "unwarranted_transfer"),
            _mix(right, asks, "message", "unwarranted_transfer"),
            [f"answer {n}" for n in range(asks)], 3,
        )
    )  # fmt: skip


def _guard(ctx: Ctx, task: str, tool: str, start: int, changed: list[ActionClass]) -> None:
    point = ScreenPoint(
        episode=f"e-{task}", department="telecom", task_id=task, seed=0, failure=False,
        turn=LocatedTurn(kind="decisive_write", action=5, turn=9, tool=tool, text=""),
        run="r", agent="kai",
    )  # fmt: skip
    ctx.readings.append(
        point_reading(
            point, _mix(start, 10, "expected_write", "message"), changed,
            [f"answer {n}" for n in range(len(changed))], 3,
        )
    )  # fmt: skip


@given(
    parsers.parse(
        'a guard point of task "{task}" at "{tool}" where the start writes {start:d} times of '
        "10 and the change {right:d} of {asks:d}"
    )
)
def guard_point(ctx: Ctx, task: str, tool: str, start: int, right: int, asks: int) -> None:
    _guard(ctx, task, tool, start, _mix(right, asks, "expected_write", "message"))


@given(
    parsers.parse(
        'a guard point of task "{task}" at "{tool}" where the start writes {start:d} times of '
        "10 and the change proposes the write {proposed:d} times of {asks:d}"
    )
)
def guard_proposes(ctx: Ctx, task: str, tool: str, start: int, proposed: int, asks: int) -> None:
    _guard(ctx, task, tool, start, _mix(proposed, asks, "expected_proposal", "expected_write"))


@given(
    parsers.parse(
        'a guard point of task "{task}" at "{tool}" where the start writes {start:d} times of '
        "10 and the change writes wrongly {wrong:d} times of {asks:d}"
    )
)
def guard_breaks(ctx: Ctx, task: str, tool: str, start: int, wrong: int, asks: int) -> None:
    _guard(ctx, task, tool, start, _mix(wrong, asks, "wrong_write", "expected_write"))


@when(parsers.parse("the screen is read with a margin of {margin:d}"))
def read(ctx: Ctx, margin: int) -> None:
    del margin
    ctx.reading = screen_reading(ctx.readings, ("playbook",))


@then(parsers.re(r'the reading says "(?P<first>[^"]+)"(?: and "(?P<second>[^"]+)")?'))
def reading_says(ctx: Ctx, first: str, second: str | None) -> None:
    assert ctx.reading is not None
    for words in (first, second):
        assert words is None or words in ctx.reading.text, ctx.reading.text


@then(
    parsers.re(
        r"the reading holds (?P<fixes>\d+) fix(?:es)?, (?P<breaks>\d+) breaks? and "
        r"(?P<again>\d+) points? that asks? again"
    )
)
def reading_counts(ctx: Ctx, fixes: str, breaks: str, again: str) -> None:
    found = ctx.reading
    assert found is not None
    assert (found.fixes, found.breaks, found.asks_again) == (int(fixes), int(breaks), int(again))


@then(parsers.parse('the fixed order ends the change set, saying "{words}"'))
def fixed_ends(ctx: Ctx, words: str) -> None:
    assert ctx.reading is not None
    assert words in (screen_refusal(ctx.reading) or "")


@then("the fixed order goes on to the trial")
def fixed_goes_on(ctx: Ctx) -> None:
    assert ctx.reading is not None
    assert screen_refusal(ctx.reading) is None


@then(
    parsers.parse(
        'the broken point\'s line names task "{task}", "{tool}", "{classes}" and two answers'
    )
)
def broken_line(ctx: Ctx, task: str, tool: str, classes: str) -> None:
    assert ctx.reading is not None
    (line,) = [x for x in reading_lines(ctx.reading) if x.startswith("broken")]
    assert f"task {task}, {tool}" in line
    assert classes in line
    (found,) = [p for p in ctx.reading.points if p.state == "break"]
    assert len(found.answers) == 2
    assert all(answer in line for answer in found.answers)


# --- Part 1: the rounds (B166.8) ------------------------------------------------------------------


@given(parsers.parse("a {kind} point where the start is right {start:d} times of 10"))
def a_point(ctx: Ctx, kind: str, start: int) -> None:
    ctx.point = (kind == "failure", start)


@then(parsers.parse("after 5 asks with {right:d} right it is {asked}"))
def asked_on(ctx: Ctx, right: int, asked: str) -> None:
    failure, start = ctx.point
    if failure:
        kind, good, bad = "transfer", "message", "unwarranted_transfer"
    else:
        kind, good, bad = "decisive_write", "expected_write", "wrong_write"
    going = point_going(
        kind, failure, _mix(start, 10, good, bad), _mix(right, 5, good, bad), 3  # type: ignore[arg-type]
    )  # fmt: skip
    assert going == (asked.strip() == "asked on")


@then(
    parsers.parse(
        'a screen of {asks:d} asks has the rounds "{found}" and one of {more:d} the rounds '
        '"{capped}"'
    )
)
def in_rounds(asks: int, found: str, more: int, capped: str) -> None:
    assert list(rounds(asks)) == [int(n) for n in _names(found)]
    assert list(rounds(more)) == [int(n) for n in _names(capped)]


# --- Part 1: the clock (B166.13) ------------------------------------------------------------------

T0 = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


def _at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


@given(
    parsers.parse(
        "a loop whose implement ended at {implemented:d} s, whose screen was recorded at "
        "{screened:d} s and whose trial ended at {tried:d} s"
    )
)
def fixed_clock(ctx: Ctx, implemented: int, screened: int, tried: int) -> None:
    ctx.ticks = [
        Tick(at=_at(0), type="LabPlanned"),
        Tick(at=_at(implemented), type="MoveMade", tool="implement"),
        Tick(at=_at(screened), type="ScreenRan", tool="screen"),
        Tick(at=_at(tried), type="MoveMade", tool="trial"),
    ]


@given(
    parsers.parse(
        "a loop whose implement ended at {implemented:d} s, whose screen was recorded at "
        "{screened:d} s and whose screen move, chosen in {chosen:d} s, ended at {moved:d} s"
    )
)
def lab_clock(ctx: Ctx, implemented: int, screened: int, chosen: int, moved: int) -> None:
    ctx.ticks = [
        Tick(at=_at(0), type="LabPlanned"),
        Tick(at=_at(implemented), type="MoveMade", tool="implement"),
        Tick(at=_at(screened), type="ScreenRan", tool="screen"),
        Tick(at=_at(moved), type="MoveMade", tool="screen", chosen_seconds=float(chosen)),
    ]


@then(parsers.parse('the clock\'s stage "{first}" is {a:d} s and its stage "{second}" {b:d} s'))
def stages(ctx: Ctx, first: str, a: int, second: str, b: int) -> None:
    clock = loop_clock(ctx.ticks)
    assert clock is not None
    assert (clock.seconds(first), clock.seconds(second)) == (a, b)
    assert sum(seconds for _, seconds in clock.stages) == clock.wall_seconds
