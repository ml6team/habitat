"""Step definitions for features/proof_run.feature (design note 145, part 1). Offline: the
reference workspace copied, control's fakes for the stack scenarios and the synthetic world for
the dry run. No model is called and no harness runs: the round's learner is scripted."""

import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import typer
import yaml
from habitat_core.comparison import comparison_run_name, fold_comparison
from habitat_core.episodes import EpisodeArchive, Usage
from habitat_core.events import (
    Actor,
    CandidateFrozen,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonClaimed,
    ComparisonLayerStarted,
    EpisodeCompleted,
    EpisodeStarted,
    ExperimentStarted,
    GateDecided,
    Log,
)
from habitat_core.jobs import Job, LabJob
from habitat_core.learning import ContextRequest, ContextResult, ProposedContext
from habitat_core.meter import meter_tag, tag_part
from habitat_core.registry import registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import lab_jobs
from habitat_control.lab_cli import run_comparison as cli_comparison
from habitat_control.shell.baselines import measure_condition
from habitat_control.shell.comparison import Learners, StackComparison, run_comparison
from habitat_control.shell.contexts import operator
from habitat_control.shell.frontier import episode_own_usd
from habitat_control.shell.gate import run_gate
from habitat_control.shell.meter import RunMeter
from habitat_control.shell.runner import Settings, ensure_run, meter_prices, run_episode
from habitat_control.shell.store import TrajectoryStore

from .fake_services import REGISTRY, settings_for
from .test_comparison_feature import (
    SEED,
    STUB,
    LockedFakes,
    StackComparisonCase,
    loaded_spec,
    payloads,
    write_calibration,
    write_lineage,
    write_spec,
)
from .test_meter_feature import Clock, Stream

scenarios("proof_run.feature")

NAME = "proof-check"
CALIBRATION = "proof-check"
BETTER = "Check the line's status before acting."
# The fakes' agent usage per episode: input, cached input and output tokens.
TOKENS = (90_000, 0, 10_000)
# What the scripted learner reports its reflection used: input and output tokens.
LEARNER_TOKENS = (4_000, 1_000)
# The local servers a workstation profile names and the harness bridge; nothing listens: the
# fakes play the episodes and the learner is scripted.
WORKSTATION = {
    "LLAMA_AGENT_BASE_URL": "http://stub:8081",
    "LLAMA_CUSTOMER_BASE_URL": "http://stub:8082",
    "LLAMA_Q9B_BASE_URL": "http://stub:8085",
    "LAB_RUNNER_BRIDGE_BASE_URL": "http://stub:8290",
}


def needs_write(task: str) -> bool:
    """The scripted grader's account of a task's gold: an even-numbered task's makes no write."""
    return not (task.isdigit() and int(task) % 2 == 0)


class WriteAwareFakes(LockedFakes):
    """The fakes, whose grader reports a gold state equal to the start for the tasks whose gold
    makes no write, as the grader's replay does (design note 145, B145.4)."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        answer = super().handle(request)
        if request.url.path != "/grade" or answer.status_code != 200:
            return answer
        session = self.sessions[json.loads(request.content)["session_id"]]
        graded = answer.json()
        if not needs_write(session["task_id"]):
            graded["gold"] = graded["initial"]
        return httpx.Response(200, json=graded)


def amend_spec(root: Path, name: str, **fields: Any) -> None:
    path = root / "constitution" / "experiments" / f"{name}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def declare_lab_runner(root: Path, profile: str, name: str) -> None:
    """A lab runner for `profile` in the copied workspace's models file, on the stub."""
    path = root / "models.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.setdefault("lab_runners", {})[profile] = {name: {"backend": "fake", "model": "stub-text"}}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.case = StackComparisonCase(tmp / "stack")
        self.name = NAME
        self.out = ""
        self.err = ""
        self.exit: int | None = None
        self.requests: list[ContextRequest] = []
        self.round_episodes = 0
        self.report = ""
        self.jobs: tuple[Job, ...] = ()
        self.meter: RunMeter | None = None
        self.archive: EpisodeArchive | None = None
        self.own_cost: float | None = -1.0

    @property
    def settings(self) -> Settings:
        return self.case.settings

    def on_profile(self, profile: str, environ: dict[str, str]) -> None:
        """The case's settings on `profile`, the workspace read again from its copy."""
        base = settings_for(self.case.root, self.case.data)
        self.case.settings = dataclasses.replace(base, profile=profile, environ=environ)

    def spec(self, profile: str, **fields: Any) -> None:
        write_calibration(self.case.root, CALIBRATION, block=5, cap=5, candidates=1)
        write_spec(
            self.case.root, self.name, layers=("prompt",), block=5, cap=5,
            calibration=CALIBRATION, profile=profile,
        )  # fmt: skip
        if fields:
            amend_spec(self.case.root, self.name, **fields)

    def log(self) -> Log:
        return self.case.log(comparison_run_name(self.name, SEED))

    def learner(self, request: ContextRequest, token: str) -> ContextResult:
        """A scripted context learner: two train episodes on the job API, then one child."""
        self.requests.append(request)
        headers = {"authorization": f"Bearer {token}"}
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for task in ("1", "2"):
                body = {
                    "department": "retail",
                    "task_id": task,
                    "context": request.active.model_dump(mode="json"),
                }
                answer = http.post("/jobs/episodes", json=body, headers=headers)
                assert answer.status_code == 200, answer.text
                self.round_episodes += 1
        return ContextResult(
            candidates=(
                ProposedContext(instructions=dict(request.active.instructions), parents=()),
                ProposedContext(
                    instructions={**request.active.instructions, "resolve": BETTER}, parents=(0,)
                ),
            ),
            best=1,
            episodes=2,
            usage=(
                Usage(
                    role=request.reflection.role, calls=1, input_tokens=LEARNER_TOKENS[0],
                    output_tokens=LEARNER_TOKENS[1],
                ),
            ),
        )  # fmt: skip

    def run(self) -> None:
        def unused(round_id: str) -> Any:
            raise AssertionError(f"no harness round in this spec ({round_id})")

        loaded = loaded_spec(self.settings, self.name)
        executor = StackComparison.open(
            self.settings, REGISTRY, loaded, SEED, client=self.case.fakes.client,
            learners=Learners(context=lambda _: self.learner, harness=unused),
        )  # fmt: skip
        self.report = run_comparison(self.settings, loaded, SEED, executor).report


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- The plan (B145.1, B145.2) -------------------------------------------------------------


@given(parsers.parse('a comparison spec on the "{profile}" profile naming the lab runner "{name}"'))
def spec_naming(ctx: Ctx, profile: str, name: str) -> None:
    ctx.on_profile(profile, {})
    ctx.spec(profile, lab_runner=name, cost_axis="tokens_priced_as_hosted")


@given(parsers.parse('a comparison spec on the "{profile}" profile without a cost axis'))
def spec_without_axis(ctx: Ctx, profile: str) -> None:
    ctx.on_profile(profile, WORKSTATION)
    ctx.spec(profile)


@given(parsers.parse('a comparison spec on the "{profile}" profile on the cost axis "{axis}"'))
def spec_on_axis(ctx: Ctx, profile: str, axis: str) -> None:
    ctx.on_profile(profile, WORKSTATION)
    ctx.spec(profile, cost_axis=axis)


@when("its plan is asked for")
def plan_asked(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    try:
        cli_comparison(
            ctx.settings, ctx.name, seed=None, report_only=False, plan_only=True,
            simulate=False, factorial=False,
        )  # fmt: skip
    except typer.Exit as stopped:
        ctx.exit = stopped.exit_code
    captured = capsys.readouterr()
    ctx.out, ctx.err = captured.out, captured.err


@then(parsers.parse('the plan is refused at "{path}" naming "{text}"'))
def plan_refused(ctx: Ctx, path: str, text: str) -> None:
    assert ctx.exit == 2, (ctx.exit, ctx.out, ctx.err)
    line = next((x for x in ctx.err.splitlines() if f"({path})" in x or f" {path}" in x), "")
    assert line, ctx.err
    assert text in line, line
    assert f"experiments/{ctx.name}.yaml" in line, line


@then("nothing was played or recorded")
def nothing_recorded(ctx: Ctx) -> None:
    assert ctx.case.fakes.rollouts == []
    assert not (ctx.case.data / comparison_run_name(ctx.name, SEED)).exists()
    assert "Registration digest" not in ctx.out


@then("the plan says the budgets are metered in hosted-equivalent euros and that nothing is paid")
def plan_says(ctx: Ctx) -> None:
    assert ctx.exit is None, (ctx.out, ctx.err)
    line = next((x for x in ctx.out.splitlines() if x.startswith("Cost axis:")), "")
    assert "tokens_priced_as_hosted" in line, ctx.out
    assert "hosted-equivalent euros" in line, line
    assert "nothing is paid" in line, line
    assert "Nothing was played or recorded." in ctx.out


@then(parsers.parse('the plan names "{text}"'))
def plan_names(ctx: Ctx, text: str) -> None:
    assert text in ctx.out, ctx.out


# --- The run on the fakes (B145.1, B145.2) -------------------------------------------------


def measured(ctx: Ctx) -> None:
    ctx.case.fakes.usage_behaviour = lambda resolve, department, task: TOKENS
    ctx.case.measured(size=5, block=5)


@given(
    parsers.parse(
        'a comparison on the fakes whose spec names the lab runner "{name}" the profile declares'
    )
)
def fakes_with_runner(ctx: Ctx, name: str) -> None:
    declare_lab_runner(ctx.case.root, "stub", name)
    ctx.on_profile("stub", STUB)
    measured(ctx)
    ctx.spec("stub", lab_runner=name)


@given("a comparison on the fakes whose spec names no lab runner")
def fakes_without_runner(ctx: Ctx) -> None:
    measured(ctx)
    ctx.spec("stub")


@given(
    parsers.parse(
        'a comparison on the fakes in "{department}" for "{agent}", who also holds the badge '
        'of "{other}"'
    )
)
def fakes_two_badges(ctx: Ctx, department: str, agent: str, other: str) -> None:
    badges = next(a.badges for a in ctx.settings.workspace.agents if a.id == agent)
    assert set(badges) == {department, other}
    write_lineage(ctx.case.root, size=5, block=5)
    path = ctx.case.root / "constitution" / "baseline-conditions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["baselines"][department]["agent"] = agent
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    ctx.case.adopt()
    found = measure_condition(
        ctx.settings, REGISTRY, department, budget_eur=5.0, client=ctx.case.fakes.client,
        sleep=lambda _: None,
    )  # fmt: skip
    assert found.coverage.covered
    ctx.spec("stub", agent=agent)


@then(parsers.parse('the round\'s train and selection tasks are all of "{department}"'))
def round_tasks_of(ctx: Ctx, department: str) -> None:
    (request,) = ctx.requests
    assert request.train
    assert request.validation
    assert {t.department for t in request.train} == {department}
    assert {t.department for t in request.validation} == {department}


@then(parsers.parse('the round\'s episodes were all played in "{department}"'))
def round_episodes_in(ctx: Ctx, department: str) -> None:
    starts = [s for s in payloads(ctx.log(), EpisodeStarted) if s.round == "cmp-s0-prompt"]
    assert len(starts) == 2
    assert {s.department for s in starts} == {department}


@given(
    parsers.parse('a comparison on the fakes on the "{profile}" profile on the cost axis "{axis}"')
)
def fakes_on_axis(ctx: Ctx, profile: str, axis: str) -> None:
    ctx.on_profile(profile, WORKSTATION)
    measured(ctx)
    ctx.spec(profile, cost_axis=axis)


@given(
    parsers.parse(
        'a comparison on the fakes on the "{profile}" profile on the cost axis "{axis}", its '
        'lab runner "{name}"'
    )
)
def fakes_on_axis_with_runner(ctx: Ctx, profile: str, axis: str, name: str) -> None:
    ctx.on_profile(profile, WORKSTATION)
    measured(ctx)
    ctx.spec(profile, cost_axis=axis, lab_runner=name)


@given("a comparison on the fakes whose grader says the gold of even-numbered tasks makes no write")
def fakes_with_split(ctx: Ctx) -> None:
    ctx.case.fakes = WriteAwareFakes()
    measured(ctx)
    ctx.spec("stub")


@when("the run optimises its prompt layer with a scripted learner")
def run_optimises(ctx: Ctx) -> None:
    ctx.run()


@then(parsers.parse('the round\'s learner was given the route "{route}"'))
def learner_route(ctx: Ctx, route: str) -> None:
    (request,) = ctx.requests
    assert request.reflection.role == route, request.reflection


def layer_start(ctx: Ctx) -> ComparisonLayerStarted:
    log = ctx.log()
    (started,) = payloads(log, ComparisonLayerStarted)
    at = next(e.seq for e in log if isinstance(e.payload, ComparisonLayerStarted))
    frozen = next(e.seq for e in log if isinstance(e.payload, CandidateFrozen))
    first = next((e.seq for e in log if e.payload.type == "EpisodeStarted"), frozen)
    # Before the layer's first learner call: before its round's first episode and its freeze.
    assert at < first <= frozen, (at, first, frozen)
    assert (started.layer, started.agent, started.department) == ("prompt", "gus", "retail")
    return started


@then(
    parsers.parse(
        'the run recorded the prompt layer\'s start with the lab runner "{name}" before its '
        "candidate was frozen"
    )
)
def started_with_runner(ctx: Ctx, name: str) -> None:
    started = layer_start(ctx)
    assert started.lab_runner == name
    assert started.model_dump(mode="json")["lab_runner"] == name


@then("the run recorded the prompt layer's start with no lab runner")
def started_without_runner(ctx: Ctx) -> None:
    started = layer_start(ctx)
    assert started.lab_runner is None
    assert "lab_runner" not in started.model_dump(mode="json")


@then("no episode's agent or customer was routed to a lab runner")
def nothing_else_on_runner(ctx: Ctx) -> None:
    fakes = ctx.case.fakes
    assert fakes.rollouts
    sent = json.dumps([fakes.rollouts, list(fakes.sessions.values())], default=str)
    assert "agent.gus.resolve" in sent
    assert "@scripted" not in sent


def hosted_usd(episodes: int) -> float:
    """The fakes' agent tokens at the price of the workstation's agent model's hosted
    equivalent, gemini-3.5-flash-lite in the reference price table: $0.33 and $2.75 a million."""
    uncached, _, output = TOKENS
    return round(episodes * (uncached * 0.33 + output * 2.75) / 1_000_000, 6)


def frozen_prompt(ctx: Ctx) -> CandidateFrozen:
    (frozen,) = payloads(ctx.log(), CandidateFrozen)
    assert ctx.round_episodes == 2
    assert frozen.candidate is not None
    return frozen


@then(
    "the prompt layer's spend on the meter is its episodes' and its learner's tokens at their "
    "hosted equivalents' prices"
)
def layer_spend(ctx: Ctx) -> None:
    frozen = frozen_prompt(ctx)
    # The learner ran on the profile's own reflect route, the agent's model: the same price.
    learner = round((LEARNER_TOKENS[0] * 0.33 + LEARNER_TOKENS[1] * 2.75) / 1_000_000, 6)
    assert learner > 0
    assert frozen.spend.usd == pytest.approx(hosted_usd(ctx.round_episodes) + learner)
    assert frozen.spend.by_family == {
        "episodes": pytest.approx(hosted_usd(ctx.round_episodes)),
        "learners": pytest.approx(learner),
    }
    assert frozen.spend.tokens == sum(LEARNER_TOKENS)
    assert frozen.spend.unpriced_tokens == 0


@then(
    "the prompt layer's spend on the meter is its episodes' tokens alone at the hosted "
    "equivalent's price"
)
def layer_spend_episodes_only(ctx: Ctx) -> None:
    frozen = frozen_prompt(ctx)
    assert frozen.spend.usd == pytest.approx(hosted_usd(ctx.round_episodes))
    assert set(frozen.spend.by_family) == {"episodes"}


@then("the layer records the lab runner's tokens as tokens without a price")
def runner_tokens_counted(ctx: Ctx) -> None:
    frozen = frozen_prompt(ctx)
    assert frozen.spend.unpriced_tokens == sum(LEARNER_TOKENS)
    assert frozen.spend.tokens == sum(LEARNER_TOKENS)


@then(
    parsers.parse(
        'the report says the change was written by the lab runner "{name}" and its tokens were '
        "not charged"
    )
)
def report_names_runner(ctx: Ctx, name: str) -> None:
    line = next(x for x in ctx.report.splitlines() if x.startswith("- prompt: candidate"))
    assert f"written by the lab runner {name}" in line, line
    assert f"{sum(LEARNER_TOKENS):,} tokens without a price, counted and not charged" in line
    assert "Cost axis `tokens_priced_as_hosted`" in ctx.report
    assert "Nothing was paid for them." in ctx.report


# --- The pairs and the report on the fakes (B145.4) ----------------------------------------


@then("each pair of the block says whether its task's gold makes a write")
def pairs_say(ctx: Ctx) -> None:
    (block,) = payloads(ctx.log(), ComparisonBlockPlayed)
    assert len(block.pairs) == 5
    for pair in block.pairs:
        assert pair.write_required is needs_write(pair.task_id), pair
    assert {p.write_required for p in block.pairs} == {True, False}


@then("the report gives both arms' pass rates on write-required tasks and on the others apart")
def report_split(ctx: Ctx) -> None:
    (block,) = payloads(ctx.log(), ComparisonBlockPlayed)
    writes = sum(1 for p in block.pairs if p.write_required)
    others = len(block.pairs) - writes
    section = ctx.report.split("## The claim\n", 1)[1].split("\n## ", 1)[0]
    line = next(x for x in section.splitlines() if "write-required tasks" in x)
    # Everyone passes on the fakes, on both arms.
    assert (
        f"write-required tasks: candidate {writes} of {writes} (100.0%), baseline condition "
        f"{writes} of {writes} (100.0%)"
    ) in line, line
    assert f"other tasks: candidate {others} of {others} (100.0%)" in line, line


@then("the report gives both arms' seconds and tokens per resolved task")
def report_per_resolved(ctx: Ctx) -> None:
    section = ctx.report.split("## The claim\n", 1)[1].split("\n## ", 1)[0]
    line = next(x for x in section.splitlines() if "per resolved task" in x)
    # The settings' clock is fixed; each episode used the fakes' agent tokens.
    tokens = f"{TOKENS[0] + TOKENS[2]:,} tokens (5 resolved of 5)"
    assert f"candidate 0.0 s and {tokens}" in line, line
    assert f"baseline condition 0.0 s and {tokens}" in line, line


@then(
    parsers.parse(
        "the run recorded the start of block {number:d} of {blocks:d}, its {tasks:d} tasks and "
        "the prompt layer, before the block's first episode"
    )
)
def block_start(ctx: Ctx, number: int, blocks: int, tasks: int) -> None:
    log = ctx.log()
    (started,) = payloads(log, ComparisonBlockStarted)
    assert (started.block + 1, started.blocks, started.tasks) == (number, blocks, tasks)
    assert started.layers == ("prompt",)
    at = next(e.seq for e in log if isinstance(e.payload, ComparisonBlockStarted))
    (block,) = payloads(log, ComparisonBlockPlayed)
    played = next(e.seq for e in log if isinstance(e.payload, ComparisonBlockPlayed))
    episodes = {p.candidate_episode for p in block.pairs}
    starts = [
        e.seq
        for e in log
        if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id in episodes
    ]
    assert len(starts) == tasks
    assert at < min(starts) <= max(starts) < played


@then("the block's spend on the meter is its episodes' tokens at the hosted equivalent's price")
def block_spend(ctx: Ctx) -> None:
    (block,) = payloads(ctx.log(), ComparisonBlockPlayed)
    assert len(block.pairs) == 5
    assert block.spend.usd == pytest.approx(hosted_usd(len(block.pairs)))


@then("no episode of the run carries a cost of its own")
def no_episode_cost(ctx: Ctx) -> None:
    log = ctx.log()
    done = payloads(log, EpisodeCompleted)
    assert done
    assert all(e.cost_usd is None for e in done)
    state = fold_comparison(log)
    pairs = [p for b in state.blocks for p in b.pairs]
    # A pair's costs are the episodes' own: none on both arms, never one priced and one not.
    assert all(p.candidate_usd is None and p.condition_usd is None for p in pairs)


# --- The gate after a comparison (B145.6, note 145 §9 step 6) ------------------------------


@when("the gate is asked for the agent's newest context candidate in the comparison's run")
def gate_asked(ctx: Ctx) -> None:
    run = comparison_run_name(ctx.name, SEED)
    # As `habitat gate --agent A --layer context --run RUN` picks it: the newest proposed.
    mine = [
        c.candidate
        for c in registry(ctx.log()).candidates
        if (c.agent, c.layer) == ("gus", "context")
    ]
    assert mine
    run_gate(
        ctx.settings, REGISTRY, agent="gus", candidate=mine[-1], run_id=run,
        approve=lambda _: False, person=operator(), client=ctx.case.fakes.client,
    )  # fmt: skip


@then("the gate decided between the frozen candidate and the frozen baseline's context")
def gate_arms(ctx: Ctx) -> None:
    state = fold_comparison(ctx.log())
    registration = state.registration
    assert registration is not None
    frozen = state.frozen["prompt"].candidate
    assert frozen is not None
    (decided,) = payloads(ctx.log(), GateDecided)
    assert (decided.agent, decided.layer) == ("gus", "context")
    assert decided.candidate == frozen.context
    assert decided.incumbent == registration.start.context


@then("its decision is recorded in the comparison's run")
def gate_in_run(ctx: Ctx) -> None:
    # The comparison's run is quarantined (note 025): nothing reached another run's log.
    runs = sorted(p.parent.name for p in ctx.case.data.glob("*/events.jsonl"))
    others = [r for r in runs if r != comparison_run_name(ctx.name, SEED)]
    for run in others:
        assert not payloads(ctx.case.log(run), GateDecided), run


# --- The seeds a spec declares (B145.6, default 6) -----------------------------------------

DRY_RUN = "comparison-dry-run"
PERSON = Actor(kind="human", id="tester")


def runs_of(ctx: Ctx, name: str) -> list[str]:
    return sorted(p.name for p in ctx.case.data.glob(f"*-{name}-comparison-s*"))


@given("a comparison spec on the synthetic world that declares the seeds 3, 4 and 5")
def declares_seeds(ctx: Ctx) -> None:
    ctx.name = DRY_RUN
    amend_spec(ctx.case.root, DRY_RUN, seeds=[3, 4, 5])


def simulate(ctx: Ctx, seed: int | None, capsys: pytest.CaptureFixture[str]) -> None:
    try:
        cli_comparison(
            ctx.settings, ctx.name, seed=seed, report_only=False, plan_only=False,
            simulate=True, factorial=False,
        )  # fmt: skip
    except typer.Exit as stopped:
        ctx.exit = stopped.exit_code
    captured = capsys.readouterr()
    ctx.out, ctx.err = captured.out, captured.err


@when("it is simulated without a seed")
def simulated_without_seed(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    simulate(ctx, None, capsys)


@when(parsers.parse("it is simulated with the seed {seed:d}"))
def simulated_with_seed(ctx: Ctx, seed: int, capsys: pytest.CaptureFixture[str]) -> None:
    simulate(ctx, seed, capsys)


@then(parsers.parse("the run of seed {seed:d} is registered and no other"))
def one_run(ctx: Ctx, seed: int) -> None:
    assert ctx.exit is None, ctx.err
    run = comparison_run_name(ctx.name, seed, simulated=True)
    assert runs_of(ctx, ctx.name) == [run]
    registration = fold_comparison(ctx.case.log(run)).registration
    assert registration is not None
    assert registration.seed == seed
    assert registration.spec["seeds"] == [3, 4, 5]


@then(parsers.parse('it is refused naming the seeds "{seeds}"'))
def seed_refused(ctx: Ctx, seeds: str) -> None:
    assert ctx.exit == 2, (ctx.out, ctx.err)
    assert seeds in ctx.err, ctx.err


@then("no run of the experiment exists")
def no_run(ctx: Ctx) -> None:
    assert runs_of(ctx, ctx.name) == []


@given(parsers.parse("the run of seed {seed:d} has claimed"))
def seed_claimed(ctx: Ctx, seed: int) -> None:
    store = ensure_run(ctx.settings, comparison_run_name(ctx.name, seed), seed)
    started = ExperimentStarted(
        experiment=ctx.name, arm="comparison", seed=seed, spec="sha256:spec", overrides={}
    )
    store.append(started, PERSON, datetime.now(UTC))
    store.append(ComparisonClaimed(claims=()), PERSON, datetime.now(UTC))


@when("the experiment is submitted")
def submitted(ctx: Ctx) -> None:
    settings = dataclasses.replace(ctx.settings, profile="fast")
    ctx.jobs = lab_jobs(settings, ctx.name, "comparison", workspace=str(ctx.case.root), direct=True)


@then(parsers.parse("one job is submitted, for seed {seed:d}"))
def one_job(ctx: Ctx, seed: int) -> None:
    (job,) = ctx.jobs
    assert isinstance(job.spec, LabJob)
    assert (job.spec.experiment, job.spec.seed, job.spec.arm) == (ctx.name, seed, "comparison")


# --- The report over the declared seeds (B145.6; the review's finding 3) -------------------


@given(parsers.parse("the runs of seeds {a:d} and {b:d} have finished on the synthetic world"))
def seeds_finished(ctx: Ctx, a: int, b: int, capsys: pytest.CaptureFixture[str]) -> None:
    for seed in (a, b):
        simulate(ctx, seed, capsys)
        assert ctx.exit is None, ctx.err
        state = fold_comparison(ctx.case.log(comparison_run_name(ctx.name, seed, simulated=True)))
        assert state.claimed is not None


@when("its report is asked for without a seed")
def report_without_seed(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    cli_comparison(
        ctx.settings, ctx.name, seed=None, report_only=True, plan_only=False, simulate=True,
        factorial=False,
    )  # fmt: skip
    ctx.out = capsys.readouterr().out


def graduated(ctx: Ctx, seed: int, layer: str) -> bool:
    state = fold_comparison(ctx.case.log(comparison_run_name(ctx.name, seed, simulated=True)))
    stop = state.stops.get(layer)
    claim = next(c for c in (state.claimed.claims if state.claimed else ()) if c.layer == layer)
    return stop is not None and stop.decision == "graduated" and claim.kind == "gain"


@then(
    parsers.parse(
        "the report's first line says how many of the {count:d} declared seeds graduated, per layer"
    )
)
def first_line_counts(ctx: Ctx, count: int) -> None:
    expected = "; ".join(
        f"{layer}: {sum(graduated(ctx, seed, layer) for seed in (4, 5))} of {count} graduated"
        for layer in ("model", "prompt")
    )
    assert ctx.out.splitlines()[0] == f"# {expected}", ctx.out.splitlines()[:3]


@then(parsers.parse("it gives one ending line per declared seed, seed {missing:d} as not run"))
def one_line_per_seed(ctx: Ctx, missing: int) -> None:
    lines = ctx.out.splitlines()
    assert f"- seed {missing}: not run." in lines
    for seed in (4, 5):
        run = comparison_run_name(ctx.name, seed, simulated=True)
        report = (ctx.case.data / run / "comparison" / "report.md").read_text("utf-8")
        ending_line = report.splitlines()[0].removeprefix("# ")
        assert f"- seed {seed}: {ending_line}" in lines, (seed, lines[:8])


@then(
    parsers.parse("it says the full report of seed {seed:d} follows and how to ask for another's")
)
def says_which_follows(ctx: Ctx, seed: int) -> None:
    lines = ctx.out.splitlines()
    at = next(i for i, x in enumerate(lines) if x.startswith(f"The full report of seed {seed}"))
    assert f"habitat experiment {ctx.name} --report --seed N" in lines[at], lines[at]
    run = comparison_run_name(ctx.name, seed, simulated=True)
    assert f"Layer comparison `{ctx.name}`, run `{run}`." in lines[at:], lines[at : at + 6]
    # The other finished seed's full report is not printed with it.
    other = comparison_run_name(ctx.name, 4, simulated=True)
    assert f"Layer comparison `{ctx.name}`, run `{other}`." not in lines


# --- A frontier episode's own cost on the cost axis (B145.1; the review's finding 4) -------

OWN_COST_RUN = "exp-own-cost-comparison-s0"


@given(
    parsers.parse(
        'an episode played on the "{profile}" profile on the cost axis, its agent calls on the '
        "usage stream"
    )
)
def episode_on_stream(ctx: Ctx, profile: str) -> None:
    ctx.on_profile(profile, WORKSTATION)
    settings = dataclasses.replace(ctx.settings, cost_axis="tokens_priced_as_hosted")
    ctx.case.fakes.usage_behaviour = lambda resolve, department, task: TOKENS
    finished = run_episode(
        settings, REGISTRY, department="retail", task_id="1", agent="gus", seed=0,
        run_id=OWN_COST_RUN, client=ctx.case.fakes.client, with_baselines=False,
    )  # fmt: skip
    stream = Stream(ctx.tmp / "usage" / "usage.jsonl", Clock())
    tag = meter_tag(tag_part(OWN_COST_RUN), "frontier", tag_part(finished.episode_id))
    for _ in range(2):  # the fakes' agent makes two calls an episode
        stream.emit(
            tag=tag, role="agent.gus.resolve", model="qwen3.5-35b-a3b",
            uncached=TOKENS[0] // 2, output=TOKENS[2] // 2,
        )  # fmt: skip
    run_dir = ctx.case.data / OWN_COST_RUN
    ctx.meter = RunMeter.open(run_dir, OWN_COST_RUN, stream.path, meter_prices(settings))
    assert not ctx.meter.partial
    archive = TrajectoryStore(run_dir / "trajectories").read(finished.trajectory)
    assert archive is not None
    ctx.archive = archive
    ctx.case.settings = settings


@when("the model frontier reads the episode's own cost from the run's meter")
def frontier_reads_cost(ctx: Ctx) -> None:
    assert ctx.meter is not None
    assert ctx.archive is not None
    ctx.own_cost = episode_own_usd(ctx.settings, ctx.meter, OWN_COST_RUN, ctx.archive)


@then("the episode's own cost is none, as its archive has it")
def own_cost_none(ctx: Ctx) -> None:
    assert ctx.archive is not None
    assert ctx.archive.cost_usd is None
    assert ctx.own_cost is None


@then("the meter counts the same calls at the hosted equivalent's price")
def meter_counts_hosted(ctx: Ctx) -> None:
    assert ctx.meter is not None
    assert ctx.archive is not None
    rows = ctx.meter.metered().select(
        account=tag_part(OWN_COST_RUN), episode=tag_part(ctx.archive.episode_id)
    )
    assert sum(r.answered for r in rows) == 2
    assert sum(r.totals.usd or 0.0 for r in rows) == pytest.approx(hosted_usd(1))


# --- The plan on a customer pool (B145.6; the review's finding 5) --------------------------


@given(
    parsers.parse(
        'a comparison on the fakes whose lineage and spec name the crossed pool "{a}" and '
        '"{b}", its condition measured'
    )
)
def pooled_measured(ctx: Ctx, a: str, b: str) -> None:
    pool = {"pool": [a, b], "mode": "crossed"}
    ctx.case.fakes.usage_behaviour = lambda resolve, department, task: TOKENS
    ctx.case.measured(size=5, block=5, customers=pool)
    ctx.spec("stub", customers=pool)


@then("the plan gives the registration digest and no refusal")
def plan_registers(ctx: Ctx) -> None:
    assert not [x for x in ctx.out.splitlines() if x.startswith("refused")], ctx.out
    assert ctx.exit is None, (ctx.out, ctx.err)
    assert "Registration digest if a run starts now: sha256:" in ctx.out, ctx.out
