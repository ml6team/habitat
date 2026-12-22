"""Step definitions for features/harness_stack.feature (design note 159, step 3: the
harness's port on the stack). Offline: the journey fakes, the scenarios stack executor of a
spec with `harness`, a learn service that records what it is asked and answers a script, and
the record's counts and the `memory` server's index as functions of the test."""

import dataclasses
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.classes import class_targets
from habitat_core.context import PlaybookItem, Scope
from habitat_core.dataset import ClassCounts, Diagnosis, QueryRefused, record_of
from habitat_core.events import CandidateProposed
from habitat_core.harness_asks import ImplementAsk, PlanAsk, TrackAsk
from habitat_core.harness_loop import ClassTasks
from habitat_core.harness_records import (
    ImprovementPlan,
    LoopResult,
    MemoryEntry,
    PlannedChange,
)
from habitat_core.lab_types import LabConfig, VisitRecord
from habitat_core.learning import AttemptResult
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell import lab_stack_harness as port
from habitat_control.shell.agents import agent_tag
from habitat_control.shell.lab import LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_ahead import Ahead, play_ahead, replay_pair
from habitat_control.shell.lab_harness import ChangeAsk, ClassAsk, DiagnoseAsk, TrackQuery
from habitat_control.shell.lab_stack import LabLearners
from habitat_control.shell.lab_stack_scenarios import ScenariosStackExecutor
from habitat_control.shell.runner import ensure_run

from .fake_services import REGISTRY, copy_reference, settings_for
from .journey_fakes import JourneyServices

scenarios("harness_stack.feature")

BASE = "layers-commerce-workstation"
NAME = "harness-commerce-stack-test"
PROFILE = "workstation_fast"
SERVERS = ("WS_Q4B_BASE_URL", "WS_E4B_BASE_URL", "WS_Q2B_BASE_URL", "WS_E2B_BASE_URL")
MODELS = {"model": {}, "second_model": {}}
USAGE = [{"role": "reflect.gepa", "calls": 2, "input_tokens": 900, "output_tokens": 100}]
QUERY = "SELECT case_id FROM steps WHERE agent = 'dev' AND outcome = 'fail'"
COUNTS = ClassCounts(learning=6, learning_passed=0, held_out=6, held_out_passed=1)


def unused(*_: object) -> Any:
    raise AssertionError("no round's learner runs in these scenarios")


def _diagnosis(query: str = QUERY, name: str = "writes without looking the record up") -> Diagnosis:
    return Diagnosis(
        scope="agent", department="airline", agent="dev", failure_class=name, class_query=query,
        cases=("survey-dev-0",), cause="it has no procedure for it", lever="context",
        reason="the procedure is the context's", covers=6, refuted_by="the cases passing",
    )  # fmt: skip


PLAN = ImprovementPlan(
    diagnoses=(record_of(_diagnosis()),),
    changes=(PlannedChange(lever="context", change="a procedure to look the record up"),),
    predicts="the class's failed learning cases pass",
    at_risk="none",
)


class NoMeter:
    """A meter of the run that admits nothing."""

    def __init__(self, account: str) -> None:
        self.account = account

    def tag(self, work: str, episode: str | None = None) -> str:
        del episode
        return f"{self.account}/{work}"

    def admit_call(self, *_: object) -> Any:
        return dataclasses.make_dataclass("Refused", ["admitted", "text"])(
            False, "the run's budget is spent"
        )


@dataclass
class Ctx:
    executor: ScenariosStackExecutor
    config: LabConfig
    fakes: JourneyServices
    learning: tuple[VisitRecord, ...] = ()
    asked: list[tuple[str, dict[str, Any]]] = field(
        default_factory=list[tuple[str, dict[str, Any]]]
    )
    answers: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    indexed: list[tuple[str, int, int]] = field(default_factory=list[tuple[str, int, int]])
    found: Any = None

    def post(self, path: str, body: Any) -> dict[str, Any]:
        self.asked.append((path, json.loads(json.dumps(dict(body)))))
        return self.answers[path]

    def index(self, url: str, experiment_run: int, loop: int) -> dict[str, object]:
        self.indexed.append((url, experiment_run, loop))
        if loop == 9:
            raise RuntimeError("the connection was refused")
        return {"episodes": 4, "rows": 31, "experiment_run": experiment_run}

    def class_ask(self) -> ClassAsk:
        diagnosis = _diagnosis()
        return ClassAsk(
            loop=1, experiment=NAME, agent="dev", store="airline", record=record_of(diagnosis),
            diagnosis=diagnosis, counts=COUNTS, config=self.config, learning=self.learning,
            earlier=("learning loop 0: nothing tried",),
        )  # fmt: skip

    def change_ask(self, attempt: int = 1, refused: str = "") -> ChangeAsk:
        return ChangeAsk(
            of=self.class_ask(), plan=PLAN, plan_record="sha256:plan", step=3, attempt=attempt,
            refused=refused,
        )  # fmt: skip

    def last(self, path: str) -> dict[str, Any]:
        return [body for asked, body in self.asked if asked == path][-1]


def _counts(query: str) -> ClassCounts | QueryRefused:
    if "no_such_column" in query:
        return QueryRefused(reason="the class query does not run: no_such_column")
    return COUNTS


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    root = copy_reference(tmp_path)
    data = yaml.safe_load(spec_file(root, "constitution", BASE).read_text(encoding="utf-8"))
    data["baseline"] = None
    data["layers"].pop("model", None)
    data["lab_runner"] = "claude-code"
    data["harness"] = {"agents": ["dev", "kai"], "performance": {"iterations": 7}}
    path = spec_file(root, "constitution", NAME)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = settings_for(root, tmp_path / "runs")
    settings = dataclasses.replace(
        settings, profile=PROFILE, teams=frozenset(settings.workspace.org.teams),
        environ=dict.fromkeys(SERVERS, "http://models.test/v1"),
    )  # fmt: skip
    loaded = load_layers(path, NAME, models=settings.workspace.models, profile=PROFILE)
    assert isinstance(loaded, LoadedLab), loaded
    fakes = JourneyServices()
    run_id = lab_run_name(NAME, 0)
    ensure_run(settings, run_id, 0)
    executor = ScenariosStackExecutor(
        settings=settings, services=REGISTRY, run_id=run_id, spec=loaded.spec, seed=0,
        learners=LabLearners(context=unused, harness=unused, searcher=unused),
        client=fakes.client,
    )  # fmt: skip
    found = Ctx(executor=executor, config=executor.plan().baseline, fakes=fakes)
    found.executor = dataclasses.replace(
        executor,
        harness_ports=port.HarnessPorts(
            post=found.post, index=found.index, counts=_counts,
            tasks=lambda query, department: ClassTasks(),
        ),
    )  # fmt: skip
    found.answers = {
        "/plan": {
            "plan": PLAN.model_dump(mode="json"), "iterations": 5, "second_model_calls": 2,
            "usage": USAGE, "error": None,
        },
        "/implement": {"changes": [], "summary": "", "usage": USAGE},
        "/diagnose": {"diagnoses": [], "refused": [], "iterations": 1, "second_model_calls": 0},
        "/track": {"entries": [], "summary": "", "usage": USAGE},
    }  # fmt: skip
    return found


@given(
    "the stack executor of a harness experiment on fake services, with Dev's survey of tasks 0 "
    "and 5 played"
)
def surveyed(ctx: Ctx) -> None:
    ctx.fakes.handovers = {}
    ctx.learning = tuple(
        ctx.executor.survey_visits(ctx.config, "dev", "airline", ("0", "5"), "survey-dev")
    )
    assert [v.task for v in ctx.learning] == ["0", "5"]


# --- The servers ---------------------------------------------------------------------------------


@then(
    "the diagnostic and the performance agent are given interactions, traces, metrics and "
    "memory at its reading address with read alone"
)
def reading(ctx: Ctx) -> None:
    for agent in (port.DIAGNOSE, port.PLAN, port.IMPLEMENT):
        found = port.agent_servers({}, agent)
        assert [s.name for s in found] == ["interactions", "traces", "metrics", "memory"]
        assert (found[-1].url, found[-1].tools) == ("http://dataset-memory:8080/mcp", ("read",))


@then("the tracker agent is given memory at its writing address with every tool")
def writing() -> None:
    found = port.agent_servers({}, port.TRACK)
    assert [s.name for s in found] == ["interactions", "traces", "metrics", "memory"]
    assert (found[-1].url, found[-1].tools) == ("http://dataset-memory:8080/mcp/tracker", ())


@then("the addresses are the environment's when it names them")
def named() -> None:
    environ = {
        "HABITAT_DATASET_SERVERS": "traces=http://a/mcp",
        "HABITAT_MEMORY_SERVER": "http://m/mcp",
        "HABITAT_MEMORY_TRACKER_SERVER": "http://m/mcp/w",
    }
    assert [(s.name, s.url) for s in port.agent_servers(environ, port.PLAN)] == [
        ("traces", "http://a/mcp"), ("memory", "http://m/mcp")
    ]  # fmt: skip
    assert port.agent_servers(environ, port.TRACK)[-1].url == "http://m/mcp/w"


# --- plan ----------------------------------------------------------------------------------------


@when("the performance agent is asked for a plan for Dev's class")
def ask_plan(ctx: Ctx) -> None:
    ctx.found = port.plan_change(ctx.executor, ctx.class_ask())


def _whole(body: dict[str, Any]) -> dict[str, Any]:
    """The body as the learn service reads it: `run_agent` added the models and the caps."""
    assert {"model", "second_model", "caps"} <= set(body)
    assert set(body["caps"]) == {"tokens", "iterations", "second_model_calls"}
    return body


@then('the learn service was asked at "/plan" with a body that is a plan\'s ask')
def plan_body(ctx: Ctx) -> None:
    ((path, body),) = ctx.asked
    assert path == "/plan"
    # The ask forbids a field it does not know.
    asked = PlanAsk.model_validate(_whole(body))
    assert asked.caps.iterations == 7
    assert [s.name for s in asked.servers] == ["interactions", "traces", "metrics", "memory"]
    assert asked.servers[-1].tools == ("read",)


@then("the body names the diagnosis, its counts, the learning cases and the earlier results")
def plan_names(ctx: Ctx) -> None:
    asked = PlanAsk.model_validate(ctx.last("/plan"))
    assert (asked.agent, asked.department, asked.loop, asked.experiment) == (
        "dev", "airline", 1, NAME
    )  # fmt: skip
    assert asked.record == record_of(asked.diagnosis)
    assert asked.counts == COUNTS
    assert asked.learning_cases == tuple(v.episode for v in ctx.learning)
    assert asked.earlier == ("learning loop 0: nothing tried",)


@then(
    "the bench holds the context and the harness learner's requests on the learning visits, "
    "one variant and no coding model"
)
def bench(ctx: Ctx) -> None:
    asked = PlanAsk.model_validate(ctx.last("/plan"))
    assert sorted(asked.bench.attempts) == ["harness", "prompt"]
    for layer, request in asked.bench.attempts.items():
        assert (request.layer, request.agent, request.variants) == (layer, "dev", 1)
        assert request.coding is None
        assert not request.bundle
        assert "code" not in request.surfaces
        assert request.departments == ("airline",)
    assert asked.bench.attempts["harness"].surfaces == ("settings",)
    assert asked.bench.policy


@then("the answer is the plan the service returned, with what its run used")
def plan_answer(ctx: Ctx) -> None:
    assert ctx.found.plan == PLAN
    assert ctx.found.error is None
    assert (ctx.found.iterations, ctx.found.second_model_calls) == (5, 2)
    assert sum(u.input_tokens + u.output_tokens for u in ctx.found.usage) == 1000


def _tagged(ctx: Ctx, path: str, work: str) -> None:
    body = ctx.last(path)
    tag = agent_tag(None, work)
    assert tag in json.dumps(body["model"])
    assert tag in json.dumps(body["second_model"])
    attempts = body["bench"]["attempts"]
    assert sorted(attempts) == ["harness", "prompt"]
    for request in attempts.values():
        said = json.dumps(request["reflection"])
        assert tag in said, (work, said)
        # The round's own name is not its tag: an attempt's round tags its own work.
        assert request["round"] not in said


@then(
    parsers.parse(
        'every request on the bench sends the tag of the work "{work}", as the agent\'s own '
        "models do"
    )
)
def tagged(ctx: Ctx, work: str) -> None:
    _tagged(ctx, "/plan" if work.startswith("plan") else "/implement", work)


@when("the performance agent is asked a second time for a change set")
def ask_again(ctx: Ctx) -> None:
    ctx.found = port.implement_change(ctx.executor, ctx.change_ask(2, "it holds no change"))
    assert ctx.last("/implement")["refused"] == "it holds no change"


@given("a meter that admits no agent")
def no_meter(ctx: Ctx) -> None:
    settings = dataclasses.replace(
        ctx.executor.settings,
        meter=NoMeter(ctx.executor.run_id),  # type: ignore[arg-type]
    )
    ctx.executor = dataclasses.replace(ctx.executor, settings=settings)


@then('the answer\'s error starts with "not admitted" and the learn service was asked nothing')
def not_admitted(ctx: Ctx) -> None:
    assert ctx.found.plan is None
    assert ctx.found.error == "not admitted: the run's budget is spent"
    assert ctx.asked == []


@given("a learn service whose agents answer an error and nothing else")
def failing(ctx: Ctx) -> None:
    error = {"error": "the model's answer could not be read", "usage": USAGE, "iterations": 20}
    ctx.answers = {
        "/plan": dict(error),
        "/diagnose": {**error, "diagnoses": [], "refused": [], "second_model_calls": 3},
    }


@then("the answer holds the error and no plan")
def error_no_plan(ctx: Ctx) -> None:
    assert ctx.found.plan is None
    assert ctx.found.error == "the model's answer could not be read"
    assert ctx.found.iterations == 20
    assert ctx.found.usage


@when("the diagnostic agent is asked")
def ask_diagnose(ctx: Ctx) -> None:
    ctx.found = port.diagnose_loop(
        ctx.executor,
        DiagnoseAsk(loop=2, experiment=NAME, scope="the organisation", question="Where and why?"),
    )


@then("the answer holds the error and no diagnosis")
def error_no_diagnosis(ctx: Ctx) -> None:
    assert ctx.found.diagnoses == ()
    assert ctx.found.use.error == "the model's answer could not be read"
    assert ctx.found.use.iterations == 20
    assert ctx.found.use.second_model_calls == 3


# --- implement -----------------------------------------------------------------------------------


@given("a performance agent that returns new resolve instructions and a new playbook item")
def two_changes(ctx: Ctx) -> None:
    item = PlaybookItem(
        id="p1", type="strategy", scope=Scope(department="airline"),
        text="Look the reservation up before any write.", source="reflection",
        episodes=("survey-dev-0",),
    )  # fmt: skip
    changes = (
        AttemptResult(
            surface="resolve",
            instructions={"resolve": "Look every record up first."},
            lines=("+ Look every record up first.",),
        ),
        AttemptResult(surface="playbook", playbook=(item,), lines=(f"+ {item.text}",)),
    )
    ctx.answers["/implement"] = {
        "changes": [c.model_dump(mode="json") for c in changes],
        "summary": "a procedure in the instructions and the playbook",
        "iterations": 9, "second_model_calls": 4, "usage": USAGE,
    }  # fmt: skip


@given("a performance agent that returns a settings change with no settings")
def bad_settings(ctx: Ctx) -> None:
    change = AttemptResult(surface="settings", lines=("+ max_steps: 400",))
    ctx.answers["/implement"] = {
        "changes": [change.model_dump(mode="json")], "summary": "more steps", "usage": USAGE,
    }  # fmt: skip


@when("the performance agent is asked for a change set")
def ask_implement(ctx: Ctx) -> None:
    ctx.found = port.implement_change(ctx.executor, ctx.change_ask())


@then(
    'the learn service was asked at "/implement" with a body that is a change set\'s ask, '
    "naming the plan and its record"
)
def implement_body(ctx: Ctx) -> None:
    ((path, body),) = ctx.asked
    assert path == "/implement"
    asked = ImplementAsk.model_validate(_whole(body))
    assert (asked.plan, asked.plan_record, asked.refused) == (PLAN, "sha256:plan", "")


def _proposed(ctx: Ctx) -> list[CandidateProposed]:
    log = ensure_run(ctx.executor.settings, ctx.executor.run_id, 0).read()
    return [e.payload for e in log if isinstance(e.payload, CandidateProposed)]


@then("two candidates were proposed in the run, the second on the first")
def one_after_another(ctx: Ctx) -> None:
    first, second = _proposed(ctx)
    assert second.parent == first.candidate
    assert first.parent == ctx.config.of_agent("dev").context


@then("the change set's candidate carries both changes, with each surface's lines")
def candidate(ctx: Ctx) -> None:
    found = ctx.found
    assert found.refused == ""
    assert found.use.error is None
    assert found.agent == "dev"
    assert found.candidate is not None
    assert found.candidate.context == _proposed(ctx)[-1].candidate
    assert [(c.surface, c.lines) for c in found.changes] == [
        ("resolve", ("+ Look every record up first.",)),
        ("playbook", ("+ Look the reservation up before any write.",)),
    ]
    assert found.summary
    assert found.use.iterations == 9


@then(parsers.parse('the change set has no candidate and says "{why}"'))
def refused(ctx: Ctx, why: str) -> None:
    assert ctx.found.candidate is None
    assert why in ctx.found.refused
    assert [c.surface for c in ctx.found.changes] == ["settings"]
    assert _proposed(ctx) == []


# --- diagnose, track, index ----------------------------------------------------------------------


@given(
    "a diagnostic agent that returns two diagnoses, the second with a class query the record "
    "refuses"
)
def two_diagnoses(ctx: Ctx) -> None:
    bad = _diagnosis("SELECT case_id FROM steps WHERE no_such_column = 1", "a class of no column")
    ctx.answers["/diagnose"] = {
        "diagnoses": [_diagnosis().model_dump(mode="json"), bad.model_dump(mode="json")],
        "refused": [{"item": 3, "reason": "it names no case"}],
        "iterations": 12, "second_model_calls": 6, "usage": USAGE, "error": None,
    }  # fmt: skip


@then('the learn service was asked at "/diagnose" with the scope, the question and the servers')
def diagnose_body(ctx: Ctx) -> None:
    ((path, body),) = ctx.asked
    assert path == "/diagnose"
    assert set(body) == {"scope", "question", "servers", "model", "second_model", "caps"}
    assert (body["scope"], body["question"]) == ("the organisation", "Where and why?")
    assert body["servers"][-1] == {
        "name": "memory", "url": "http://dataset-memory:8080/mcp", "key": None,
        "tools": ["read"],
    }  # fmt: skip
    assert agent_tag(None, "diagnose-2") in json.dumps(body["model"])


@then(
    "the answer holds the first diagnosis with its record and its counts, and the second as "
    "refused with the reason"
)
def diagnoses(ctx: Ctx) -> None:
    (found,) = ctx.found.diagnoses
    assert (found.record, found.counts, found.loop) == (record_of(_diagnosis()), COUNTS, 2)
    assert ctx.found.refused == (
        "item 3: it names no case",
        '"a class of no column": the class query does not run: no_such_column',
    )
    assert ctx.found.use.iterations == 12
    assert ctx.found.use.error is None


ENTRY = MemoryEntry(bank="agent", entry="dev-looks-up", content="Dev writes before it reads.")


@given("a tracker agent that wrote one entry and then failed")
def tracker(ctx: Ctx) -> None:
    ctx.answers["/track"] = {
        "entries": [ENTRY.model_dump(mode="json")], "summary": "",
        "error": "the memory server refused the second entry", "usage": USAGE,
    }  # fmt: skip


@when("the tracker agent is asked")
def ask_track(ctx: Ctx) -> None:
    diagnosis = _diagnosis()
    ctx.found = port.track_loop(
        ctx.executor,
        TrackQuery(
            loop=1, experiment=NAME, agent="dev", store="airline", record=record_of(diagnosis),
            diagnosis=diagnosis, plan=PLAN, change_lines=("+ a line",),
            result=LoopResult(diagnosis=record_of(diagnosis), verdict="refused", text="refused"),
            figures={"gain_points": 0.0, "minutes_by_stage": {"observe": 1.5}},
        ),
    )  # fmt: skip


@then(
    'the learn service was asked at "/track" with a body that is a tracker\'s ask, for '
    "experiment run 1"
)
def track_body(ctx: Ctx) -> None:
    ((path, body),) = ctx.asked
    assert path == "/track"
    asked = TrackAsk.model_validate(_whole(body))
    assert (asked.experiment_run, asked.loop, asked.agent, asked.department) == (
        1, 1, "dev", "airline"
    )  # fmt: skip
    assert asked.servers[-1].url == "http://dataset-memory:8080/mcp/tracker"
    assert asked.servers[-1].tools == ()
    assert asked.plan == PLAN
    assert asked.figures["gain_points"] == 0.0


@then("the answer holds the entry and the error")
def track_answer(ctx: Ctx) -> None:
    assert ctx.found.entries == (ENTRY,)
    assert ctx.found.error == "the memory server refused the second entry"


@when("the loop's index is asked for")
def ask_index(ctx: Ctx) -> None:
    ctx.found = port.index_loop(ctx.executor, 2)


@then(
    "the memory server's index was called at the writing address with experiment run 1 and the loop"
)
def index_called(ctx: Ctx) -> None:
    assert ctx.indexed == [("http://dataset-memory:8080/mcp/tracker", 1, 2)]
    assert (ctx.found.episodes, ctx.found.rows, ctx.found.error) == (4, 31, "")


@then("an index that fails is said, with nothing added")
def index_failed(ctx: Ctx) -> None:
    found = port.index_loop(ctx.executor, 9)
    assert (found.episodes, found.rows) == (0, 0)
    assert "the connection was refused" in found.error


# --- Design note 165: the pairing on the stack's own replays -------------------------------------

AHEAD_WORK, PAIR_WORK = "ahead-trial-1-abc", "trial-3-xyz"


@given(
    parsers.parse(
        "Dev's survey tasks replayed ahead {replays:d} times with the start's configuration"
    )
)
def replayed_ahead(ctx: Ctx, replays: int) -> None:
    ctx.found = Ahead()
    assert play_ahead(
        ctx.found, ctx.executor, ctx.config, class_targets(ctx.learning), replays, AHEAD_WORK
    )


@when(parsers.parse("the pair of Dev's survey tasks is replayed {replays:d} times a side"))
def pair_replayed(ctx: Ctx, replays: int) -> None:
    ahead: Ahead = ctx.found
    ctx.found = replay_pair(
        ahead, ctx.executor, ctx.config, ctx.config, class_targets(ctx.learning), replays,
        PAIR_WORK,
    )  # fmt: skip


@then("the stack played the pair's work with one configuration")
def one_configuration(ctx: Ctx) -> None:
    changed, _ = ctx.found
    episodes = [v.episode for target in changed for v in target]
    assert episodes
    assert all(e.startswith(f"{PAIR_WORK}-c0-") for e in episodes)


@then(
    parsers.parse(
        "each arm holds {replays:d} replays of each task, the arm without the change from the "
        "replay ahead"
    )
)
def arms_hold(ctx: Ctx, replays: int) -> None:
    changed, unchanged = ctx.found
    for arm, work in ((changed, PAIR_WORK), (unchanged, AHEAD_WORK)):
        assert [[v.task for v in target] for target in arm] == [["0"] * replays, ["5"] * replays]
        assert all(v.episode.startswith(f"{work}-c0-") for target in arm for v in target)
    # A replay's seed is its number: the first replays of the arm ahead, in order.
    assert [[v.episode.split("-r")[-1].split("-")[0] for v in target] for target in unchanged] == [
        [str(n) for n in range(1, replays + 1)]
    ] * 2
