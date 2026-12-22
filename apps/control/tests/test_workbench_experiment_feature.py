"""Step definitions for features/workbench_experiment.feature (design note 150 §6)."""

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from habitat_core.events import ScenariosRan
from habitat_core.lab_types import JourneyRecord, VisitRecord
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, experiment_view, marks_of
from habitat_control.core.workbench.reading import read_run

from .workbench_world import (
    BASELINE,
    EMPTY_EXPERIMENT,
    EXPERIMENT,
    LOOPS,
    PROOF_RUN,
    World,
    world,
)

scenarios("workbench_experiment.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

# What no text a page shows may hold (B147.2): the profile's name and the layers' ids.
PROFILE = "workstation_fast"
LAYER_IDS = ("prompt", "harness", "environment")


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.client: TestClient | None = None
        self.answer: Any = None
        self.view: t.ExperimentView | None = None
        self.record: Record | None = None
        self.marks: t.Marks | None = None
        self.journeys: tuple[JourneyRecord, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _world(ctx: Ctx) -> World:
    assert ctx.world is not None
    return ctx.world


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = _world(ctx).client()
    return ctx.client


def _view(ctx: Ctx) -> t.ExperimentView:
    assert ctx.view is not None
    return ctx.view


def _scenarios(ctx: Ctx, run: str, purpose: str) -> ScenariosRan | None:
    log = _world(ctx).stores.runs.log(run)
    assert log is not None
    found = [
        e.payload
        for e in log.read()
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == purpose
    ]
    return found[-1] if found else None


def _steps(ran: ScenariosRan) -> list[tuple[str, ...]]:
    return [
        tuple("right" if v.outcome == "pass" else "wrong" for v in j.visits) for j in ran.journeys
    ]


def _record(ctx: Ctx, loops: int) -> Record:
    """The recorded experiment's record with only its first `loops` learning loops."""
    stores = _world(ctx).stores
    runs = (BASELINE, *LOOPS[:loops])
    readings = {}
    for run in runs:
        log = stores.runs.log(run)
        assert log is not None
        readings[run] = read_run(run, log.read())
    rows = tuple(r for r in stores.runs.experiments() if r.run in runs)
    return Record(rows=rows, readings=readings)


@given("the recorded experiment with four learning loops")
def _recorded(ctx: Ctx) -> None:
    ctx.world = world()


@given("the recorded experiment and a newer experiment whose run holds no episode")
def _with_empty(ctx: Ctx) -> None:
    ctx.world = world(empty=True)


@given("the recorded experiment and a proof run of it")
def _with_proof(ctx: Ctx) -> None:
    ctx.world = world(proof=True)


@when("an experiment that is not on record is asked")
def _unknown(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get("/api/experiments/no-such-experiment")


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 404


@when("the experiments are asked")
def _list(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get("/api/experiments")
    assert ctx.answer.status_code == 200


@then("both are listed, the newer first")
def _both(ctx: Ctx) -> None:
    listed = t.ExperimentsView.model_validate(ctx.answer.json())
    assert [e.experiment for e in listed.experiments] == [EMPTY_EXPERIMENT, EXPERIMENT]


@then("the default is the recorded experiment, with its four loops")
def _default(ctx: Ctx) -> None:
    listed = t.ExperimentsView.model_validate(ctx.answer.json())
    assert listed.default == EXPERIMENT
    assert [e.loops for e in listed.experiments] == [0, 4]
    # And control does not follow the newer, empty run (B150.37).
    assert _client(ctx).get("/api/run").json()["run"]["run_id"] == LOOPS[3]


@then("each title is the experiment's name with its words spaced and the first capitalised")
def _titles(ctx: Ctx) -> None:
    listed = t.ExperimentsView.model_validate(ctx.answer.json())
    for row in listed.experiments:
        words = row.experiment.replace("-", " ")
        assert row.title == words[0].upper() + words[1:]
        assert "-" not in row.title
    shown = _client(ctx).get(f"/api/experiments/{EXPERIMENT}").json()
    assert shown["title"] == next(r.title for r in listed.experiments if r.experiment == EXPERIMENT)


@when("the experiment is asked")
def _ask(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/experiments/{EXPERIMENT}")
    assert ctx.answer.status_code == 200
    ctx.view = t.ExperimentView.model_validate(ctx.answer.json())


@then("its loops are numbered 4 to 1, newest first")
def _order(ctx: Ctx) -> None:
    loops = _view(ctx).loops
    assert [loop.loop for loop in loops] == [4, 3, 2, 1]
    assert [loop.run for loop in loops] == list(reversed(LOOPS))
    assert [(loop.agent, loop.agent_name) for loop in loops] == [
        ("dev", "Dev"),
        ("dev", "Dev"),
        ("fatima", "Fatima"),
        ("dev", "Dev"),
    ]


@then("each loop's marks equal the visits its runs of the processes recorded")
def _marks(ctx: Ctx) -> None:
    for loop in _view(ctx).loops:
        start = _scenarios(ctx, loop.run, "start")
        assert start is not None
        found = loop.old_way or loop.as_found
        assert found is not None
        assert [c.steps for c in found.cases] == _steps(start)
        assert found.tally.of == sum(len(j.visits) for j in start.journeys)
        assert found.tally.right == sum(
            v.outcome == "pass" for j in start.journeys for v in j.visits
        )
        assert found.tally.cases == len(start.journeys)
        assert found.tally.cases_right == sum(j.outcome == "pass" for j in start.journeys)
        after = _scenarios(ctx, loop.run, "after")
        if loop.new_way is not None:
            assert after is not None
            assert sorted(c.steps for c in loop.new_way.cases) == sorted(_steps(after))


@then("a loop that adopted has the old way and the new way over the same cases, step for step")
def _both_ways(ctx: Ctx) -> None:
    adopted = [loop for loop in _view(ctx).loops if loop.verdict == "adopted"]
    assert [loop.loop for loop in adopted] == [3, 2, 1]
    for loop in adopted:
        assert loop.old_way is not None
        assert loop.new_way is not None
        assert loop.as_found is None
        pairs = list(zip(loop.old_way.cases, loop.new_way.cases, strict=True))
        for old, new in pairs:
            # The same journey (a case's id is the journey's with its start's number), the
            # same number of steps, and two different plays of it.
            assert old.case.split("#")[0] == new.case.split("#")[0]
            assert len(old.steps) == len(new.steps)
            assert (old.run, old.case) != (new.run, new.case)
            assert new.run == loop.run


@then("the loop that adopted nothing has one row, the cases as it found them")
def _one_row(ctx: Ctx) -> None:
    loop = _view(ctx).loops[0]
    assert loop.verdict == "no_better"
    assert loop.old_way is None
    assert loop.new_way is None
    assert loop.as_found is not None
    assert loop.as_found.tally.of == 7
    assert all(change.outcome == "not_adopted" for change in loop.changes)


@then("no learning loop's marks say fresh")
def _not_fresh(ctx: Ctx) -> None:
    view = _view(ctx)
    for loop in view.loops:
        for marks in (loop.old_way, loop.new_way, loop.as_found):
            assert marks is None or not marks.fresh
    assert view.baseline is not None
    assert not view.baseline.marks.fresh


@then("the chart's points equal the baseline condition's and each loop's standing counts")
def _chart(ctx: Ctx) -> None:
    view = _view(ctx)
    assert view.baseline is not None
    assert [p.label for p in view.chart] == ["baseline", "1", "2", "3", "4"]
    assert view.chart[0].tally == view.baseline.marks.tally
    assert view.chart[0].adopted is None
    for point, loop in zip(view.chart[1:], reversed(view.loops), strict=True):
        standing = loop.new_way or loop.as_found
        assert standing is not None
        assert point.tally == standing.tally
        assert point.adopted == (loop.verdict == "adopted")


@then("the last row is the baseline condition, with its processes by title")
def _baseline(ctx: Ctx) -> None:
    baseline = _view(ctx).baseline
    assert baseline is not None
    assert baseline.run == BASELINE
    assert sorted(baseline.processes) == ["Cancelled trip", "Shopping trip", "Travel abroad"]
    assert (baseline.marks.tally.right, baseline.marks.tally.of) == (2, 7)
    assert {c.run for c in baseline.marks.cases} == {BASELINE}


@then("every case of a loop's old way names the run before it")
def _addressed(ctx: Ctx) -> None:
    before = dict(zip(LOOPS, (BASELINE, *LOOPS), strict=False))
    for loop in _view(ctx).loops:
        found = loop.old_way or loop.as_found
        assert found is not None
        assert {c.run for c in found.cases} == {before[loop.run]}


@then("each such case opens from that run")
def _opens(ctx: Ctx) -> None:
    client = _client(ctx)
    for loop in _view(ctx).loops:
        found = loop.old_way or loop.as_found
        assert found is not None
        start = _scenarios(ctx, loop.run, "start")
        assert start is not None
        for case, journey in zip(found.cases, start.journeys, strict=True):
            path = f"/api/cases/{quote(case.case, safe='')}?run={case.run}"
            detail = t.CaseDetail.model_validate(client.get(path).json())
            assert [s.episode for s in detail.steps] == [v.episode for v in journey.visits]
            assert detail.row.outcome == case.outcome
            # The same id asked of the loop's own run is another case, or none.
            other = client.get(f"/api/cases/{quote(case.case, safe='')}?run={loop.run}")
            assert other.status_code == 404 or other.json()["row"]["run"] == loop.run


@then(
    "it adopted changes, as many steps end right now as at the baseline condition, and it "
    "does not say learned"
)
def _not_learned(ctx: Ctx) -> None:
    headline = _view(ctx).headline
    assert headline.changes_adopted == 6
    assert (headline.now.right, headline.baseline.right) == (2, 2)
    assert not headline.learned


@given("the same experiment as it stood after its first learning loop")
def _after_one(ctx: Ctx) -> None:
    ctx.record = _record(ctx, 1)


@given("the same experiment with no learning loop that adopted")
def _none_adopted(ctx: Ctx) -> None:
    ctx.record = _record(ctx, 0)


@when("that experiment is folded")
def _fold(ctx: Ctx) -> None:
    assert ctx.record is not None
    ctx.view = experiment_view(EXPERIMENT, ctx.record, Declared())


@then("more steps end right than at the baseline condition and it says learned")
def _learned(ctx: Ctx) -> None:
    headline = _view(ctx).headline
    assert headline.changes_adopted == 1
    assert (headline.now.right, headline.baseline.right) == (4, 2)
    assert headline.learned


@then("it adopted nothing and does not say learned")
def _nothing(ctx: Ctx) -> None:
    view = _view(ctx)
    assert view.headline.changes_adopted == 0
    assert not view.headline.learned
    assert view.loops == ()
    assert view.headline.now == view.headline.baseline


@then("each loop's reason counts the asks at its failure points, right before and right after")
def _reasons(ctx: Ctx) -> None:
    found = {loop.loop: loop.reason for loop in _view(ctx).loops}
    # Loop 3's last adopted step was screened at three failure points, ten asks each:
    # 0, 1 and 6 right before; 0, 3 and 10 after.
    assert found[3] == t.LoopReason(asks=30, right_before=7, right_after=13)
    # Loop 1's adopted step: two failure points (0 and 7 right, then 0 and 10) and two
    # canaries, which the reason leaves out.
    assert found[1] == t.LoopReason(asks=20, right_before=7, right_after=10)
    # Loop 2's last adopted step: one failure point, 2 right and then 6.
    assert found[2] == t.LoopReason(asks=10, right_before=2, right_after=6)
    # Loop 4 adopted nothing: its last screened step, 10 right and 10 after.
    assert found[4] == t.LoopReason(asks=30, right_before=10, right_after=10)
    assert all(reason is not None for reason in found.values())


@then("the loop whose adopted changes left fewer steps right says the marks disagree")
def _disagrees(ctx: Ctx) -> None:
    found = {loop.loop: loop for loop in _view(ctx).loops}
    second = found[2]
    assert second.old_way is not None
    assert second.new_way is not None
    assert (second.old_way.tally.right, second.new_way.tally.right) == (4, 1)
    assert second.disagrees
    assert not found[1].disagrees
    assert not found[3].disagrees
    assert not found[4].disagrees


@then("a loop recorded before adopters were named has none")
def _no_adopter(ctx: Ctx) -> None:
    assert all(loop.adopted_by is None for loop in _view(ctx).loops)


@then("the proof run has a row with the old way and the new way over its held-out cases")
def _proof(ctx: Ctx) -> None:
    proofs = _view(ctx).proofs
    assert [(p.run, p.agent, p.what) for p in proofs] == [(PROOF_RUN, "dev", "instructions")]
    assert (proofs[0].old_way.tally.right, proofs[0].old_way.tally.of) == (1, 2)
    assert (proofs[0].new_way.tally.right, proofs[0].new_way.tally.of) == (2, 2)
    assert {c.run for c in proofs[0].new_way.cases} == {PROOF_RUN}


@then("its marks say fresh, and its verdict is graduated")
def _fresh(ctx: Ctx) -> None:
    proof = _view(ctx).proofs[0]
    assert proof.old_way.fresh
    assert proof.new_way.fresh
    assert proof.verdict == "graduated"
    assert all(not m.fresh for loop in _view(ctx).loops for m in (loop.old_way,) if m)


@given("a run of the processes in which one visit could not be graded")
def _ungraded(ctx: Ctx) -> None:
    def visit(n: int, outcome: str) -> VisitRecord:
        return VisitRecord(
            store="airline",
            task=str(n),
            agent="dev",
            episode=f"e{n}",
            run="r",
            outcome=outcome,  # type: ignore[arg-type]
        )

    ctx.journeys = (
        JourneyRecord(
            scenario="errand",
            journey="errand~j1",
            outcome="ungradable",
            visits=(visit(0, "pass"), visit(1, "ungradable")),
        ),
        JourneyRecord(
            scenario="errand", journey="errand~j2", outcome="pass", visits=(visit(2, "pass"),)
        ),
    )


@when("its marks are made")
def _make_marks(ctx: Ctx) -> None:
    ctx.marks = marks_of(ctx.journeys, {})


@then("the visit is not verified, its case is not right, and neither count of right includes it")
def _not_verified(ctx: Ctx) -> None:
    marks = ctx.marks
    assert marks is not None
    assert marks.cases[0].steps == ("right", "not_verified")
    assert marks.cases[0].outcome == "not_verified"
    assert marks.tally == t.Tally(right=2, of=3, cases_right=1, cases=2)


def _texts(found: object) -> list[str]:
    """Every sentence and title a page prints as it is."""
    held: list[str] = []
    if isinstance(found, dict):
        for key, value in found.items():  # pyright: ignore[reportUnknownVariableType]
            if key in ("sentence", "title", "why", "did", "text", "label", "processes"):
                held += [value] if isinstance(value, str) else _texts(value)
            else:
                held += _texts(value)
    elif isinstance(found, list):
        for value in found:  # pyright: ignore[reportUnknownVariableType]
            held += [value] if isinstance(value, str) else _texts(value)
    return held


@then(
    "no sentence or title in the answer holds a run's name, a digest, the profile's name or "
    "a layer's id"
)
def _plain(ctx: Ctx) -> None:
    texts = _texts(ctx.answer.json())
    assert any("New instructions for Dev" in text for text in texts)
    # The experiment's own name is its title where no spec gives one (note 147's open
    # question 2), and it is a part of its runs' names: only runs' names are refused.
    for text in texts:
        assert not any(run in text for run in (BASELINE, *LOOPS)), text
        assert "sha256" not in text, text
        assert PROFILE not in text, text
        assert not any(layer in text.lower().split() for layer in LAYER_IDS), text


@then("its honesty says replay, with no label")
def _honesty(ctx: Ctx) -> None:
    assert _view(ctx).honesty == t.Honesty(mode="replay", label=None)
