"""Step definitions for features/baseline.feature (design note 119). Offline: the reference
workspace, the fake env, rollout and grader, the scheduler's log and the CLI; no model.

B119.10 and B119.16 run the comparison runner (design note 105) on the fakes, which reads a
condition through `require_condition`; its layer optimisers freeze their candidates at once
(`test_comparison_feature`'s helpers)."""

import dataclasses
import json
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.baseline import BaselineContent, behaviour_id, condition_index
from habitat_core.comparison import comparison_run_name, fold_comparison
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    BaselineVersionAdopted,
    ConditionFingerprinted,
    ConditionItemRecorded,
    EpisodeStarted,
    Log,
)
from habitat_core.jobs import (
    JobFinished,
    JobStarted,
    JobSubmitted,
    MeasureJob,
    argv,
    fold_jobs,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.traces import METER_HEADER
from pytest_bdd import given, parsers, scenario, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.shell import baselines, comparison, services
from habitat_control.shell.baselines import (
    ConditionMissingError,
    Measured,
    adopt,
    baselines_log,
    condition_tasks,
    lineage_of,
    measure_condition,
    pinned_version,
    require_condition,
)
from habitat_control.shell.comparison import LayerRequest, LayerResult
from habitat_control.shell.jobstore import job_store
from habitat_control.shell.runner import Settings
from habitat_control.shell.store import TrajectoryStore

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for
from .test_comparison_feature import (
    StackComparisonCase,
    frozen_option,
    write_calibration,
    write_spec,
)

FEATURE = "baseline.feature"
PERSON = Actor(kind="human", id="tester")
ORCHESTRATOR = Actor(kind="system", id="orchestrator")
STUB = {"FAKE_LLM_BASE_URL": "http://stub:8080"}
USD_PER_EUR = 1.10


def everyone_passes(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return "pass", False


def no_wait(seconds: float) -> None:
    pass


class Services(FakeServices):
    """The fakes, one request at a time: on a paced profile episodes run in parallel, and the
    fakes name sessions by counting them."""

    def __init__(self) -> None:
        super().__init__(behaviour=everyone_passes)
        self.lock = threading.Lock()

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            return super().handle(request)


class Stack:
    """One stack's workspace, data directory and fake services."""

    def __init__(self, tmp: Path, name: str) -> None:
        self.root = copy_reference(tmp / name)
        self.data = tmp / name / "runs"
        self.fakes = Services()
        self.settings: Settings = settings_for(self.root, self.data)
        self.budget = 5.0

    def lineage(self, size: int, block: int) -> None:
        """Retail's lineage with a held-out draw of `size` tasks from its evaluation split
        and no selection part, so a scenario plays few items."""
        path = self.root / "constitution" / "baseline-conditions.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["baselines"] = {
            "retail": {
                "department": "retail",
                "agent": "gus",
                "selection": False,
                "held_out": {"split": "evaluation"},
                "draw": {"seed": 7, "size": size, "block": block},
            }
        }
        path.write_text(yaml.safe_dump(data), encoding="utf-8")

    def adopt(self, name: str = "retail") -> None:
        adopt(self.settings, REGISTRY, name, "new_scan", actor=PERSON, client=self.fakes.client)

    def measure(self, eur: float = 5.0, **options: Any) -> Measured:
        return measure_condition(
            self.settings, REGISTRY, "retail", budget_eur=eur, client=self.fakes.client,
            sleep=no_wait, **options,
        )  # fmt: skip

    def log(self) -> Log:
        return baselines_log(self.settings)

    def items(self) -> list[ConditionItemRecorded]:
        return [e.payload for e in self.log() if isinstance(e.payload, ConditionItemRecorded)]

    def plays(self) -> Counter[tuple[str, int]]:
        """Every attempt the rollout was asked for, by task and seed (a repeat's seed)."""
        sessions = [self.fakes.sessions[body["session_id"]] for body in self.fakes.rollouts]
        return Counter((s["task_id"], s["seed"]) for s in sessions)

    def cli(self, monkeypatch: pytest.MonkeyPatch, *arguments: str) -> Any:
        monkeypatch.setenv("HABITAT_DATA_DIR", str(self.data))
        result = CliRunner().invoke(cli.app, ["baseline", *arguments])
        assert result.exit_code == 0, result.output
        return result


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.a = Stack(tmp, "a")
        self.b: Stack | None = None
        self.refusal: ConditionMissingError | None = None
        self.measured: list[Measured] = []
        self.failing: str | None = None
        self.joined: str = ""
        self.job: str = ""
        self.condition: str = ""
        # B119.10 and B119.16: a stack on the fakes the comparison runner plays on.
        self.comparison: StackComparisonCase | None = None
        # B130.11: the scans a scenario made, in order.
        self.scans: list[BaselineContent] = []
        self.plays_before = 0
        # Design note 134: what a submission did, and the versions before it.
        self.prepared: baselines.Prepared | None = None
        self.planned: BaselineVersionAdopted | None = None
        self.versions_before = 0


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def measure_args(stack: Stack, eur: float) -> tuple[str, ...]:
    return (
        "measure", "retail", "--budget", f"{eur:g}", "--workspace", str(stack.root),
        "--profile", stack.settings.profile, "--direct",
    )  # fmt: skip


# --- B119.2: no covering condition, no phase 2 ----------------------------------------------


@scenario(
    FEATURE, "B119.2 An experiment without a covering condition refuses phase 2 and spends nothing"
)
def test_no_condition_no_phase_2() -> None:
    pass


@given(parsers.parse('the baseline "{name}" at version 1 with no measured condition'))
def adopted_unmeasured(ctx: Ctx, name: str) -> None:
    ctx.a.adopt(name)
    assert pinned_version(ctx.a.log(), name).number == 1


@when("a comparison run on it starts phase 2")
def starts_phase_2(ctx: Ctx) -> None:
    try:
        require_condition(ctx.a.settings, REGISTRY, "retail", version=1, client=ctx.a.fakes.client)
    except ConditionMissingError as error:
        ctx.refusal = error


@then("it refuses naming the missing tasks, their episodes and their estimated cost")
def refuses_naming(ctx: Ctx) -> None:
    refusal = ctx.refusal
    assert refusal is not None, "phase 2 started without a covering condition"
    lock = json.loads((ctx.a.root / "constitution" / "splits.lock.json").read_text())
    retail = lock["departments"]["retail"]
    # The example lineage: retail's selection split and all 15 of its evaluation tasks.
    tasks = {*retail["validation"], *retail["evaluation"]}
    missing = refusal.coverage.missing
    assert {m.task_id for m in missing} == tasks
    assert len(missing) == 2 * len(tasks)
    text = str(refusal)
    assert all(f"retail/{task}" in text for task in tasks)
    assert f"{2 * len(tasks)} episodes" in text
    # No item recorded yet: the lineage's prior of 0.10 dollars an episode.
    assert refusal.coverage.estimated_usd == pytest.approx(0.10 * 2 * len(tasks))
    assert f"${0.10 * 2 * len(tasks):.2f}" in text


@then("nothing is played and no condition is created")
def nothing_played(ctx: Ctx) -> None:
    assert ctx.a.fakes.sessions == {}
    assert ctx.a.fakes.rollouts == []
    recorded = [
        e
        for e in ctx.a.log()
        if isinstance(e.payload, ConditionItemRecorded | ConditionFingerprinted)
    ]
    assert recorded == []
    assert not (ctx.a.data / "baseline-retail-v1").exists()


# --- B119.7: run twice, resumed or concurrently, no item twice ------------------------------


@scenario(FEATURE, "B119.7 A condition job run twice, resumed or concurrently plays no item twice")
def test_no_item_twice() -> None:
    pass


@given(parsers.parse('a condition job for version 1 of "{name}" on {tasks:d} tasks'))
def condition_job(ctx: Ctx, name: str, tasks: int) -> None:
    ctx.a.lineage(size=tasks, block=3)
    ctx.a.adopt(name)


@when(
    "it is run, interrupted after 4 items, run again, and run once more at the same time as "
    "another request"
)
def run_interrupted_again(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    stack = ctx.a
    first = stack.measure(stopping=lambda: len(stack.items()) >= 4)
    assert first.interrupted
    assert len(stack.items()) == 4
    # Run again, as the job a person's request queued: the orchestrator starts it.
    submitted = stack.cli(monkeypatch, *measure_args(stack, 5))
    jobs = fold_jobs(job_store(stack.data).read()).jobs
    assert len(jobs) == 1, submitted.output
    ctx.job = jobs[0].job.id
    job_store(stack.data).append(
        JobStarted(job=ctx.job, attempt=1, pid=4242, orchestrator="test"),
        ORCHESTRATOR,
        datetime.now(UTC),
    )
    playing, release = threading.Event(), threading.Event()
    behaviour = stack.fakes.behaviour

    def held(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        """The job's first episode waits until the other requests are made."""
        if not playing.is_set():
            playing.set()
            assert release.wait(10)
        return behaviour(resolve, department, task)

    stack.fakes.behaviour = held
    results: list[Measured] = []
    job = threading.Thread(target=lambda: results.append(stack.measure()))
    job.start()
    assert playing.wait(10), "the job never played"
    # Once more, at the same time: a run in the terminal and another request for the job.
    once_more = threading.Thread(target=lambda: results.append(stack.measure()))
    once_more.start()
    ctx.joined = stack.cli(monkeypatch, *measure_args(stack, 5)).output
    release.set()
    job.join(30)
    once_more.join(30)
    assert len(results) == 2
    ctx.measured = [first, *results]


@then(parsers.parse("each of the {count:d} items was played once"))
def played_once(ctx: Ctx, count: int) -> None:
    plays = ctx.a.plays()
    assert len(plays) == count
    assert set(plays.values()) == {1}
    keys = [(i.task_digest, i.repeat) for i in ctx.a.items()]
    assert len(keys) == count
    assert len(set(keys)) == count
    assert sum(m.played for m in ctx.measured) == count


@then("the concurrent request joined the running job")
def joined_job(ctx: Ctx) -> None:
    submissions = [
        e.payload for e in job_store(ctx.a.data).read() if isinstance(e.payload, JobSubmitted)
    ]
    assert len(submissions) == 1
    assert isinstance(submissions[0].job.spec, MeasureJob)
    assert ctx.job in ctx.joined
    assert "joined" in ctx.joined


# --- B119.9: infrastructure failures are retried, failed tasks never replayed ---------------


@scenario(
    FEATURE,
    "B119.9 An infrastructure failure is retried and never counted; a failed task is never "
    "replayed",
)
def test_infrastructure_and_failed_tasks() -> None:
    pass


@given("a condition job whose rollout fails twice for the infrastructure on one task")
def infrastructure_fails(ctx: Ctx) -> None:
    ctx.a.lineage(size=3, block=3)
    ctx.a.adopt()
    ctx.a.fakes.episode_statuses = [503, 503]


@given("a task the baseline fails")
def baseline_fails(ctx: Ctx) -> None:
    _, lineage = lineage_of(ctx.a.settings, "retail")
    _, needed = condition_tasks(ctx.a.settings, REGISTRY, lineage, client=ctx.a.fakes.client)
    failing = needed[-1].task_id
    ctx.failing = failing

    def fails_one(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        return ("fail" if task == failing else "pass"), False

    ctx.a.fakes.behaviour = fails_one


@when("the job finishes")
def job_finishes(ctx: Ctx) -> None:
    ctx.measured = [ctx.a.measure()]
    assert not ctx.measured[0].interrupted
    assert ctx.measured[0].coverage.covered


@then("the failed attempts are not items, the retried episode is")
def retried_is_item(ctx: Ctx) -> None:
    stack = ctx.a
    first = stack.fakes.sessions[stack.fakes.rollouts[0]["session_id"]]
    task, seed = first["task_id"], first["seed"]
    assert stack.plays()[(task, seed)] == 3
    items = stack.items()
    assert len(items) == 6
    retried = [i for i in items if i.task_id == task and i.repeat == seed]
    assert len(retried) == 1
    archive = TrajectoryStore(stack.data / retried[0].run / "trajectories").read(
        retried[0].trajectory
    )
    assert archive is not None
    assert archive.episode_id == retried[0].episode_id


@then("the failed task is not played again when the job runs again")
def failed_not_replayed(ctx: Ctx) -> None:
    stack = ctx.a
    before = len(stack.fakes.rollouts)
    again = stack.measure()
    assert again.played == 0
    assert len(stack.fakes.rollouts) == before
    failed = [i for i in stack.items() if i.task_id == ctx.failing]
    assert [i.outcome for i in failed] == ["fail", "fail"]
    assert sum(n for (task, _), n in stack.plays().items() if task == ctx.failing) == 2


# --- B119.14: exported with the workspace, reused elsewhere ---------------------------------


@scenario(
    FEATURE, "B119.14 A workspace exported with its conditions is reused elsewhere without playing"
)
def test_export_import() -> None:
    pass


@given("a measured condition in one stack's data")
def measured_condition(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    stack = ctx.a
    stack.lineage(size=3, block=3)
    stack.adopt()
    # A person's request queues the job; the orchestrator runs its command line.
    stack.cli(monkeypatch, *measure_args(stack, 5))
    (view,) = fold_jobs(job_store(stack.data).read()).jobs
    assert argv(view.job) == (
        "baseline", "measure", "retail", "--workspace", str(stack.root), "--profile", "local",
        "--direct", "--version", "1", "--budget", "5", "--terminal",
    )  # fmt: skip
    monkeypatch.setattr(services, "require", lambda *_: REGISTRY)
    monkeypatch.setattr(baselines, "_client", stack.fakes.client)
    monkeypatch.setenv("HABITAT_DATA_DIR", str(stack.data))
    ran = CliRunner().invoke(cli.app, list(argv(view.job)))
    assert ran.exit_code == 0, ran.output
    assert "the condition covers its tasks" in ran.output
    items = stack.items()
    assert len(items) == 6
    ctx.condition = items[0].condition


@when("the workspace is exported with its conditions and imported into another data directory")
def export_import(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = ctx.tmp / "export"
    ctx.a.cli(monkeypatch, "export", "--to", str(folder))
    ctx.b = Stack(ctx.tmp, "b")
    ctx.b.lineage(size=3, block=3)
    ctx.b.cli(monkeypatch, "import", "--from", str(folder))


@then("the condition's id, items and index are equal")
def equal_condition(ctx: Ctx) -> None:
    assert ctx.b is not None
    there = ctx.b
    condition = ctx.condition
    found = pinned_version(there.log(), "retail")
    assert found.behaviour_id == pinned_version(ctx.a.log(), "retail").behaviour_id
    assert there.items() == ctx.a.items()
    assert condition_index(there.log(), condition) == condition_index(ctx.a.log(), condition)
    for item in there.items():
        assert TrajectoryStore(there.data / item.run / "trajectories").read(item.trajectory)


@then("an experiment there reuses it without playing")
def reused_there(ctx: Ctx) -> None:
    assert ctx.b is not None
    found = require_condition(ctx.b.settings, REGISTRY, "retail", client=ctx.b.fakes.client)
    assert found.condition == ctx.condition
    assert found.coverage.covered
    assert found.coverage.items_reused == 6
    assert ctx.b.fakes.sessions == {}
    assert ctx.b.fakes.rollouts == []


# --- B119.15: the baseline's own account and budget ----------------------------------------


@scenario(FEATURE, "B119.15 A condition's spend is on the baseline's own account and budget")
def test_own_account() -> None:
    pass


@given(
    parsers.parse('a condition job for version 1 of "{name}" under its own cap of {eur:d} euros')
)
def condition_under_cap(ctx: Ctx, name: str, eur: int) -> None:
    # The stub's models are priced, so the condition's spend is in dollars.
    ctx.a.settings = dataclasses.replace(ctx.a.settings, profile="stub", environ=STUB)
    ctx.a.lineage(size=3, block=3)
    ctx.a.adopt(name)
    ctx.a.budget = eur


@when("it plays")
def it_plays(ctx: Ctx) -> None:
    ctx.measured = [ctx.a.measure(eur=ctx.a.budget)]


def _account(endpoint: dict[str, Any]) -> str:
    tag = endpoint["params"]["extra_headers"][METER_HEADER]
    return str(tag).split("/")[0]


@then(parsers.parse('every call is tagged with the account "{account}"'))
def tagged_account(ctx: Ctx, account: str) -> None:
    fakes = ctx.a.fakes
    assert len(fakes.rollouts) == 6
    agents = [_account(e) for body in fakes.rollouts for e in body["models"].values()]
    customers = [_account(s["customer_model"]) for s in fakes.sessions.values()]
    assert len(customers) == 6
    assert set(agents) | set(customers) == {account}
    assert {i.run for i in ctx.a.items()} == {account}


@then("its episodes are admitted against the baseline's cap only")
def admitted_against_cap(ctx: Ctx) -> None:
    measured = ctx.measured[0]
    meter = measured.meter
    assert meter is not None
    assert meter.account == measured.account
    assert [(c.name, round(c.cap, 6)) for c in meter.caps] == [
        ("baseline", round(ctx.a.budget * USD_PER_EUR, 6))
    ]
    items = ctx.a.items()
    assert set(meter.read().episodes) == {i.episode_id for i in items}
    # The spend is recorded once, against the condition.
    index = condition_index(ctx.a.log(), measured.condition)
    costs = [i.cost_usd for i in items]
    assert all(c is not None and c > 0 for c in costs)
    assert index.spend_usd == pytest.approx(sum(c for c in costs if c is not None))


# --- B119.10 and B119.16: experiments read the condition of their pinned version ------------

COMPARISON_SEED = 0
MONDAY, TUESDAY, PINNED = "comparison-monday", "comparison-tuesday", "comparison-pinned"


def comparison_case(ctx: Ctx) -> StackComparisonCase:
    if ctx.comparison is None:
        ctx.comparison = StackComparisonCase(ctx.tmp / "comparison")
    return ctx.comparison


def comparison_spec(case: StackComparisonCase, name: str) -> None:
    """A comparison of the model layer alone on one block of 5 held-out tasks."""
    write_calibration(case.root, "comparison-check-1", block=5, cap=5, candidates=1)
    write_spec(case.root, name, layers=("model",), block=5, cap=5, calibration="comparison-check-1")


def comparison_run(name: str) -> str:
    return comparison_run_name(name, COMPARISON_SEED)


def comparison_report(case: StackComparisonCase, name: str) -> str:
    path = case.data / comparison_run(name) / "comparison" / "report.md"
    return path.read_text(encoding="utf-8")


@scenario(FEATURE, "B119.10 Two experiments on different days read the same condition")
def test_two_experiments_one_condition() -> None:
    pass


@given(parsers.parse('a measured condition of version 1 of "{name}" on the stub profile'))
def measured_on_stub(ctx: Ctx, name: str) -> None:
    case = comparison_case(ctx)
    assert case.settings.profile == "stub"
    case.measured(size=5, block=5)
    assert len(case.items()) == 10
    assert pinned_version(baselines_log(case.settings), name).number == 1


@when("two experiments a day apart run on it")
def two_experiments(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    case = comparison_case(ctx)
    ctx.plays_before = len(case.fakes.rollouts)
    for day, name in enumerate((MONDAY, TUESDAY)):
        comparison_spec(case, name)
        later = datetime.now(UTC) + timedelta(days=day)
        monkeypatch.setattr(comparison, "_now", lambda later=later: later)
        result = case.run(name, {"model": frozen_option("lite-low")})
        assert result.report


@then("neither plays a condition episode")
def no_condition_episode(ctx: Ctx) -> None:
    case = comparison_case(ctx)
    assert len(case.items()) == 10, "a condition item was recorded again"
    measured = [e for e in case.log("baseline-retail-v1") if isinstance(e.payload, EpisodeStarted)]
    assert len(measured) == 10
    starts = [
        e
        for name in (MONDAY, TUESDAY)
        for e in case.log(comparison_run(name))
        if isinstance(e.payload, EpisodeStarted)
    ]
    # Every episode since the measurement is one of the two experiments' own.
    assert len(case.fakes.rollouts) - ctx.plays_before == len(starts) > 0


@then(
    "each report names the baseline, version 1, its content id, the fingerprint's changes, "
    "the waivers and the sentinel's drift estimate"
)
def reports_name_condition(ctx: Ctx) -> None:
    case = comparison_case(ctx)
    version = pinned_version(baselines_log(case.settings), "retail")
    for runs, name in enumerate((MONDAY, TUESDAY), start=1):
        report = comparison_report(case, name)
        assert "Baseline `retail`, version 1" in report, report
        assert version.content_id in report
        assert "Fingerprint: unchanged" in report
        assert "Waivers: none" in report
        sentinel = next(line for line in report.splitlines() if "Sentinel" in line)
        assert f"{8 * runs} replays from {runs} run" in sentinel, sentinel


@scenario(
    FEATURE, "B119.16 A run pinned to version 1 finishes on it while a person adopts version 2"
)
def test_pinned_version() -> None:
    pass


@given(parsers.parse('a comparison run pinned to version 1 of "{name}"'))
def pinned_run(ctx: Ctx, name: str) -> None:
    case = comparison_case(ctx)
    case.measured(size=5, block=5)
    comparison_spec(case, PINNED)
    assert pinned_version(baselines_log(case.settings), name).number == 1


@when("a person adopts version 2 while the run is going on")
def adopts_meanwhile(ctx: Ctx) -> None:
    case = comparison_case(ctx)
    freeze = frozen_option("lite-low")

    def optimise(request: LayerRequest) -> LayerResult:
        case.adopt()
        assert pinned_version(baselines_log(case.settings), "retail").number == 2
        return freeze(request)

    case.run(PINNED, {"model": optimise})


@then("the run finishes on version 1")
def finishes_on_1(ctx: Ctx) -> None:
    case = comparison_case(ctx)
    state = fold_comparison(case.log(comparison_run(PINNED)))
    registration = state.registration
    assert registration is not None
    assert registration.baseline.version == 1
    assert state.claimed is not None
    first = {
        i.episode_id
        for i in case.items()
        if i.repeat == 0 and i.version == 1 and i.condition == registration.baseline.condition
    }
    pairs = [p for block in state.blocks for p in block.pairs]
    assert pairs
    assert {p.condition_episode for p in pairs} <= first


@then("its report says that version 2 exists")
def report_says_newer(ctx: Ctx) -> None:
    report = comparison_report(comparison_case(ctx), PINNED)
    assert "Baseline `retail`, version 1" in report
    assert "version 2 of `retail` exists" in report, report


# --- B130.11: the code on the episode path in the scan (design note 130 §7) ----------------


@scenario(
    FEATURE,
    "B130.11 A scan records the code on the episode path, so a fix there is a new condition",
)
def test_scan_records_episode_code() -> None:
    pass


@given("the env runtime and the rollout report the digests of their code")
def reporting_code(ctx: Ctx) -> None:
    ctx.a.fakes.codes = {"env": "e" * 64, "rollout": "r" * 64}


@when("the workspace is scanned, and scanned again after the env runtime's code changed")
def scanned_twice(ctx: Ctx) -> None:
    ctx.scans = [baselines.current_content(ctx.a.settings, REGISTRY, ctx.a.fakes.client)]
    ctx.a.fakes.codes = {**ctx.a.fakes.codes, "env": "f" * 64}
    ctx.scans.append(baselines.current_content(ctx.a.settings, REGISTRY, ctx.a.fakes.client))


@then("the two scans' behaviour ids differ")
def behaviours_differ(ctx: Ctx) -> None:
    first, second = ctx.scans
    assert first.scan.episode_code
    assert second.scan.episode_code
    assert behaviour_id(first) != behaviour_id(second)


@then("a scan of services that report no code records none and keeps its content id")
def no_code(ctx: Ctx) -> None:
    ctx.a.fakes.codes = {}
    content = baselines.current_content(ctx.a.settings, REGISTRY, ctx.a.fakes.client)
    assert content.scan.episode_code is None
    assert "episode_code" not in content.scan.model_dump(mode="json")


@scenario(
    FEATURE,
    "B130.12 A scan records the agents' routes, so a change of their reasoning effort is a new "
    "condition",
)
def test_scan_records_agent_routes() -> None:
    pass


@when(
    parsers.parse(
        'the workspace is scanned, and scanned again after the agents\' route on "{profile}" '
        'reasons at "{effort}"'
    )
)
def scanned_around_a_route(ctx: Ctx, profile: str, effort: str) -> None:
    ctx.scans = [baselines.current_content(ctx.a.settings, REGISTRY, ctx.a.fakes.client)]
    path = ctx.a.root / "models.yaml"
    models = yaml.safe_load(path.read_text(encoding="utf-8"))
    route = models["profiles"][profile]["agent.*"]
    route["reasoning_effort"] = effort
    if effort == "none":
        route.pop("thinking_budget", None)
    else:
        route["thinking_budget"] = 512
    path.write_text(yaml.safe_dump(models, sort_keys=False), encoding="utf-8")
    ctx.a.settings = settings_for(ctx.a.root, ctx.a.data)
    ctx.scans.append(baselines.current_content(ctx.a.settings, REGISTRY, ctx.a.fakes.client))


# --- Design note 134: a baseline the first run generates ------------------------------------


def submit_experiment_baseline(ctx: Ctx, eur: float) -> baselines.Prepared:
    ctx.a.lineage(size=3, block=3)
    return baselines.experiment_baseline(
        ctx.a.settings, REGISTRY, "retail", budget_eur=eur, workspace=str(ctx.a.root),
        direct=True, cites=("experiment:layers-retail",), client=ctx.a.fakes.client,
    )  # fmt: skip


@scenario(
    FEATURE, "B134.3 An experiment's first submission generates the baseline and measures it first"
)
def test_first_submission_generates() -> None:
    pass


@scenario(
    FEATURE,
    "B134.4 A submission on an unchanged workspace with a complete condition records nothing",
)
def test_unchanged_records_nothing() -> None:
    pass


@scenario(FEATURE, "B134.5 A submission after a fix on the episode path generates the next version")
def test_fix_generates_next() -> None:
    pass


@scenario(FEATURE, "B134.6 Planning a submission records nothing")
def test_plan_records_nothing() -> None:
    pass


def ready(ctx: Ctx) -> baselines.Prepared:
    assert ctx.prepared is not None, "nothing was submitted"
    return ctx.prepared


@given(parsers.parse('no version of "{name}" yet'))
def no_version(ctx: Ctx, name: str) -> None:
    assert not [e for e in ctx.a.log() if isinstance(e.payload, BaselineVersionAdopted)]


@given(
    parsers.parse(
        'an experiment naming "{name}" with a budget of {eur:d} euros was submitted and its '
        "condition measured"
    )
)
def submitted_and_measured(ctx: Ctx, name: str, eur: int) -> None:
    ctx.prepared = submit_experiment_baseline(ctx, eur)
    assert ctx.a.measure(eur).coverage.covered
    finish_measure_jobs(ctx)


def finish_measure_jobs(ctx: Ctx) -> None:
    """The orchestrator records the measure job run; measured here, it only finishes it."""
    store = job_store(ctx.a.data)
    for view in fold_jobs(store.read()).jobs:
        if isinstance(view.job.spec, MeasureJob) and view.status == "queued":
            started = JobStarted(job=view.job.id, attempt=1, pid=4242, orchestrator="test")
            store.append(started, ORCHESTRATOR, datetime.now(UTC))
            finished = JobFinished(job=view.job.id, attempt=1, outcome="succeeded", exit_code=0)
            store.append(finished, ORCHESTRATOR, datetime.now(UTC))


@when(parsers.parse('an experiment naming "{name}" with a budget of {eur:d} euros is submitted'))
def experiment_submitted(ctx: Ctx, name: str, eur: int) -> None:
    ctx.versions_before = len(
        [e for e in ctx.a.log() if isinstance(e.payload, BaselineVersionAdopted)]
    )
    ctx.prepared = submit_experiment_baseline(ctx, eur)


@when("the env runtime's code changes and the experiment is submitted again")
def code_changes(ctx: Ctx) -> None:
    ctx.a.fakes.codes = {**ctx.a.fakes.codes, "env": "f" * 64}
    ctx.prepared = submit_experiment_baseline(ctx, 5)


@then(
    parsers.parse(
        'version {version:d} of "{name}" is recorded by the system as a generated new scan'
    )
)
def generated_version(ctx: Ctx, version: int, name: str) -> None:
    adopted = [e for e in ctx.a.log() if isinstance(e.payload, BaselineVersionAdopted)]
    last = adopted[-1]
    assert isinstance(last.payload, BaselineVersionAdopted)
    assert last.payload.version == version
    assert last.payload.reason == "new_scan"
    assert last.payload.source == "generated"
    assert last.actor.kind == "system"
    assert "experiment:layers-retail" in last.payload.cites
    assert ready(ctx).generated == last.payload


@then(
    parsers.parse(
        'version {version:d} of "{name}" is recorded by the system as a generated new scan '
        "naming its parent and its diff"
    )
)
def generated_next(ctx: Ctx, version: int, name: str) -> None:
    generated_version(ctx, version, name)
    generated = ready(ctx).generated
    assert generated is not None
    assert generated.parent == version - 1
    assert any("episode_code" in field for field in generated.diff)


@then(parsers.parse("a measure job for its condition is submitted with a budget of {eur:d} euros"))
def measure_submitted(ctx: Ctx, eur: int) -> None:
    submitted = ready(ctx).measure
    assert submitted is not None
    assert not submitted.joined
    spec = submitted.job.spec
    assert isinstance(spec, MeasureJob)
    assert spec.budget_eur == eur
    assert spec.version == pinned_version(ctx.a.log(), "retail").number
    assert ready(ctx).missing > 0


@then("no version is recorded and no measure job is submitted")
def nothing_recorded(ctx: Ctx) -> None:
    adopted = [e for e in ctx.a.log() if isinstance(e.payload, BaselineVersionAdopted)]
    assert len(adopted) == ctx.versions_before
    assert ready(ctx).generated is None
    assert ready(ctx).measure is None
    assert ready(ctx).missing == 0


@when("the experiment's baseline is planned")
def planned(ctx: Ctx) -> None:
    ctx.a.lineage(size=3, block=3)
    ctx.planned = baselines.generate(
        ctx.a.settings, REGISTRY, "retail", record=False, client=ctx.a.fakes.client
    )


@then("it names version 1 as what a submission would generate")
def names_version_1(ctx: Ctx) -> None:
    assert ctx.planned is not None
    assert ctx.planned.version == 1
    assert ctx.planned.source == "generated"


@then("no version is recorded")
def no_version_recorded(ctx: Ctx) -> None:
    assert not [e for e in ctx.a.log() if isinstance(e.payload, BaselineVersionAdopted)]


# --- Design note 137: a lineage measured as a panel --------------------------------------------


@scenario(
    FEATURE,
    "B137.9 and B137.4 A lineage measured as a panel plays its panel's items and learns nothing",
)
def test_panel_lineage() -> None:
    """B137.9, B137.4."""


@given(
    parsers.parse(
        'the lineage "{name}" measured as a panel of {repeats:d} repeats on tasks "{a}" and '
        '"{b}" only'
    )
)
def panel_lineage(ctx: Ctx, name: str, repeats: int, a: str, b: str) -> None:
    stack = ctx.a
    path = stack.root / "constitution" / "baseline-conditions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    validation = baselines.split_lock(stack.settings)
    assert validation is not None
    tasks = validation.departments["retail"].validation
    data["baselines"] = {
        name: {
            "department": "retail", "agent": "gus", "held_out": {"split": "evaluation"},
            "draw": {"seed": 7, "size": 3, "block": 3},
            "panel": {"repeats": repeats, "exclude": [t for t in tasks if t not in (a, b)]},
        }
    }  # fmt: skip
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@when("version 1 is adopted and its condition is measured")
def adopted_and_measured(ctx: Ctx) -> None:
    ctx.a.adopt()
    ctx.measured = [ctx.a.measure(eur=5.0)]


@then(
    parsers.parse('tasks "{a}" and "{b}" were each played at seeds 0 and 1, once, and nothing else')
)
def panel_played(ctx: Ctx, a: str, b: str) -> None:
    assert ctx.a.plays() == Counter({(a, 0): 1, (a, 1): 1, (b, 0): 1, (b, 1): 1})


@then("the condition's run records episodes and seed artefacts only, nothing a learner made")
def nothing_learned(ctx: Ctx) -> None:
    run = ctx.a.data / "baseline-retail-v1" / "events.jsonl"
    found = load(run.read_text(encoding="utf-8"))
    assert isinstance(found, Loaded)
    kinds = {e.payload.type for e in found.log}
    assert kinds <= {
        "RunStarted", "TaskQueued", "EpisodeStarted", "EpisodeGraded", "EpisodeCompleted",
        "PersonRequested", "ArtefactRegistered", "ArtefactPromoted",
    }, kinds  # fmt: skip
    promoted = [e.payload for e in found.log if isinstance(e.payload, ArtefactPromoted)]
    assert all(p.reason == "seed" for p in promoted), promoted
