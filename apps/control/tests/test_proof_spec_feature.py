"""Step definitions for features/proof_spec.feature (design note 145, part 1, B145.6): the
reference workspace's proposed spec for the proof run, its hosted fallback and the profiles of
its ladder's rungs. Offline: the synthetic world, control's fakes and the files themselves."""

import dataclasses
from pathlib import Path
from typing import Any

import httpx
import pytest
import typer
import yaml
from habitat_core.calibration_ladder import LadderSpec, load_ladder_spec
from habitat_core.comparison import (
    Calibration,
    ComparisonState,
    comparison_run_name,
    ending,
    fold_comparison,
    load_calibration,
)
from habitat_core.events import (
    CandidateFrozen,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonLayerStarted,
    ComparisonRegistered,
    ExperimentStarted,
    Log,
    RunStarted,
)
from habitat_core.serving import ServingPlan, server_problems, serving_plan
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import run_comparison as cli_comparison
from habitat_control.shell.comparison import (
    ComparisonRefusedError,
    LoadedComparison,
    StackComparison,
    comparison_plan,
    load_comparison,
    profile_refusals,
    run_comparison,
    spec_path,
)
from habitat_control.shell.runner import Settings, event_store

from .fake_services import REFERENCE, REGISTRY, FakeServices, copy_reference, settings_for
from .test_comparison_feature import payloads

scenarios("proof_spec.feature")

PROOF = "proof-telco-context"
HOSTED = "proof-telco-context-hosted"
SEED = 0
# The lines note 145's implementation proposes for constitution/baseline-conditions.yaml,
# which a person adds: the tests add them to a copy of the workspace.
LINEAGE: dict[str, Any] = {
    "department": "telecom",
    "agent": "kai",
    "selection": True,
    "held_out": {"pool": "telecom-full"},
    "draw": {"seed": 20261116, "size": 200, "block": 10},
    "episode_usd": 0.07,
}
POOL_TASKS = 300


class PoolFakes(FakeServices):
    """The fakes, whose env runtime lists a pool of the Telco beyond its catalogue."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/departments/telecom/pools/full":
            tasks = [{"id": f"pool-{i:04d}", "case_type": "mms_issue"} for i in range(POOL_TASKS)]
            return httpx.Response(200, json={"tasks": tasks})
        return super().handle(request)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = PoolFakes()
        self.name = PROOF
        self.out = ""
        self.err = ""
        self.exit: int | None = None
        self.refusal = ""
        self.lines: tuple[str, ...] = ()

    def settings(self, profile: str | None = None) -> Settings:
        base = settings_for(self.root, self.data)
        return dataclasses.replace(base, profile=profile or self.raw()["profile"], environ={})

    def raw(self) -> dict[str, Any]:
        path = self.root / "constitution" / "experiments" / f"{self.name}.yaml"
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def loaded(self, name: str | None = None) -> LoadedComparison:
        settings = self.settings()
        found = load_comparison(
            spec_path(settings, name or self.name), name or self.name,
            models=settings.workspace.models, profile=None,
        )  # fmt: skip
        assert isinstance(found, LoadedComparison), found
        return found

    def run_id(self) -> str:
        return comparison_run_name(self.name, SEED, simulated=True)

    def log(self) -> Log:
        return event_store(self.settings(), self.run_id()).read()

    def state(self) -> ComparisonState:
        return fold_comparison(self.log())


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('the reference workspace\'s proposed spec "{name}"'))
def proposed(ctx: Ctx, name: str) -> None:
    ctx.name = name
    head = (REFERENCE / "constitution" / "experiments" / f"{name}.yaml").read_text("utf-8")
    assert head.startswith("# Proposed by the note 145 build, 16 Nov 2026: not adopted.")


@given(parsers.parse('the reference workspace\'s proposed spec "{name}", its ladder aside'))
def proposed_without_ladder(ctx: Ctx, name: str) -> None:
    proposed(ctx, name)
    path = ctx.root / "constitution" / "experiments" / f"{name}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    del data["ladder"]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


# --- The dry run ---------------------------------------------------------------------------


@when("it is simulated on the command line")
def simulated(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    arguments = ["experiment", ctx.name, "--workspace", str(ctx.root), "--simulate"]
    ran = CliRunner().invoke(cli.app, arguments)
    assert ran.exit_code == 0, ran.output
    ctx.out = ran.output


@then("its run registered on the one-candidate calibration before anything else")
def registered_first(ctx: Ctx) -> None:
    log = ctx.log()
    assert isinstance(log[0].payload, RunStarted)
    assert isinstance(log[1].payload, ExperimentStarted)
    assert isinstance(log[2].payload, ComparisonRegistered), log[2].payload.type
    registration = ctx.state().registration
    assert registration is not None
    rule = registration.rule
    assert (rule.calibration, rule.block, rule.cap, rule.futility) == (
        "comparison-proof",
        10,
        200,
        0.1,
    )
    assert rule.family == ("prompt",)
    assert [r.layer for r in registration.layers] == ["prompt"]
    assert registration.draw.pool == "telecom-full"
    assert registration.spec["seeds"] == [0, 1, 2]


@then(
    parsers.parse(
        'it recorded the prompt layer\'s start with the lab runner "{name}" and froze one '
        "prompt candidate"
    )
)
def one_candidate(ctx: Ctx, name: str) -> None:
    log = ctx.log()
    (started,) = payloads(log, ComparisonLayerStarted)
    assert (started.layer, started.agent, started.department) == ("prompt", "kai", "telecom")
    assert started.lab_runner == name
    (frozen,) = payloads(log, CandidateFrozen)
    assert frozen.layer == "prompt"
    assert frozen.candidate is not None
    at = next(e.seq for e in log if isinstance(e.payload, ComparisonLayerStarted))
    assert at < next(e.seq for e in log if isinstance(e.payload, CandidateFrozen))
    # The harness lab runner's reflection is counted in tokens and charged nothing.
    assert frozen.spend.unpriced_tokens > 0
    assert set(frozen.spend.by_family) == {"episodes"}


@then("every block it played held 10 tasks and was started before it was played")
def blocks_played(ctx: Ctx) -> None:
    log = ctx.log()
    played = payloads(log, ComparisonBlockPlayed)
    started = payloads(log, ComparisonBlockStarted)
    assert played
    assert [b.block for b in started] == [b.block for b in played]
    assert [b.block for b in played] == list(range(len(played)))
    for block, begun in zip(played, started, strict=True):
        assert len(block.pairs) == 10
        assert (begun.blocks, begun.tasks, begun.layers) == (20, 10, ("prompt",))
    seqs = {e.payload.type: [] for e in log}  # type: ignore[var-annotated]
    for envelope in log:
        seqs[envelope.payload.type].append(envelope.seq)
    for begun, done in zip(
        seqs["ComparisonBlockStarted"], seqs["ComparisonBlockPlayed"], strict=True
    ):
        assert begun < done


@then("it ended graduated, stopped for futility or inconclusive at the cap")
def one_of_three(ctx: Ctx) -> None:
    state = ctx.state()
    stop = state.stops["prompt"]
    assert stop.decision in ("graduated", "futile", "inconclusive")
    assert stop.tasks == 10 * len(state.blocks)
    assert state.claimed is not None
    (claim,) = state.claimed.claims
    assert claim.decision == stop.decision


@then("the report's first line says how it ended")
def first_line(ctx: Ctx) -> None:
    state = ctx.state()
    report = (ctx.data / ctx.run_id() / "comparison" / "report.md").read_text("utf-8")
    found = ending(state, "prompt")
    assert found.word in ("Graduated", "No better", "Not settled")
    assert report.splitlines()[0] == f"# {found.word}: {found.text}"
    assert report.splitlines()[0] in ctx.out


@then("the report gives the write-required split, and its euros as hosted-equivalent")
def report_companions(ctx: Ctx) -> None:
    report = (ctx.data / ctx.run_id() / "comparison" / "report.md").read_text("utf-8")
    section = report.split("## The claim\n", 1)[1].split("\n## ", 1)[0]
    line = next(x for x in section.splitlines() if "write-required tasks" in x)
    assert "write-required tasks: candidate " in line, line
    assert "other tasks: candidate " in line, line
    pairs = [p for b in ctx.state().blocks for p in b.pairs]
    assert {p.write_required for p in pairs} == {True, False}
    # The synthetic world records no episode: its seconds and tokens are not guessed.
    assert "per resolved task: not known" in section
    assert "Synthetic world: never for the post." in report
    assert "Cost axis `tokens_priced_as_hosted`" in report
    assert "written by the lab runner claude-code" in report


# --- The spec itself -----------------------------------------------------------------------


@then(
    parsers.parse(
        'it compares the prompt layer alone for "{agent}" in "{department}" on the pool "{pool}"'
    )
)
def the_question(ctx: Ctx, agent: str, department: str, pool: str) -> None:
    spec = ctx.loaded().spec
    assert spec.layers.chosen() == ("prompt",)
    assert (spec.agent, spec.department, spec.held_out.pool) == (agent, department, pool)
    assert spec.held_out.split is None


@then(
    parsers.parse(
        'it names the lab runner "{runner}", the cost axis "{axis}", the seeds 0, 1 and 2 and '
        'the ladder "{ladder}"'
    )
)
def the_names(ctx: Ctx, runner: str, axis: str, ladder: str) -> None:
    spec = ctx.loaded().spec
    assert (spec.lab_runner, spec.cost_axis, spec.seeds, spec.ladder) == (
        runner,
        axis,
        (0, 1, 2),
        ladder,
    )


@then(
    parsers.parse(
        'its calibration "{name}" is for blocks of {block:d}, a cap of {cap:d}, futility '
        "{futility:g} and {candidates:d} candidate"
    )
)
def the_calibration(
    ctx: Ctx, name: str, block: int, cap: int, futility: float, candidates: int
) -> None:
    spec = ctx.loaded().spec
    assert spec.calibration == name
    stats = spec.statistics
    assert (stats.block, stats.cap, stats.futility) == (block, cap, futility)
    path = REFERENCE / "constitution" / f"{name}.yaml"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Proposed by the note 145 build, 16 Nov 2026: not adopted.")
    found = load_calibration(yaml.safe_load(text), path.name)
    assert isinstance(found, Calibration), found
    assert (found.block, found.cap, found.futility, found.candidates) == (
        block,
        cap,
        futility,
        candidates,
    )
    # The standard design's rule for one candidate: its threshold, and the false graduation
    # the script measured, at most 2.5%.
    standard = yaml.safe_load((REFERENCE / "constitution" / "comparison.yaml").read_text("utf-8"))
    assert found.threshold == standard["threshold"]
    assert found.false_graduation + 2 * found.error <= 0.025


@then("every rung of its ladder is a profile that accepts it")
def rungs_accept(ctx: Ctx) -> None:
    loaded = ctx.loaded()
    assert loaded.spec.ladder is not None
    path = REFERENCE / "constitution" / "experiments" / f"{loaded.spec.ladder}.yaml"
    workspace = ctx.settings().workspace
    ladder = load_ladder_spec(
        yaml.safe_load(path.read_text("utf-8")), path.name, profiles=workspace.models.profiles
    )
    assert isinstance(ladder, LadderSpec), ladder
    assert (ladder.agent, ladder.department) == (loaded.spec.agent, loaded.spec.department)
    assert ladder.rungs == ("workstation_fast", "workstation_9b", "workstation_35b")
    assert ladder.seeds == (0, 1)
    assert loaded.spec.profile == ladder.rungs[0]
    for rung in ladder.rungs:
        assert profile_refusals(workspace, loaded, rung) == (), rung


# --- The lineage ---------------------------------------------------------------------------


@given("the proposed lineage added to the copy's baseline conditions")
def lineage_added(ctx: Ctx) -> None:
    path = ctx.root / "constitution" / "baseline-conditions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "telecom" not in data["baselines"]
    data["baselines"]["telecom"] = LINEAGE
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@when("its plan is asked for on the command line")
def plan_asked(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    try:
        cli_comparison(
            ctx.settings(), ctx.name, seed=None, report_only=False, plan_only=True,
            simulate=False, factorial=False,
        )  # fmt: skip
    except typer.Exit as stopped:
        ctx.exit = stopped.exit_code
    captured = capsys.readouterr()
    ctx.out, ctx.err = captured.out, captured.err


@then(parsers.parse('the plan is refused naming the baseline "{name}" and the file "{file}"'))
def plan_refused(ctx: Ctx, name: str, file: str) -> None:
    assert ctx.exit == 2, (ctx.out, ctx.err)
    line = next(x for x in ctx.out.splitlines() if x.startswith("refused:"))
    assert f"baseline `{name}`" in line, line
    assert f"no baseline {name!r} in {file}" in line, line
    assert "Registration digest" not in ctx.out
    assert not ctx.data.exists()


@when("it is run on the fakes")
def run_on_fakes(ctx: Ctx) -> None:
    settings, loaded = ctx.settings(), ctx.loaded()
    executor = StackComparison.open(settings, REGISTRY, loaded, SEED, client=ctx.fakes.client)
    try:
        run_comparison(settings, loaded, SEED, executor)
    except ComparisonRefusedError as refused:
        ctx.refusal = str(refused)


@then(parsers.parse('the run is refused naming the baseline "{name}" and the file "{file}"'))
def run_refused(ctx: Ctx, name: str, file: str) -> None:
    assert f"no baseline {name!r} in {file}" in ctx.refusal, ctx.refusal


@then("nothing was played")
def nothing_played(ctx: Ctx) -> None:
    assert ctx.fakes.rollouts == []
    assert ctx.fakes.sessions == {}
    log = event_store(ctx.settings(), comparison_run_name(ctx.name, SEED)).read()
    assert not payloads(log, ComparisonRegistered)


@when("its plan is resolved with an env runtime that lists the pool")
def plan_with_runtime(ctx: Ctx) -> None:
    ctx.lines = comparison_plan(
        ctx.settings(), ctx.loaded(), SEED, simulated=False, services=REGISTRY,
        client=ctx.fakes.client,
    )  # fmt: skip


@then(parsers.parse('the plan draws {blocks:d} blocks of {block:d} from "{pool}"'))
def plan_draws(ctx: Ctx, blocks: int, block: int, pool: str) -> None:
    line = next(x for x in ctx.lines if x.startswith("Held-out draw"))
    assert f"from `{pool}`: {blocks} blocks of {block}" in line, line
    assert not [x for x in ctx.lines if x.startswith("refused")], ctx.lines


@then(
    parsers.parse(
        "it says the condition will need {tasks:d} tasks and {episodes:d} episodes before a "
        "run can register"
    )
)
def plan_condition(ctx: Ctx, tasks: int, episodes: int) -> None:
    text = "\n".join(ctx.lines)
    assert "Baseline `telecom`: no version adopted yet" in text, text
    assert "habitat baseline adopt telecom --reason new_scan" in text
    # The draw's 200 held-out tasks and the Telco's 15 selection tasks, two repeats each, at
    # the lineage's prior of $0.07 an episode.
    assert f"it will need {tasks} tasks, {episodes} episodes, estimated $30.10" in text, text
    assert "the run refuses phase 2 until it covers them" in text
    assert "Cost axis: tokens_priced_as_hosted" in text
    assert ctx.lines[-1] == "Nothing was played or recorded."
    assert ctx.fakes.rollouts == []


@then(parsers.parse('the plan says the pool "{pool}" is listed by the env runtime'))
def plan_needs_runtime(ctx: Ctx, pool: str) -> None:
    assert ctx.exit is None, (ctx.out, ctx.err)
    assert f"the pool {pool!r} is listed by the env runtime: start it" in ctx.out, ctx.out


# --- The hosted fallback -------------------------------------------------------------------


@then(
    parsers.parse(
        'it is accepted on the "{profile}" profile with no lab runner, no cost axis and no ladder'
    )
)
def hosted_accepted(ctx: Ctx, profile: str) -> None:
    loaded = ctx.loaded()
    spec = loaded.spec
    assert spec.profile == profile
    assert (spec.lab_runner, spec.cost_axis, spec.ladder) == (None, None, None)
    assert profile_refusals(ctx.settings().workspace, loaded, profile) == ()


@then("it asks the same question as the workstation's spec with the same statistics and budgets")
def hosted_same_question(ctx: Ctx) -> None:
    hosted, owned = ctx.loaded().spec, ctx.loaded(PROOF).spec
    for name in (
        "agent", "department", "baseline", "held_out", "budget", "layers", "statistics",
        "calibration", "seeds",
    ):  # fmt: skip
        assert getattr(hosted, name) == getattr(owned, name), name


# --- The rungs' profiles -------------------------------------------------------------------


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    assert isinstance(load_workspace(REFERENCE), Workspace)


def reference_workspace() -> Workspace:
    found = load_workspace(REFERENCE)
    assert isinstance(found, Workspace), found
    return found


@then(
    parsers.parse('the profiles "{a}" and "{b}" route every role but the agent\'s as "{base}" does')
)
def same_but_agent(a: str, b: str, base: str) -> None:
    profiles = reference_workspace().models.profiles
    for name in (a, b):
        assert set(profiles[name]) == set(profiles[base])
        for pattern, route in profiles[base].items():
            if pattern != "agent.*":
                assert profiles[name][pattern] == route, (name, pattern)
        assert profiles[name]["agent.*"] != profiles[base]["agent.*"]
        assert profiles[name]["agent.*"].family == profiles[base]["agent.*"].family


@then(
    parsers.parse('their agents run on "{a}" and "{b}" from the workstation\'s llama.cpp servers')
)
def agents_run_on(a: str, b: str) -> None:
    models = reference_workspace().models
    for profile, model in (("workstation_9b", a), ("workstation_35b", b)):
        route = models.profiles[profile]["agent.*"]
        assert route.model == model
        assert not models.vllm_backend(route.backend)
        assert models.backends[route.backend].server is not None
        # Priced as a hosted model on the cost axis (prices.yaml, note 123 §4).
        prices = reference_workspace().prices
        assert prices is not None
        assert prices.hosted_equivalents[model] in prices.models


@then(
    parsers.parse('each has a serving plan without problems and declares the lab runner "{runner}"')
)
def serving_and_runner(runner: str) -> None:
    workspace = reference_workspace()
    assert server_problems(workspace.models, workspace.agents) == ()
    for profile in ("workstation_9b", "workstation_35b"):
        plan = serving_plan(workspace.models, workspace.agents, profile, None)
        assert isinstance(plan, ServingPlan), plan
        assert runner in workspace.models.lab_runners[profile]
