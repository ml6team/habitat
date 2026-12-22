"""Step definitions for features/scenarios_stack.feature (design note 143). Offline: the
journey fakes, the stack executor of a scenarios experiment."""

import dataclasses
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.classes import SURVEY, specifics, survey_draw
from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.events import (
    Actor,
    CheckStarted,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentStarted,
    JourneyCompleted,
    JourneyStarted,
    ReferenceRecorded,
    ScenariosRan,
)
from habitat_core.jobs import EX_WAITING
from habitat_core.lab_types import (
    JourneyRecord,
    LabConfig,
    LocatedTurn,
    VisitFailure,
    VisitTarget,
)
from habitat_core.scenarios import point_key
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import lab_exit_code
from habitat_control.shell import journeys as journeys_module
from habitat_control.shell.lab import LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_stack import LabLearners
from habitat_control.shell.lab_stack_scenarios import ScenariosStackExecutor
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import ModelsAwayError, TransientError, ensure_run
from habitat_control.shell.store import JsonlEventStore

from . import fake_services
from .fake_services import REGISTRY, copy_reference, settings_for
from .journey_fakes import JOURNEYS, STEPS, JourneyServices

scenarios("scenarios_stack.feature")

NAME = "layers-commerce-workstation"
PROFILE = "workstation_fast"
SERVERS = ("WS_Q4B_BASE_URL", "WS_E4B_BASE_URL", "WS_Q2B_BASE_URL", "WS_E2B_BASE_URL")


def unused(*_: object) -> Any:
    raise AssertionError("no learner runs in these scenarios")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        root = copy_reference(tmp)
        path = spec_file(root, "constitution", NAME)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["baseline"] = None
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(root, tmp / "runs")
        settings = dataclasses.replace(
            settings, profile=PROFILE, teams=frozenset(settings.workspace.org.teams),
            environ=dict.fromkeys(SERVERS, "http://models.test/v1"),
        )  # fmt: skip
        loaded = load_layers(path, NAME, models=settings.workspace.models, profile=PROFILE)
        assert isinstance(loaded, LoadedLab), loaded
        self.fakes = JourneyServices()
        self.run_id = lab_run_name(NAME, 0)
        ensure_run(settings, self.run_id, 0)
        self.executor = ScenariosStackExecutor(
            settings=settings, services=REGISTRY, run_id=self.run_id, spec=loaded.spec, seed=0,
            learners=LabLearners(context=unused, harness=unused, searcher=unused),
            client=self.fakes.client,
        )  # fmt: skip
        self.config: LabConfig | None = None
        self.journeys: tuple[JourneyRecord, ...] = ()
        self.found: dict[str, Any] = {}
        # B157.24: whether each episode asked of the runner was quarantined.
        self.quarantined: list[bool] = []


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("the stack executor of a scenarios experiment on fake services")
def executor(ctx: Ctx) -> None:
    ctx.fakes.handovers = {"gus": "jun"}
    ctx.config = ctx.executor.plan().baseline


@when("every scenario of the layout is played once with the agents' pieces")
def play(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.journeys = ctx.executor.processes(ctx.config, "scenarios", "processes-test").journeys


@then("every journey of the layout was played, each visit at its store")
def every_journey(ctx: Ctx) -> None:
    assert [j.journey for j in ctx.journeys] == list(JOURNEYS)
    for journey in ctx.journeys:
        assert [v.store for v in journey.visits] == list(STEPS)


@then(
    "the Shop's visits were played by its team, its front desk first, each seat on its own context"
)
def team_seats(ctx: Ctx) -> None:
    assert ctx.config is not None
    shop = [b for b in ctx.fakes.rollouts if b["agent"]["id"] in ("gus", "jun")]
    # The journeys play at once: each Shop visit opens at Gus and Gus hands over to Jun.
    ids = [b["agent"]["id"] for b in shop]
    assert ids.count("gus") == len(JOURNEYS)
    assert ids.count("jun") == len(JOURNEYS)
    assert ids.index("gus") < ids.index("jun")
    pieces = ctx.executor.pieces(ctx.config)
    for body in shop:
        agent = body["agent"]["id"]
        found = pieces[agent].context
        assert found is not None
        assert body["agent"]["context"] == found.model_dump(mode="json")
    retail = [s for s in ctx.fakes.sessions.values() if s["department"] == "retail"]
    assert retail
    assert all(s.get("team") is not None for s in retail)


@then("each visit's record names its run, its grade and its seconds")
def visit_records(ctx: Ctx) -> None:
    for journey in ctx.journeys:
        for visit in journey.visits:
            assert visit.run == ctx.run_id
            assert visit.outcome in ("pass", "fail")
            assert visit.seconds is not None


@when("every scenario is played with Dev's model option changed")
def dev_option(ctx: Ctx) -> None:
    assert ctx.config is not None
    changed = ctx.config.with_pieces(
        "dev", ctx.config.pieces("dev").model_copy(update={"option": "e4b-low"})
    )
    ctx.journeys = ctx.executor.processes(changed, "scenarios", "processes-dev").journeys


@then("Dev's visits ran on that option and every other agent's on its own route")
def dev_ran(ctx: Ctx) -> None:
    for body in ctx.fakes.rollouts:
        models = {m["model"] for m in body["models"].values()}
        if body["agent"]["id"] == "dev":
            assert any("e4b" in m for m in models), models
        else:
            assert not any("e4b" in m for m in models), (body["agent"]["id"], models)


@given("a run of the processes in which Dev made one expected write and one wrong one")
def dev_writes(ctx: Ctx) -> None:
    ctx.fakes.handovers = {}
    task = STEPS["airline"]
    ctx.fakes.transcripts[task] = (
        Message(role="agent", content="Hi!"),
        Message(role="customer", content="Cancel #W1, please."),
        ToolCall(id="c1", name="cancel_pending_order", arguments={"order_id": "#W1"}),
        ToolResult(call_id="c1", content="cancelled"),
        ToolCall(id="c2", name="cancel_pending_order", arguments={"order_id": "#W2"}),
        ToolResult(call_id="c2", content="cancelled"),
        Message(role="agent", content="Done."),
    )
    ctx.fakes.judge_answer = lambda body: (
        "expected_write"
        if body["action"]["calls"][0]["arguments"].get("order_id") == "#W1"
        else "wrong_write"
    )
    assert ctx.config is not None
    ctx.journeys = ctx.executor.processes(ctx.config, "scenarios", "processes-w").journeys


@when("Dev's canaries are read")
def canaries(ctx: Ctx) -> None:
    ctx.found["points"] = ctx.executor.for_agent("dev", "airline").canaries(ctx.journeys)


@then("its canary is the expected write, at its action, and the wrong one is not a canary")
def canary(ctx: Ctx) -> None:
    points = ctx.found["points"]
    assert points
    assert {p.turn.kind for p in points} == {"decisive_write"}
    assert {p.turn.turn for p in points} == {2}
    assert all(p.agent == "dev" for p in points)
    assert all(not p.failure for p in points)


# --- B144.37 ---------------------------------------------------------------------------------


@when("Dev's visit, failed at its second write, is read for the planner")
def failed_turns(ctx: Ctx) -> None:
    visit = next(v for j in ctx.journeys for v in j.visits if v.store == "airline")
    failed = visit.model_copy(
        update={
            "outcome": "fail",
            "failure": VisitFailure(
                agent="dev", turn=LocatedTurn(kind="wrong_write", action=3, turn=4)
            ),
        }
    )
    ctx.found["turns"] = ctx.executor.for_agent("dev", "airline").visit_turns(failed)


@then(
    "its turns before that decision are the greeting, the customer's message, the first write "
    "and its result"
)
def turns_read(ctx: Ctx) -> None:
    assert ctx.found["turns"] == (
        "agent: Hi!",
        "customer: Cancel #W1, please.",
        'agent calls cancel_pending_order({"order_id": "#W1"})',
        "result: cancelled",
    )


# --- B144.12 ---------------------------------------------------------------------------------


@given("a later learning loop whose start Dev played with the expected write alone")
def later_loop(ctx: Ctx) -> None:
    assert ctx.config is not None
    settings = ctx.executor.settings
    JsonlEventStore(settings.data_dir / ctx.run_id / "events.jsonl", ctx.run_id).append(
        ScenariosRan(purpose="after", layout="scenarios", config=ctx.config, journeys=ctx.journeys),
        Actor(kind="system", id="control"),
        datetime.now(UTC),
    )
    later = lab_run_name(NAME, 1)
    ensure_run(settings, later, 1)
    ctx.found["later"] = dataclasses.replace(ctx.executor, run_id=later, sources=(ctx.run_id,))
    ctx.fakes.transcripts[STEPS["airline"]] = (
        Message(role="agent", content="Hi!"),
        Message(role="customer", content="Cancel #W1, please."),
        ToolCall(id="c1", name="cancel_pending_order", arguments={"order_id": "#W1"}),
        ToolResult(call_id="c1", content="cancelled"),
        Message(role="agent", content="Done."),
    )
    played = ctx.found["later"].processes(ctx.config, "scenarios", "processes-later")
    ctx.found["start"] = played.journeys


@when("the later loop reads Dev's canaries from its start")
def later_canaries(ctx: Ctx) -> None:
    scoped = ctx.found["later"].for_agent("dev", "airline")
    ctx.found["scoped"] = scoped
    ctx.found["points"] = scoped.canaries(ctx.found["start"])


@then(
    "its start's canaries come first, then the earlier run's, each naming the run whose episode "
    "it asks at"
)
def start_first(ctx: Ctx) -> None:
    points = ctx.found["points"]
    later = ctx.found["later"].run_id
    assert [p.run for p in points] == [later] * len(JOURNEYS) + [ctx.run_id] * len(JOURNEYS)
    assert {p.turn.kind for p in points} == {"decisive_write"}
    for point in points:
        archive = ctx.found["scoped"].archive_of(point.run, point.episode)
        assert archive is not None
        assert archive.record.transcript[point.turn.turn].name == "cancel_pending_order"


@then("a start copied from the earlier run asks each of its decisions once")
def copied_once(ctx: Ctx) -> None:
    points = ctx.found["scoped"].canaries(ctx.journeys)
    assert [p.run for p in points] == [ctx.run_id] * len(JOURNEYS)
    assert len({point_key(p) for p in points}) == len(points)


@given("two versions of its baseline condition measured, each with its run of the processes")
def two_versions(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ctx.executor.settings
    runs = ("baseline-commerce-demo-v2", "baseline-commerce-demo-v1")
    for run in runs:
        (settings.data_dir / run).mkdir(parents=True, exist_ok=True)
        (settings.data_dir / run / "events.jsonl").write_text("")
    # Each version's journeys stand for its run, by name.
    monkeypatch.setattr(ScenariosStackExecutor, "recorded_journeys", lambda self, run, log: (run,))
    ctx.found["executor"] = dataclasses.replace(ctx.executor, sources=runs)


@when("the experiment's earlier runs of the processes are read for canaries")
def earlier_read(ctx: Ctx) -> None:
    ctx.found["read"] = list(ctx.found["executor"].earlier_processes())


@then("only the newest version's run is read, the one this experiment's first loop started from")
def newest_only(ctx: Ctx) -> None:
    assert ctx.found["read"] == [("baseline-commerce-demo-v2",)]


# --- B143.21 ---------------------------------------------------------------------------------


@when("the organisation is read")
def organisation_read(ctx: Ctx) -> None:
    del ctx


@then(
    "the organisation lists the shopping trip, the cancelled trip and travel abroad with their "
    "visits in order"
)
def organisation_scenarios(ctx: Ctx) -> None:
    from habitat_control.shell.runs import RunCards
    from habitat_control.shell.scenarios_view import layout_scenarios

    settings = ctx.executor.settings
    found = layout_scenarios(settings.root, settings.workspace, RunCards(settings.data_dir))
    assert [s.id for s in found] == ["shopping_trip", "cancelled_trip", "travel_abroad"]
    assert [v.store for v in found[1].visits] == ["airline", "retail", "banking_knowledge"]
    ctx.found["scenarios"] = found


# --- Design note 154 §7 (B154.12, B154.15): a run of the processes resumes per journey --------

WORK = "processes-after-1"


@given(
    "a run of the processes that stopped when one journey failed at its second visit, the other "
    "completed"
)
def cut_run(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.fakes.failing_once = {"airline"}
    with pytest.raises(Exception, match="scripted failure"):
        ctx.executor.processes(ctx.config, "scenarios", WORK)
    log = ctx.executor.store().read()
    completed = [e.payload for e in log if isinstance(e.payload, JourneyCompleted)]
    assert len(completed) == 1
    ctx.found["completed"] = completed[0]
    ctx.found["cut"] = next(j for j in JOURNEYS if j != completed[0].journey)
    ctx.found["sessions"] = len(ctx.fakes.sessions)


@when("the run of the processes is played again under the same work")
def play_again(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.journeys = ctx.executor.processes(ctx.config, "scenarios", WORK).journeys


def _new_visits(ctx: Ctx) -> list[dict[str, Any]]:
    opened = list(ctx.fakes.sessions.values())[ctx.found["sessions"] :]
    return [s for s in opened if s.get("department") in STEPS]


@then("the cut journey was played again from its first visit")
def from_first(ctx: Ctx) -> None:
    visits = _new_visits(ctx)
    assert [v["department"] for v in visits] == list(STEPS)
    # The first visit carries no hand-over note: the journey starts again, not at its cut.
    assert not (visits[0].get("visit") or {}).get("notes")


@then("only the cut journey was played again")
def only_cut(ctx: Ctx) -> None:
    log = ctx.executor.store().read()
    started = [e.payload.journey for e in log if isinstance(e.payload, JourneyStarted)]
    # Both journeys started in the first attempt; only the cut one starts again.
    assert sorted(started) == sorted([*JOURNEYS, ctx.found["cut"]])
    assert [v["department"] for v in _new_visits(ctx)] == list(STEPS)


@then(
    "the record lists every journey of the layout in its order, the completed one's visits from "
    "before"
)
def every_in_order(ctx: Ctx) -> None:
    assert [j.journey for j in ctx.journeys] == list(JOURNEYS)
    completed: JourneyCompleted = ctx.found["completed"]
    kept = next(j for j in ctx.journeys if j.journey == completed.journey)
    assert [v.episode for v in kept.visits] == list(completed.episodes)
    assert all(v.outcome in ("pass", "fail") for j in ctx.journeys for v in j.visits)


@given("every episode the executor asks for is watched")
def watched(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    real = journeys_module.run_episode

    def run_episode(*args: Any, **kwargs: Any) -> Any:
        ctx.quarantined.append(bool(kwargs.get("quarantined", False)))
        return real(*args, **kwargs)

    monkeypatch.setattr(journeys_module, "run_episode", run_episode)


@when("Dev's first visit is replayed twice with the same configuration")
def replay_dev(ctx: Ctx) -> None:
    assert ctx.config is not None
    found = next(
        (j, i, v) for j in ctx.journeys for i, v in enumerate(j.visits) if v.agent == "dev"
    )  # fmt: skip
    journey, number, visit = found
    target = VisitTarget(
        scenario=journey.scenario, journey=journey.journey, visit=number, store=visit.store,
        task=visit.task, run=visit.run, episode=visit.episode, agent=visit.agent,
    )  # fmt: skip
    played = ctx.executor.replay_visits([ctx.config], [target], 2, "replays-test")
    assert len(played[0][0]) == 2


@then("every episode was asked for in the experiment's quarantined run, as the screen's are")
def all_quarantined(ctx: Ctx) -> None:
    assert ctx.quarantined
    assert all(ctx.quarantined), ctx.quarantined


# --- Design note 158: the survey, the leak list's texts, replays in one pool --------------------


@given("the Airline lists train tasks 0, 5, 7 and 9, its split lock holding 0, 5 and 7 as train")
def airline_train(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(fake_services.TASKS, ("airline", "train"), ["0", "5", "7", "9"])
    path = ctx.executor.settings.root / "constitution" / "splits.lock.json"
    lock = json.loads(path.read_text(encoding="utf-8"))
    lock["departments"]["airline"]["train"] = ["0", "5", "7"]
    path.write_text(json.dumps(lock), encoding="utf-8")
    ctx.fakes.handovers = {}


@when("Dev's survey tasks are read and drawn")
def survey_tasks(ctx: Ctx) -> None:
    train, left_out = ctx.executor.survey_tasks("dev", "airline")
    ctx.found["train"] = train
    ctx.found["left_out"] = left_out
    ctx.found["drawn"] = survey_draw(train, left_out, 24, 0)


@then("the survey plays tasks 0 and 5, leaving out the evaluation layout's task 7 and task 9")
def survey_drawn(ctx: Ctx) -> None:
    assert ctx.found["train"] == ("0", "5", "7", "9")
    assert ctx.found["left_out"] == (STEPS["airline"], "9")
    assert ctx.found["drawn"] == ("0", "5")


@when("Dev's survey plays tasks 0 and 5")
def survey_plays(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.found["survey"] = ctx.executor.survey_visits(
        ctx.config, "dev", "airline", ("0", "5"), "survey-dev"
    )


@when("Dev's survey is played again under the same work with tasks 0, 5 and 7")
def survey_again(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.found["survey"] = ctx.executor.survey_visits(
        ctx.config, "dev", "airline", ("0", "5", "7"), "survey-dev"
    )


@then("each of tasks 0, 5 and 7 was played once at the Airline by Dev, alone and with no journey")
def survey_alone(ctx: Ctx) -> None:
    opened = [s for s in ctx.fakes.sessions.values() if s["department"] == "airline"]
    assert sorted(s["task_id"] for s in opened) == ["0", "5", "7"]
    assert all(s.get("team") is None for s in opened)
    started = [
        e.payload
        for e in ctx.executor.store().read()
        if isinstance(e.payload, EpisodeStarted)
        and (e.payload.episode_id or "").startswith("survey-dev-")
    ]
    assert len(started) == 3
    assert all(p.journey is None for p in started), started


@then("the survey's record lists tasks 0, 5 and 7 in that order, from this run")
def survey_record(ctx: Ctx) -> None:
    visits = ctx.found["survey"]
    assert [v.task for v in visits] == ["0", "5", "7"]
    assert all(v.run == ctx.run_id and v.agent == "dev" and v.store == "airline" for v in visits)


@given(
    "a survey task whose customer names reservation ZFA04Y from DFW and whose tool returns 250.00"
)
def leaky_task(ctx: Ctx) -> None:
    ctx.fakes.transcripts["0"] = (
        Message(role="agent", content="Hi!"),
        Message(role="customer", content="My reservation ZFA04Y from DFW was cancelled."),
        ToolCall(id="c1", name="get_reservation_details", arguments={"reservation_id": "ZFA04Y"}),
        ToolResult(call_id="c1", content='{"total": 250.00}'),
        Message(role="agent", content="Done."),
    )


@when("the leak texts of its visit at task 0 are read")
def leak_texts(ctx: Ctx) -> None:
    visit = next(v for v in ctx.found["survey"] if v.task == "0")
    ctx.found["texts"], ctx.found["allowed"] = ctx.executor.leak_texts((visit,))


@then("the texts hold the customer's message, the tool call's arguments and the tool's result")
def texts_held(ctx: Ctx) -> None:
    texts = ctx.found["texts"]
    assert "My reservation ZFA04Y from DFW was cancelled." in texts
    assert json.dumps({"reservation_id": "ZFA04Y"}) in texts
    assert '{"total": 250.00}' in texts


@then("the allowed text holds the department's policy and its tools' schemas")
def allowed_held(ctx: Ctx) -> None:
    allowed = ctx.found["allowed"]
    assert ctx.fakes.policy in allowed
    assert "cancel_pending_order" in allowed


@then("the leak list holds ZFA04Y, DFW and 250.00")
def leak_list(ctx: Ctx) -> None:
    found = specifics(ctx.found["texts"], ctx.found["allowed"])
    assert {"ZFA04Y", "DFW", "250.00"} <= found, found


@when("Dev's journey visit and its survey task 0 are replayed twice each with two configurations")
def replay_two(ctx: Ctx) -> None:
    assert ctx.config is not None
    journey, number, visit = next(
        (j, i, v) for j in ctx.journeys for i, v in enumerate(j.visits) if v.agent == "dev"
    )
    surveyed = next(v for v in ctx.found["survey"] if v.task == "0")
    targets = [
        VisitTarget(
            scenario=journey.scenario, journey=journey.journey, visit=number, store=visit.store,
            task=visit.task, run=visit.run, episode=visit.episode, agent=visit.agent,
        ),
        VisitTarget(
            scenario=SURVEY, journey="", visit=0, store="airline", task="0",
            run=surveyed.run, episode=surveyed.episode, agent="dev",
        ),
    ]  # fmt: skip
    changed = ctx.config.with_pieces(
        "dev", ctx.config.pieces("dev").model_copy(update={"option": "e4b-low"})
    )
    before = set(ctx.fakes.sessions)
    ctx.found["replayed"] = ctx.executor.replay_visits(
        [changed, ctx.config], targets, 2, "replays-test"
    )
    ctx.found["targets"] = targets
    ctx.found["opened"] = [v for k, v in ctx.fakes.sessions.items() if k not in before]


@then("each configuration has two replays of each target, in the targets' order")
def replay_shape(ctx: Ctx) -> None:
    replayed = ctx.found["replayed"]
    assert len(replayed) == 2
    for arm in replayed:
        assert [len(t) for t in arm] == [2, 2]
        assert [arm[t][0].task for t in range(2)] == [x.task for x in ctx.found["targets"]]


@then(
    "the survey task's replays were opened with no journey and empty notes, "
    "the journey visit's with its journey"
)
def replay_journeys(ctx: Ctx) -> None:
    opened = ctx.found["opened"]
    survey = [s for s in opened if s["task_id"] == "0"]
    assert len(survey) == 4
    assert all(s.get("visit") == {"notes": ""} for s in survey), survey
    started = {
        e.payload.episode_id: e.payload.journey
        for e in ctx.executor.store().read()
        if isinstance(e.payload, EpisodeStarted)
        and (e.payload.episode_id or "").startswith("replays-test")
    }
    journey = ctx.found["targets"][0].journey
    assert sorted(started.values(), key=str) == sorted([journey] * 4 + [None] * 4, key=str)


# --- Design note 159 §8: replays graded before are kept (B159.7) ---------------------------------


def _replay_task_0(ctx: Ctx, replays: int, work: str) -> Any:
    assert ctx.config is not None
    surveyed = next(v for v in ctx.found["survey"] if v.task == "0")
    target = VisitTarget(
        scenario=SURVEY, journey="", visit=0, store="airline", task="0", run=surveyed.run,
        episode=surveyed.episode, agent="dev",
    )  # fmt: skip
    changed = ctx.config.with_pieces(
        "dev", ctx.config.pieces("dev").model_copy(update={"option": "e4b-low"})
    )
    before = set(ctx.fakes.sessions)
    played = ctx.executor.replay_visits([changed, ctx.config], [target], replays, work)
    ctx.found["opened"] = [k for k in ctx.fakes.sessions if k not in before]
    return played


@when("Dev's survey task 0 is replayed once with two configurations under one work")
def replay_first(ctx: Ctx) -> None:
    ctx.found["first"] = _replay_task_0(ctx, 1, "held-out-0-ab12cd34")
    assert len(ctx.found["opened"]) == 2


@when("it is replayed twice with the same configurations under the same work")
def replay_second(ctx: Ctx) -> None:
    ctx.found["second"] = _replay_task_0(ctx, 2, "held-out-0-ab12cd34")


@then("the second round opened only each configuration's second replay")
def opened_lacking(ctx: Ctx) -> None:
    assert len(ctx.found["opened"]) == 2, ctx.found["opened"]
    second = ctx.found["second"]
    assert [len(arm[0]) for arm in second] == [2, 2]


@then("each configuration's first replay is the visit graded in the first round")
def kept_first(ctx: Ctx) -> None:
    first, second = ctx.found["first"], ctx.found["second"]
    for arm in range(2):
        assert second[arm][0][0] == first[arm][0][0]
        assert second[arm][0][1].episode != first[arm][0][0].episode


def _replay_grades(ctx: Ctx) -> int:
    return sum(
        1
        for e in ctx.executor.store().read()
        if isinstance(e.payload, EpisodeGraded)
        and (e.payload.episode_id or "").startswith("held-out-0-ab12cd34-")
    )


@when("the customer's model goes away and it is replayed twice under the same work")
def replay_while_away(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    # Design note 161: the retries' waits are skipped, not the retries.
    defaults = retrying.__kwdefaults__
    assert defaults is not None
    monkeypatch.setitem(defaults, "sleep", lambda _: None)
    ctx.found["graded"] = _replay_grades(ctx)
    assert ctx.found["graded"] == 2
    ctx.fakes.termination = "counterpart_unavailable"
    try:
        _replay_task_0(ctx, 2, "held-out-0-ab12cd34")
    except TransientError as error:
        ctx.found["error"] = error
    finally:
        ctx.fakes.termination = "customer_stop"


@then("the replays stop with a models-away failure after their retries, and nothing more is graded")
def stopped_away(ctx: Ctx) -> None:
    error = ctx.found["error"]
    assert isinstance(error, ModelsAwayError), error
    assert str(error) == (
        "gave up after 5 attempts: the customer's model stayed throttled (design note 069)"
    )
    assert lab_exit_code(error) == EX_WAITING
    assert _replay_grades(ctx) == ctx.found["graded"]


@when("the models answer again and it is replayed twice under the same work")
def replay_after(ctx: Ctx) -> None:
    ctx.found["second"] = _replay_task_0(ctx, 2, "held-out-0-ab12cd34")
    assert _replay_grades(ctx) == 4


@then("replayed under another work, every replay is played")
def other_work(ctx: Ctx) -> None:
    _replay_task_0(ctx, 2, "held-out-0-ffffffff")
    assert len(ctx.found["opened"]) == 4


# --- Design note 159, the open items: partitions and the record's measurements -------------------


@when("the Airline's partitions are assigned and read")
def partitions_on_files(ctx: Ctx) -> None:
    before = ctx.executor.record().runs.names()
    ctx.executor.assign_partitions(("airline",), 0)
    ctx.found["runs"] = (before, ctx.executor.record().runs.names())
    ctx.found["partitions"] = ctx.executor.partitions("dev", "airline")


@then("nothing was assigned, and the Airline's tasks have no partition")
def no_partitions(ctx: Ctx) -> None:
    # The suite's store is the files store, which holds no partitions (note 159 §2).
    assert not ctx.executor.partitioned()
    before, after = ctx.found["runs"]
    assert before == after
    assert "harness" not in after
    assert ctx.found["partitions"] == {}


def _measured_run(
    ctx: Ctx, run: str, experiment: str | None, seed: int, source: str, at: float
) -> None:
    """A run of the record with a start copied from `source` and a reference of two plays,
    its log last changed at `at`."""
    settings = ctx.executor.settings
    store = ensure_run(settings, run, seed)
    actor = Actor(kind="system", id="lab")
    now = datetime.now(UTC)
    if experiment is not None:
        store.append(
            ExperimentStarted(experiment=experiment, arm="lab", seed=seed, spec="0", overrides={}),
            actor, now,
        )  # fmt: skip
    start = ScenariosRan(
        purpose="start", layout="scenarios", config=LabConfig(agents={}), journeys=(), source=source
    )
    store.append(start, actor, now)
    store.append(ReferenceRecorded(layout="scenarios", plays=((), ())), actor, now)
    os.utime(settings.data_dir / run / "events.jsonl", (at, at))


@given(
    "the record holds the first and the second loop of an older experiment, the first loop of a "
    "newer one, a run of no experiment, and this run, each with a reference"
)
def record_of_runs(ctx: Ctx) -> None:
    _measured_run(ctx, "exp-older-layers-s0", "older", 0, "baseline-commerce-v1", 1_000.0)
    _measured_run(ctx, "exp-older-layers-s1", "older", 1, "exp-older-layers-s0", 2_000.0)
    _measured_run(ctx, "exp-newer-layers-s0", "newer", 0, "baseline-commerce-v2", 3_000.0)
    _measured_run(ctx, "dev-run", None, 0, "baseline-commerce-v2", 4_000.0)
    _measured_run(ctx, ctx.run_id, NAME, 0, "baseline-commerce-v2", 5_000.0)


@when("the record's measurements are read")
def measurements_read(ctx: Ctx) -> None:
    ctx.found["measured"] = ctx.executor.recorded_measurements()


@then(
    "they are the newer experiment's first loop's and then the older experiment's first loop's, "
    "each with its start's configuration and source"
)
def measurements_are(ctx: Ctx) -> None:
    found = ctx.found["measured"]
    assert [(m.run, m.baseline) for m in found] == [
        ("exp-newer-layers-s0", "baseline-commerce-v2"),
        ("exp-older-layers-s0", "baseline-commerce-v1"),
    ]
    assert all(m.config == LabConfig(agents={}) for m in found)
    assert all(len(m.reference) == 2 for m in found)


@then("neither a later loop, a run of no experiment nor this run is among them")
def measurements_leave_out(ctx: Ctx) -> None:
    runs = {m.run for m in ctx.found["measured"]}
    assert not runs & {"exp-older-layers-s1", "dev-run", ctx.run_id}


# --- Design note 162: the reference a check recorded ---------------------------------------------


@given(
    parsers.parse(
        "the record holds the first loop of an older experiment with a reference of two plays, "
        "and its second loop with {check} and a reference of five plays"
    )
)
def record_with_check(ctx: Ctx, check: str) -> None:
    _measured_run(ctx, "exp-older-layers-s0", "older", 0, "baseline-commerce-v1", 1_000.0)
    _measured_run(ctx, "exp-older-layers-s1", "older", 1, "exp-older-layers-s0", 2_000.0)
    store = ensure_run(ctx.executor.settings, "exp-older-layers-s1", 1)
    actor = Actor(kind="system", id="lab")
    now = datetime.now(UTC)
    if check == "a check begun":
        store.append(CheckStarted(loop=2, experiment_run=1, kind="end", covers=(1,)), actor, now)
    else:
        assert check == "no check"
    store.append(ReferenceRecorded(layout="scenarios", plays=((),) * 5), actor, now)


@then(
    parsers.parse(
        "the older experiment's measurements are its first loop's, with the reference of "
        "{plays} plays, read from its {loop} loop"
    )
)
def measurements_with_reference(ctx: Ctx, plays: str, loop: str) -> None:
    (found,) = ctx.found["measured"]
    assert (found.run, found.baseline) == ("exp-older-layers-s0", "baseline-commerce-v1")
    assert len(found.reference) == {"two": 2, "five": 5}[plays]
    held_by = {"first": "exp-older-layers-s0", "second": "exp-older-layers-s1"}[loop]
    assert (found.reference_run or found.run) == held_by
