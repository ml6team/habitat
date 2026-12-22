"""Step definitions for features/workbench_loops.feature (design note 153)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.events import (
    AgentLoopFinished,
    BaselineKept,
    ChainStopped,
    Envelope,
    LabStepped,
    MemoryUpdated,
    PlaysRecorded,
    ScenariosRan,
)
from habitat_core.lab_types import AgentMemory, LabConfig
from habitat_core.requests import request_rows
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.agents import _model  # pyright: ignore[reportPrivateUsage]
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import (
    Record,
    experiment_view,
    loop_rows,
    overlapping,
)
from habitat_control.core.workbench.experiments import learned as experiments_learned
from habitat_control.core.workbench.reading import LoopFact, read_run

from .workbench_world import BASELINE, EXPERIMENT, LOOPS, World, world

scenarios("workbench_loops.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

AGENT = "dev"
ADDED_IN_LOOP_1 = "If a tool returns a payment validation error"


class Ctx:
    def __init__(self) -> None:
        self.world: World = world()
        self.client: TestClient | None = None
        self.answer: Any = None
        self.view: t.AgentDetail | None = None
        self.agents: t.AgentsView | None = None
        self.rows: tuple[t.LoopRow, ...] = ()
        self.model: str | None = None
        self.found_logs: dict[str, tuple[Envelope, ...]] = {}
        self.fixed = ""
        self.broken = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = ctx.world.client()
    return ctx.client


def _view(ctx: Ctx) -> t.AgentDetail:
    assert ctx.view is not None
    return ctx.view


def _logs(ctx: Ctx) -> dict[str, tuple[Envelope, ...]]:
    found: dict[str, tuple[Envelope, ...]] = {}
    for run in (BASELINE, *LOOPS):
        log = ctx.world.stores.runs.log(run)
        assert log is not None
        found[run] = tuple(log.read())
    return found


def _rows(ctx: Ctx, logs: dict[str, tuple[Envelope, ...]]) -> tuple[t.LoopRow, ...]:
    readings = {run: read_run(run, log) for run, log in logs.items()}
    record = Record(rows=ctx.world.stores.runs.experiments(), readings=readings)
    return loop_rows(EXPERIMENT, record, Declared())


@given("the recorded experiment with four learning loops")
def _recorded() -> None:
    pass


@when("the agent the first and third loops changed is asked")
def _ask(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/agents/{AGENT}?experiment={EXPERIMENT}")
    assert answer.status_code == 200, answer.text
    ctx.view = t.AgentDetail.model_validate(answer.json())


@then("it has three versions, newest first: from loop 3, from loop 1, and the baseline condition's")
def _three(ctx: Ctx) -> None:
    versions = _view(ctx).versions
    assert [(v.n, v.loop) for v in versions] == [(3, 3), (2, 1), (1, None)]


@then("the newest is current and the others are not")
def _current(ctx: Ctx) -> None:
    assert [v.current for v in _view(ctx).versions] == [True, False, False]


@then("each version a loop made names its adopted changes and their evidence in words")
def _evidence(ctx: Ctx) -> None:
    for version in _view(ctx).versions[:2]:
        assert version.changes, version
        assert version.evidence, version
        assert all(clause.startswith("The ") and " step: " in clause for clause in version.evidence)
        assert all("sha256" not in clause for clause in version.evidence)


@then("each version a loop made counts the agent's visits before and after it")
def _visits(ctx: Ctx) -> None:
    for version in _view(ctx).versions[:2]:
        assert version.before is not None
        assert version.after is not None
        assert version.before.of > 0
        assert version.after.of > 0
        assert version.before.right <= version.before.of
        assert version.after.right <= version.after.of


@then("the change loop 4 tried and refused is listed under the newest version")
def _tried(ctx: Ctx) -> None:
    newest = _view(ctx).versions[0]
    assert newest.tried
    assert {change.loop for change in newest.tried} == {4}
    assert all(change.mark == "tried" for change in newest.tried)


@then("the baseline condition's version names no loop, no change and no evidence")
def _first(ctx: Ctx) -> None:
    first = _view(ctx).versions[-1]
    assert first.loop is None
    assert first.changes == ()
    assert first.evidence == ()
    assert first.before is None
    assert first.after is None


@then("the version from loop 1 adds the lines its adopted instructions added")
def _added(ctx: Ctx) -> None:
    from_loop_1 = next(v for v in _view(ctx).versions if v.loop == 1)
    assert any(line.startswith(ADDED_IN_LOOP_1) for line in from_loop_1.added)


@then("no line is both added and removed by one version")
def _disjoint(ctx: Ctx) -> None:
    for version in _view(ctx).versions:
        assert not set(version.added) & set(version.removed)


@when("the agents of the experiment are asked")
def _agents(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/agents?experiment={EXPERIMENT}")
    assert answer.status_code == 200, answer.text
    ctx.agents = t.AgentsView.model_validate(answer.json())


def _agents_view(ctx: Ctx) -> t.AgentsView:
    assert ctx.agents is not None
    return ctx.agents


@then("every agent the experiment's runs name is listed once, with its department")
def _listed(ctx: Ctx) -> None:
    rows = _agents_view(ctx).agents
    ids = [row.agent for row in rows]
    assert len(ids) == len(set(ids))
    assert {"dev", "fatima"} <= set(ids)
    dev = next(row for row in rows if row.agent == AGENT)
    assert dev.department == "airline"
    assert dev.name == "Dev"


@then("the agent the first and third loops changed is at version 3, its latest change from loop 3")
def _dev_version(ctx: Ctx) -> None:
    dev = next(row for row in _agents_view(ctx).agents if row.agent == AGENT)
    assert dev.version == 3
    assert dev.latest is not None
    assert dev.latest.loop == 3
    assert dev.latest.sentence


@then("an agent no loop changed is at version 1 with no latest change")
def _unchanged(ctx: Ctx) -> None:
    changed = {"dev", "fatima"}
    others = [row for row in _agents_view(ctx).agents if row.agent not in changed]
    assert others
    assert all(row.version == 1 and row.latest is None for row in others)


@then(
    "each agent counts its visits in the latest run of the processes and at the baseline condition"
)
def _counts(ctx: Ctx) -> None:
    rows = _agents_view(ctx).agents
    dev = next(row for row in rows if row.agent == AGENT)
    assert dev.baseline.of > 0
    assert dev.now.of > 0
    for row in rows:
        assert row.now.right <= row.now.of
        assert row.baseline.right <= row.baseline.of


@when("the agents of an experiment that is not on record are asked")
def _agents_unknown(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get("/api/agents?experiment=no-such-experiment")


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 404


@given("a learning loop whose memory settled the agent's model and kept it")
def _memory(ctx: Ctx) -> None:
    memory = MemoryUpdated(
        loop=1,
        agents=(
            AgentMemory(
                agent=AGENT,
                store="airline",
                option_label="Qwen3.5 4B, low reasoning",
                settled_loop=1,
                settled_how="kept",
            ),
        ),
    )
    ctx.rows = ()
    ctx.answer = (LoopFact(agent=AGENT, store="airline", memory=memory),)


@when("its agent's model is read")
def _read_model(ctx: Ctx) -> None:
    ctx.model = _model(ctx.rows, AGENT, ctx.answer)


@then("it is the memory's option in effect")
def _option(ctx: Ctx) -> None:
    assert ctx.model == "Qwen3.5 4B, low reasoning"


@then("no loop row is the final checkpoint, and each finished loop carries its finding")
def _not_final(ctx: Ctx) -> None:
    rows = _rows(ctx, _logs(ctx))
    assert rows
    assert not any(row.final for row in rows)
    assert all(row.finding for row in rows if row.verdict is not None)


@given("the same record with a last run that recorded the chain's stop and finished no loop")
def _stopped(ctx: Ctx) -> None:
    logs = _logs(ctx)
    last = LOOPS[-1]
    # B168.5: the final checkpoint's run records the chain's stop and finishes no loop of its
    # own (the stop is recorded at its start, note 144 §6).
    logs[last] = tuple(e for e in logs[last] if e.payload.type != "AgentLoopFinished")
    tail = logs[last][-1]
    # The fold reads payloads in order; the chain of hashes is not checked here.
    stop = tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": ChainStopped(
                loop=5, reason="deadline", text="the chain stops for the deadline", loops=4
            ),
        }
    )
    logs[last] = (*logs[last], stop)
    ctx.rows = _rows(ctx, logs)


@then("that run's row is the final checkpoint")
def _final(ctx: Ctx) -> None:
    assert [row.final for row in ctx.rows] == [False, False, False, True]


@when("the requests of the baseline condition's run are asked")
def _requests(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/requests?run={BASELINE}")


@then("they are that run's requests to a person, whatever run is followed")
def _run_requests(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 200, ctx.answer.text
    body = ctx.answer.json()
    expected = request_rows(_logs(ctx)[BASELINE])
    assert body["enabled"] is False
    assert body["run"] is None
    assert [row["seq"] for row in body["requests"]] == [row.seq for row in expected]


# --- Design note 154 §7 (B154.13): the baseline version kept --------------------------------


def _view_of(ctx: Ctx, logs: dict[str, tuple[Envelope, ...]]) -> t.ExperimentView:
    readings = {run: read_run(run, log) for run, log in logs.items()}
    record = Record(rows=ctx.world.stores.runs.experiments(), readings=readings)
    found = experiment_view(EXPERIMENT, record, Declared())
    assert found is not None
    return found


@then("the baseline condition names no version kept")
def _none_kept(ctx: Ctx) -> None:
    view = _view_of(ctx, _logs(ctx))
    assert view.baseline is not None
    assert view.baseline.kept_version is None
    assert view.baseline.changed == ()


@given("the same record with a loop that kept version 3 after the rollout changed")
def _kept(ctx: Ctx) -> None:
    logs = _logs(ctx)
    second = LOOPS[1]
    tail = logs[second][-1]
    kept = tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": BaselineKept(
                baseline="commerce-demo", version=3, run=BASELINE,
                changed=("scan.episode_code.rollout",),
            ),
        }
    )  # fmt: skip
    logs[second] = (*logs[second], kept)
    ctx.answer = _view_of(ctx, logs)


@then("the baseline condition names version 3 kept and the episode code as changed")
def _names_kept(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert view.baseline is not None
    assert view.baseline.kept_version == 3
    assert view.baseline.changed == ("scan.episode_code.rollout",)


# --- Design note 154 §1 (B154.2): the two checkpoints ------------------------------------------


def _played(tail: Envelope, purpose: str, journeys: Any) -> Envelope:
    return tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": ScenariosRan(
                purpose=purpose,  # type: ignore[arg-type]
                layout="evaluation", config=LabConfig(agents={}), journeys=journeys,
            ),
        }
    )  # fmt: skip


def _start_journeys(logs: dict[str, tuple[Envelope, ...]]) -> Any:
    first = next(
        e.payload for e in logs[LOOPS[0]]
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "start"
    )  # fmt: skip
    return first.journeys


@given("the same record with a final checkpoint in its last run and no starting checkpoint")
def _final_only(ctx: Ctx) -> None:
    logs = _logs(ctx)
    journeys = _start_journeys(logs)
    last = LOOPS[-1]
    logs[last] = (*logs[last], _played(logs[last][-1], "checkpoint", journeys))
    ctx.answer = _view_of(ctx, logs)


@then("the headline has the final checkpoint's count and no starting one")
def _final_count(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert view.headline.checkpoint_end is not None
    assert view.headline.checkpoint_end.of > 0
    assert view.headline.checkpoint_start is None
    assert view.starting_checkpoint is None


@given(
    "the same record with a starting checkpoint in its first loop and a final checkpoint in a "
    "run that recorded the chain's stop"
)
def _both(ctx: Ctx) -> None:
    logs = _logs(ctx)
    journeys = _start_journeys(logs)
    first, last = LOOPS[0], LOOPS[-1]
    logs[first] = (*logs[first], _played(logs[first][-1], "starting_checkpoint", journeys[:1]))
    # The stop's run: the last run's log as the run that recorded the stop and its checkpoint,
    # without its loop's end.
    tail = logs[last][-1]
    kept = tuple(e for e in logs[last] if not isinstance(e.payload, AgentLoopFinished))
    stop = tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": ChainStopped(
                loop=4, reason="no_open_agent", text="the chain stops", loops=3
            ),
        }
    )
    logs[last] = (*kept, stop, _played(stop, "checkpoint", journeys))
    ctx.answer = _view_of(ctx, logs)


@then("the headline names the starting and the final checkpoint's counts")
def _both_counts(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    start, end = view.headline.checkpoint_start, view.headline.checkpoint_end
    assert start is not None
    assert end is not None
    assert start.cases == 1
    assert end.cases > start.cases


@then("the experiment carries the starting checkpoint's marks")
def _starting_marks(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert view.starting_checkpoint is not None
    assert view.starting_checkpoint.tally == view.headline.checkpoint_start


@then("the final checkpoint's row has no verdict")
def _final_no_verdict(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    final = [row for row in view.loops if row.final]
    assert len(final) == 1
    assert final[0].verdict is None
    assert final[0].checkpoint is not None


# --- Design note 154 §5 (B154.9, B154.20): more right apart from as right and faster ----------


@when("the experiment is asked")
def _experiment(ctx: Ctx) -> None:
    ctx.answer = _view_of(ctx, _logs(ctx))


def _efficiency_steps(ctx: Ctx) -> set[tuple[str, int]]:
    found: set[tuple[str, int]] = set()
    for run, log in _logs(ctx).items():
        ended = [e.payload for e in log if isinstance(e.payload, AgentLoopFinished)]
        adopted = set(ended[-1].adopted) if ended else set[int]()
        for envelope in log:
            step = envelope.payload
            if (
                isinstance(step, LabStepped)
                and step.outcome == "promoted_efficiency"
                and step.step in adopted
            ):
                found.add((run, step.step))
    return found


@then(
    'each change adopted by the efficiency rule says "as right and faster", and no other change '
    "does"
)
def _faster_named(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    efficiency = _efficiency_steps(ctx)
    assert efficiency, "the recorded experiment adopts a change by the efficiency rule"
    for row in view.loops:
        for change in row.changes:
            faster = (row.run, change.step) in efficiency and change.outcome == "adopted"
            assert change.faster == faster, (row.loop, change)
            assert change.sentence.endswith(", as right and faster") == faster, change.sentence


@then(
    "the headline counts the changes that made an agent more right apart from those that made "
    "one faster"
)
def _counted_apart(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    adopted = [c for row in view.loops for c in row.changes if c.outcome == "adopted"]
    assert view.headline.faster == sum(c.faster for c in adopted)
    assert view.headline.more_right == sum(not c.faster for c in adopted)
    assert view.headline.faster > 0


@then(
    'the headline\'s "learned" holds only with a change adopted by the quality rule and more '
    "steps ending right"
)
def _learned_quality(ctx: Ctx) -> None:
    head: t.Headline = ctx.answer.headline
    assert head.learned == (head.more_right > 0 and head.now.right > head.baseline.right)
    only_faster = head.model_copy(update={"more_right": 0})
    assert not experiments_learned(only_faster.more_right, only_faster.now, only_faster.baseline)


# --- Design note 154 §2 (B154.3, B154.4): plays and ranges ----------------------------------------


def _shifted(journeys: Any, change: int) -> Any:
    """The same journeys with one step's outcome flipped: one fewer right (-1) or one more
    (+1), at the first visit that can change so."""
    done = False
    found = []
    for journey in journeys:
        visits = []
        for visit in journey.visits:
            if not done and change < 0 and visit.outcome == "pass":
                visit, done = visit.model_copy(update={"outcome": "fail"}), True
            elif not done and change > 0 and visit.outcome == "fail":
                visit, done = visit.model_copy(update={"outcome": "pass"}), True
            visits.append(visit)
        found.append(journey.model_copy(update={"visits": tuple(visits)}))
    return tuple(found)


@given(
    "the same record with two more plays of every run of the processes, one step fewer right in "
    "one and one more in the other"
)
def _with_plays(ctx: Ctx) -> None:
    logs = _logs(ctx)
    for run in LOOPS:
        log = logs[run]
        added: list[Envelope] = []
        tail = log[-1]
        for record in [e.payload for e in log if isinstance(e.payload, ScenariosRan)]:
            if record.purpose not in ("start", "after", "repeat"):
                continue
            plays = (_shifted(record.journeys, -1), _shifted(record.journeys, 1))
            tail = tail.model_copy(
                update={
                    "seq": tail.seq + 1,
                    "payload": PlaysRecorded(
                        purpose=record.purpose, layout=record.layout, plays=plays
                    ),
                }
            )
            added.append(tail)
        logs[run] = (*log, *added)
    ctx.found_logs = logs


@then("the baseline condition's marks carry three plays' counts and their median")
def _baseline_plays(ctx: Ctx) -> None:
    view = _view_of(ctx, ctx.found_logs)
    ctx.answer = view
    assert view.baseline is not None
    marks = view.baseline.marks
    right = marks.tally.right
    assert marks.plays == (right, right - 1, right + 1)
    assert sorted(marks.plays or ())[1] == right


@then("each loop's old and new way carry their plays")
def _loop_plays(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    shown = [row for row in view.loops if row.old_way is not None]
    assert shown
    for row in shown:
        assert row.old_way is not None
        assert row.new_way is not None
        assert len(row.old_way.plays or ()) == 3
        assert len(row.new_way.plays or ()) == 3


@then("a tally of 3 to 5 against 2 to 4 is within the range, and 5 to 6 against 2 to 4 is up")
def _ranges() -> None:
    tally = t.Tally(right=0, of=7, cases_right=0, cases=3)

    def marks(*plays: int) -> t.Marks:
        return t.Marks(tally=tally.model_copy(update={"right": plays[0]}), plays=plays)

    assert overlapping(marks(4, 3, 5), marks(3, 2, 4))
    assert not overlapping(marks(6, 5, 6), marks(3, 2, 4))
    assert not overlapping(t.Marks(tally=tally), t.Marks(tally=tally))


# --- Design note 155 §4, §5 (B155.8, B155.9) -----------------------------------------------------


def _plays_of(tail: Envelope, purpose: str, plays: Any) -> Envelope:
    return tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": PlaysRecorded(
                purpose=purpose,  # type: ignore[arg-type]
                layout="evaluation", plays=plays,
            ),
        }
    )  # fmt: skip


@given(
    "the same record with a starting and a final checkpoint each played three times, their ranges "
    "overlapping"
)
def _checkpoint_plays(ctx: Ctx) -> None:
    logs = _logs(ctx)
    journeys = _start_journeys(logs)
    first, last = LOOPS[0], LOOPS[-1]
    starting = _played(logs[first][-1], "starting_checkpoint", journeys)
    logs[first] = (
        *logs[first], starting,
        _plays_of(starting, "starting_checkpoint", (_shifted(journeys, 1), journeys)),
    )  # fmt: skip
    tail = logs[last][-1]
    kept = tuple(e for e in logs[last] if not isinstance(e.payload, AgentLoopFinished))
    stop = tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": ChainStopped(
                loop=4, reason="no_open_agent", text="the chain stops", loops=3
            ),
        }
    )  # fmt: skip
    final = _played(stop, "checkpoint", _shifted(journeys, 1))
    logs[last] = (
        *kept, stop, final, _plays_of(final, "checkpoint", (journeys, _shifted(journeys, 1))),
    )  # fmt: skip
    ctx.answer = _view_of(ctx, logs)


@then(
    "the headline carries the starting checkpoint's plays and says the checkpoints are within "
    "each other's range"
)
def _checkpoint_within(ctx: Ctx) -> None:
    head: t.Headline = ctx.answer.headline
    assert head.checkpoint_start is not None
    assert head.checkpoint_end is not None
    right = head.checkpoint_start.right
    assert head.checkpoint_start_plays == (right, right + 1, right)
    assert head.checkpoint_end.right == right + 1
    assert head.checkpoint_within is True


@then("the starting checkpoint's marks carry its three plays")
def _starting_plays(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert view.starting_checkpoint is not None
    assert view.starting_checkpoint.plays is not None
    assert len(view.starting_checkpoint.plays) == 3
    final = next(row for row in view.loops if row.final)
    assert final.checkpoint is not None
    assert final.checkpoint.plays is not None
    assert len(final.checkpoint.plays) == 3


def _quality_adopted(logs: dict[str, tuple[Envelope, ...]]) -> tuple[str, int]:
    for run in LOOPS:
        ended = [e.payload for e in logs[run] if isinstance(e.payload, AgentLoopFinished)]
        adopted = set(ended[-1].adopted) if ended else set[int]()
        for envelope in logs[run]:
            step = envelope.payload
            if (
                isinstance(step, LabStepped) and step.outcome == "promoted"
                and step.step in adopted and step.screen is not None
            ):  # fmt: skip
                return run, step.step
    raise AssertionError("the recorded experiment adopts a change by the quality rule")


@given("the same record with a change adopted by the quality rule that won only at canaries")
def _canary_change(ctx: Ctx) -> None:
    logs = _logs(ctx)
    run, number = _quality_adopted(logs)
    changed: list[Envelope] = []
    for envelope in logs[run]:
        step = envelope.payload
        if isinstance(step, LabStepped) and step.step == number and step.screen is not None:
            screen = step.screen.model_copy(update={"canary_only": True})
            envelope = envelope.model_copy(
                update={"payload": step.model_copy(update={"screen": screen})}
            )
        changed.append(envelope)
    logs[run] = tuple(changed)
    ctx.answer = _view_of(ctx, logs)
    ctx.model = f"{run}#{number}"


@then('that change says "better at a canary, no failure point", and no other change does')
def _canary_named(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert ctx.model is not None
    run, number = ctx.model.split("#")
    named = [
        (row.run, change.step)
        for row in view.loops
        for change in row.changes
        if change.sentence.endswith(", better at a canary, no failure point")
    ]
    assert named == [(run, int(number))], named
    for row in view.loops:
        for change in row.changes:
            assert bool(change.at_canaries) == ((row.run, change.step) == (run, int(number)))


@then("the headline counts it apart from the changes that made an agent more right")
def _canary_counted(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    adopted = [c for row in view.loops for c in row.changes if c.outcome == "adopted"]
    assert view.headline.at_canaries == 1
    assert view.headline.more_right == sum(not c.faster and not c.at_canaries for c in adopted)


# --- Design note 157 §5 (B157.20, B157.21) -------------------------------------------------------

PLAYS = 5


def _set(journeys: Any, at: tuple[int, int], outcome: str) -> Any:
    """The same journeys with the visit `at` (journey, visit) set to `outcome`."""
    found = []
    for j, journey in enumerate(journeys):
        visits = tuple(
            visit.model_copy(update={"outcome": outcome}) if (j, v) == at else visit
            for v, visit in enumerate(journey.visits)
        )
        found.append(journey.model_copy(update={"visits": visits}))
    return tuple(found)


def _key(journeys: Any, at: tuple[int, int]) -> str:
    journey = journeys[at[0]]
    return f"{journey.scenario}/{journey.visits[at[1]].store}"


def _both_checkpoints(ctx: Ctx, starting: Any, final: Any) -> None:
    logs = _logs(ctx)
    first, last = LOOPS[0], LOOPS[-1]
    played = _played(logs[first][-1], "starting_checkpoint", starting)
    logs[first] = (
        *logs[first], played, _plays_of(played, "starting_checkpoint", (starting,) * (PLAYS - 1)),
    )  # fmt: skip
    tail = logs[last][-1]
    kept = tuple(e for e in logs[last] if not isinstance(e.payload, AgentLoopFinished))
    stop = tail.model_copy(
        update={
            "seq": tail.seq + 1,
            "payload": ChainStopped(
                loop=4, reason="no_open_agent", text="the chain stops", loops=3
            ),
        }
    )  # fmt: skip
    ended = _played(stop, "checkpoint", final)
    logs[last] = (*kept, stop, ended, _plays_of(ended, "checkpoint", (final,) * (PLAYS - 1)))
    ctx.answer = _view_of(ctx, logs)


FIXED = (0, 0)


def _broken_at(journeys: Any) -> tuple[int, int]:
    """A visit of another scenario and store than FIXED's: the last journey's last visit."""
    at = (len(journeys) - 1, len(journeys[-1].visits) - 1)
    assert _key(journeys, at) != _key(journeys, FIXED)
    return at


@given(
    "the same record with both checkpoints played five times, one visit failing in every "
    "starting play and passing in every final one"
)
def _one_fixed(ctx: Ctx) -> None:
    journeys = _start_journeys(_logs(ctx))
    ctx.fixed = _key(journeys, FIXED)
    _both_checkpoints(ctx, _set(journeys, FIXED, "fail"), _set(journeys, FIXED, "pass"))


@given(
    "the same record with both checkpoints played five times, one visit fixed and another "
    "passing in every starting play and failing in every final one"
)
def _fixed_and_broken(ctx: Ctx) -> None:
    journeys = _start_journeys(_logs(ctx))
    broken = _broken_at(journeys)
    starting = _set(_set(journeys, FIXED, "fail"), broken, "pass")
    final = _set(_set(journeys, FIXED, "pass"), broken, "fail")
    ctx.broken = _key(journeys, broken)
    _both_checkpoints(ctx, starting, final)


def _visit_key(row: t.CheckpointVisit) -> str:
    return f"{row.scenario}/{row.store}"


@then(
    "the experiment carries a row per visit both checkpoints played, in the starting "
    "checkpoint's order"
)
def _rows_per_visit(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    journeys = _start_journeys(_logs(ctx))
    keys = list(dict.fromkeys(f"{j.scenario}/{v.store}" for j in journeys for v in j.visits))
    assert [_visit_key(row) for row in view.checkpoint_visits] == keys


@then(
    "that visit passed 0 of 5 before and 5 of 5 after, each with its Wilson 95% interval, and "
    "reads fixed"
)
def _fixed_row(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    row = next(r for r in view.checkpoint_visits if _visit_key(r) == ctx.fixed)
    assert (row.before.passes, row.before.plays) == (0, PLAYS)
    assert (row.after.passes, row.after.plays) == (PLAYS, PLAYS)
    assert row.before.low == 0.0
    assert row.before.high == pytest.approx(0.4345, abs=1e-3)
    assert row.after.low == pytest.approx(0.5655, abs=1e-3)
    assert row.after.high == 1.0
    assert row.verdict == "fixed"
    assert row.p_higher == pytest.approx(1 / 252)


@then("every other visit reads unchanged")
def _others_unchanged(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    others = [r for r in view.checkpoint_visits if _visit_key(r) != ctx.fixed]
    assert others
    assert all(r.verdict == "unchanged" for r in others), others


@then("the headline carries the final checkpoint's plays")
def _end_plays(ctx: Ctx) -> None:
    head: t.Headline = ctx.answer.headline
    assert head.checkpoint_end is not None
    assert head.checkpoint_end_plays == (head.checkpoint_end.right,) * PLAYS


@then("learning shows at that visit and at no other")
def _shows_one(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    assert [_visit_key(r) for r in view.checkpoint_visits if r.shows] == [ctx.fixed]


@then("learning shows at no visit, and the headline does not say it learned")
def _shows_none(ctx: Ctx) -> None:
    view: t.ExperimentView = ctx.answer
    verdicts = {_visit_key(r): r.verdict for r in view.checkpoint_visits}
    assert verdicts[ctx.fixed] == "fixed"
    assert verdicts[ctx.broken] == "broken"
    assert not any(r.shows for r in view.checkpoint_visits)
    assert view.headline.learned is False
    # The rule itself: a change that made an agent more right and more steps right now learn
    # with these checkpoints only when one of their visits shows learning.
    base = t.Tally(right=3, of=7, cases_right=1, cases=3)
    up = base.model_copy(update={"right": 5})
    assert experiments_learned(1, up, base)
    assert not experiments_learned(1, up, base, view.checkpoint_visits)
    shown = [r.model_copy(update={"shows": r.verdict == "fixed"}) for r in view.checkpoint_visits]
    assert experiments_learned(1, up, base, shown)
