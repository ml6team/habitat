"""Step definitions for features/source_membership.feature (design note 174, B174.2: under
version 2 a class holds a task only through the survey's own case of it)."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.dataset import ClassCounts, Diagnosis, record_of
from habitat_core.harness_loop import (
    Candidate,
    ClassTasks,
    Counted,
    LeftOut,
    TaskCases,
    candidate_diagnoses,
    task_cases,
)
from habitat_core.lab_types import VisitRecord

scenarios("../features/source_membership.feature")

RUN = "exp-1-layers-s0"
STORES = {"fatima": "banking_knowledge"}


@dataclass
class Ctx:
    survey: list[VisitRecord] = field(default_factory=list[VisitRecord])
    learning: list[TaskCases] = field(default_factory=list[TaskCases])
    held_out: list[TaskCases] = field(default_factory=list[TaskCases])
    diagnosis: Counted | None = None
    candidates: tuple[Candidate, ...] = ()
    left: tuple[LeftOut, ...] = ()
    rows: list[tuple[str, str, str, bool]] = field(default_factory=list[tuple[str, str, str, bool]])
    folded: tuple[TaskCases, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _names(text: str) -> list[str]:
    return [n.strip() for n in text.replace(" and ", ",").split(",") if n.strip()]


def _case(task: str) -> str:
    return f"survey-fatima-{task}"


def _selected(tasks: list[str], *, replay: bool) -> list[TaskCases]:
    """Each task with one selected case: the survey's own, or a replay of the lab's."""
    return [
        TaskCases(
            task=t,
            cases=1,
            passed=0,
            keys=((RUN, f"held-out-{t}-r1") if replay else (RUN, _case(t)),),
        )
        for t in tasks
    ]


@given(parsers.parse("Fatima's survey failed tasks {learning} and held-out tasks {held}"))
def survey(ctx: Ctx, learning: str, held: str) -> None:
    ctx.survey = [
        VisitRecord(
            store="banking_knowledge",
            task=t,
            agent="fatima",
            episode=_case(t),
            run=RUN,
            outcome="fail",
            seconds=60.0,
        )
        for t in [*_names(learning), *_names(held)]
    ]


def _diagnose(ctx: Ctx) -> None:
    diagnosis = Diagnosis(
        scope="agent", agent="fatima", failure_class="time",
        class_query="SELECT case_id FROM steps WHERE class = 'time'", cases=("case-1",),
        cause="it never fetches the time", lever="context",
        reason="the lever reaches the cause", covers=6, refuted_by="the cases passing",
    )  # fmt: skip
    ctx.diagnosis = Counted(
        record=record_of(diagnosis), diagnosis=diagnosis,
        counts=ClassCounts(learning=6, learning_passed=0, held_out=6, held_out_passed=0),
    )  # fmt: skip


@given(
    parsers.parse(
        'a diagnosis "time" of fatima whose query selects learning tasks {tasks} by their survey '
        "cases"
    )
)
def learning_by_survey(ctx: Ctx, tasks: str) -> None:
    _diagnose(ctx)
    ctx.learning = _selected(_names(tasks), replay=False)


@given(
    parsers.parse(
        'a diagnosis "time" of fatima whose query selects learning tasks {survey} by its survey '
        "case and task {replay} by a replay only"
    )
)
def learning_by_replay(ctx: Ctx, survey: str, replay: str) -> None:
    _diagnose(ctx)
    ctx.learning = [
        *_selected(_names(survey), replay=False), *_selected(_names(replay), replay=True)
    ]  # fmt: skip


@given(
    parsers.parse(
        'a diagnosis "time" of fatima whose query selects learning tasks {learning} and held-out '
        "tasks {held}, naming no case"
    )
)
def no_keys(ctx: Ctx, learning: str, held: str) -> None:
    _diagnose(ctx)
    ctx.learning = [TaskCases(task=t, cases=1, passed=0) for t in _names(learning)]
    ctx.held_out = [TaskCases(task=t, cases=1, passed=0) for t in _names(held)]


@given(parsers.parse("its query selects held-out tasks {tasks} by their survey cases"))
def held_by_survey(ctx: Ctx, tasks: str) -> None:
    ctx.held_out = _selected(_names(tasks), replay=False)


@given(
    parsers.parse(
        "its query selects held-out tasks {survey} by their survey cases and task {replay} by a "
        "replay only"
    )
)
def held_by_replay(ctx: Ctx, survey: str, replay: str) -> None:
    ctx.held_out = [
        *_selected(_names(survey), replay=False), *_selected(_names(replay), replay=True)
    ]  # fmt: skip


@given(
    parsers.parse(
        "its query selects held-out task {survey} by its survey case and tasks {replay} by a "
        "replay only"
    )
)
def held_mostly_replay(ctx: Ctx, survey: str, replay: str) -> None:
    held_by_replay(ctx, survey, replay)


@when(parsers.parse("the candidates are chosen under version {version:d}"))
def choose(ctx: Ctx, version: int) -> None:
    assert ctx.diagnosis is not None
    tasks = {
        ctx.diagnosis.record: ClassTasks(learning=tuple(ctx.learning), held_out=tuple(ctx.held_out))
    }
    ctx.candidates, ctx.left = candidate_diagnoses(
        [ctx.diagnosis], stores=STORES, layers=("prompt", "harness"),
        surveys={"fatima": ctx.survey}, tasks=tasks, tried={}, by_source=True, version=version,
    )  # fmt: skip


@then(parsers.parse("the first candidate has held-out tasks {tasks}"))
def held(ctx: Ctx, tasks: str) -> None:
    assert ctx.candidates, ctx.left
    assert list(ctx.candidates[0].held_out) == _names(tasks)


@then(parsers.parse("the first candidate has {groups:d} held-out groups on the source"))
def groups(ctx: Ctx, groups: int) -> None:
    from habitat_core.harness_loop import source_ranked

    _, _, ranking = source_ranked(ctx.candidates, {"fatima": ctx.survey})
    line = ranking.line(ctx.candidates[0].counted.record)
    assert f"{groups} held-out groups" in line, line


@then(parsers.parse("the first candidate has failed learning tasks {tasks}"))
def failed(ctx: Ctx, tasks: str) -> None:
    assert ctx.candidates, ctx.left
    assert list(ctx.candidates[0].failed_learning) == _names(tasks)


@then(parsers.parse('"{name}" is left out because "{why}"'))
def left_out(ctx: Ctx, name: str, why: str) -> None:
    assert not ctx.candidates
    (found,) = [item for item in ctx.left if item.statement == name]
    assert why in found.why, found.why


@given(parsers.parse("the rows {rows}"))
def rows(ctx: Ctx, rows: str) -> None:
    for row in rows.split('"')[1::2]:
        task, run, case, outcome = row.split()
        ctx.rows.append((task, run, case, outcome == "pass"))


@when("the rows are folded into tasks")
def fold(ctx: Ctx) -> None:
    ctx.folded = task_cases(ctx.rows)


@then(parsers.parse('task "{task}" has {cases:d} cases, {passed:d} passed, cases {keys}'))
def folded(ctx: Ctx, task: str, cases: int, passed: int, keys: str) -> None:
    (found,) = [t for t in ctx.folded if t.task == task]
    assert (found.cases, found.passed) == (cases, passed)
    assert [f"{run}/{case}" for run, case in found.keys] == keys.split('"')[1::2]
