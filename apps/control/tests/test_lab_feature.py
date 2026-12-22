"""Step definitions for features/lab.feature (design note 098). Offline: the synthetic world,
and the stack executor on fake services."""

import dataclasses
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import Actor, LabMeasured, LabPlanned, LabStepped, LabStopped, Log, Payload
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import PROMOTED
from habitat_core.lab_report import LabReport
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.shell.lab import (
    DEFAULT_WORLD,
    LabRefusedError,
    LabRunner,
    LoadedLab,
    Played,
    Proposal,
    StepRequest,
    SyntheticExecutor,
    load_layers,
    spec_file,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("lab.feature")

NEUTRAL: dict[str, tuple[float, float]] = dict.fromkeys(
    ("lite-low", "lite-high", "flash-low"), (0.0, 1.0)
)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.loaded: LoadedLab | None = None
        self.world: SyntheticWorld = DEFAULT_WORLD
        self.logs: dict[int, Log] = {}
        self.reports: dict[int, LabReport] = {}
        self.refused: str | None = None
        self.output = ""

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


class Store:
    """The run's log in a file, as the runner keeps it."""

    def __init__(self, ctx: Ctx, run_id: str, seed: int) -> None:
        self.inner = ensure_run(ctx.settings(), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


@given(parsers.parse('the layers spec "{name}" with a budget of {eur:d} euros'))
def spec_with_budget(ctx: Ctx, name: str, eur: int) -> None:
    path = spec_file(ctx.root, "constitution", name)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["budget"]["eur"] = float(eur)
    # The models' order is the arms' order (note 123): keep the file's.
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = ctx.settings()
    found = load_layers(path, name, models=settings.workspace.models, profile=None)
    assert isinstance(found, LoadedLab), found
    ctx.loaded = found


@given("a synthetic world in which no layer's candidates change success")
def flat_world(ctx: Ctx) -> None:
    flat = SyntheticLayer(gain=0.0, sd=0.0)
    ctx.world = SyntheticWorld(
        task_sd=20.0,
        layers={"prompt": flat, "harness": flat, "environment": flat},
        options=NEUTRAL,
    )


@given("a synthetic world in which only the harness's candidates gain, strongly")
def harness_world(ctx: Ctx) -> None:
    flat = SyntheticLayer(gain=0.0, sd=0.0)
    ctx.world = SyntheticWorld(
        base_rate=0.3,
        task_sd=0.5,
        layers={
            "prompt": flat,
            "environment": flat,
            "harness": SyntheticLayer(gain=1.6, sd=0.05, decay=0.9),
        },
        options=NEUTRAL,
    )


def run_seed(ctx: Ctx, seed: int, executor: Any = None) -> None:
    assert ctx.loaded is not None
    run_id = f"sim-{ctx.loaded.name}-s{seed}"
    runner = LabRunner(
        store=Store(ctx, run_id, seed),
        loaded=ctx.loaded,
        seed=seed,
        executor=executor or SyntheticExecutor(spec=ctx.loaded.spec, seed=seed, world=ctx.world),
        synthetic=True,
    )
    try:
        ctx.reports[seed] = runner.run()
    except LabRefusedError as error:
        ctx.refused = str(error)
    ctx.logs[seed] = runner.store.read()


@when(parsers.parse("it runs on the synthetic world with seeds {first:d} to {last:d}"))
def run_seeds(ctx: Ctx, first: int, last: int) -> None:
    for seed in range(first, last + 1):
        run_seed(ctx, seed)


@when(parsers.parse("it runs on the synthetic world with seed {seed:d}"))
def run_one(ctx: Ctx, seed: int) -> None:
    run_seed(ctx, seed)


def steps(log: Log) -> list[LabStepped]:
    return [e.payload for e in log if isinstance(e.payload, LabStepped)]


@then("every step started only when the spend before it plus its estimate fitted the cap")
def estimates_fitted(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    budget = ctx.loaded.spec.budget
    assert budget.usd is not None
    for log in ctx.logs.values():
        before = 0.0
        for step in steps(log):
            if step.layer != "baseline":
                chosen = next(d for d in step.draws if d.layer == step.layer)
                assert before + chosen.cost_usd * (1 + budget.headroom) <= budget.usd + 1e-6
            before += step.spend.usd


@then("each run's spend is at most its cap plus the last step's overrun")
def within_cap(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    cap = ctx.loaded.spec.budget.usd
    assert cap is not None
    for seed, report in ctx.reports.items():
        overrun = sum(
            max(0.0, s.spend.usd - next(d for d in s.draws if d.layer == s.layer).cost_usd)
            for s in steps(ctx.logs[seed])
            if s.layer != "baseline"
        )
        assert report.spent.usd <= cap + overrun + 1e-6, (seed, report.spent.usd, cap, overrun)


@then("the run is refused naming what measuring every layer once needs")
def refused(ctx: Ctx) -> None:
    assert ctx.refused is not None
    assert "measure every layer once" in ctx.refused


@then("no step was recorded")
def no_step(ctx: Ctx) -> None:
    for log in ctx.logs.values():
        assert not steps(log)
        assert not any(isinstance(e.payload, LabPlanned) for e in log)


@then("nothing was promoted and no sealed measurement ran")
def nothing_promoted(ctx: Ctx) -> None:
    for log in ctx.logs.values():
        assert not any(s.outcome in PROMOTED for s in steps(log))
        assert not any(isinstance(e.payload, LabMeasured) for e in log)


@then(parsers.parse('the run stopped as "{reason}" saying what was left unspent'))
def stopped_early(ctx: Ctx, reason: str) -> None:
    for log in ctx.logs.values():
        final = next(
            e.payload for e in log if isinstance(e.payload, LabStopped) and e.payload.layer is None
        )
        assert final.reason == reason
        assert "left unspent" in final.text


@then("over the runs the harness took more steps than any other layer")
def harness_most(ctx: Ctx) -> None:
    counts: dict[str, int] = {}
    for log in ctx.logs.values():
        for step in steps(log):
            counts[step.layer] = counts.get(step.layer, 0) + 1
    others = [n for layer, n in counts.items() if layer not in ("harness", "baseline")]
    assert counts.get("harness", 0) > max(others), counts


@then(parsers.parse("the other layers stopped as {reasons}"))
def others_stopped(ctx: Ctx, reasons: str) -> None:
    allowed = {r.strip().strip('"') for r in reasons.replace(" or ", ", ").split(",")}
    for log in ctx.logs.values():
        for e in log:
            if isinstance(e.payload, LabStopped) and e.payload.layer not in (None, "harness"):
                assert e.payload.reason in allowed, e.payload


class Interrupting:
    """The synthetic executor, stopped by a crash during its `at`-th proposal."""

    def __init__(self, inner: SyntheticExecutor, at: int) -> None:
        self.inner = inner
        self.at = at
        self.proposed = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def propose(self, request: StepRequest) -> Proposal:
        self.proposed += 1
        if self.proposed == self.at:
            raise RuntimeError("the stack went down")
        return self.inner.propose(request)

    def panel(self, config: Any, items: Any) -> Played:
        return self.inner.panel(config, items)


@when(
    parsers.parse(
        "it runs on the synthetic world with seed {seed:d}, interrupted during its third step"
    )
)
def interrupted(ctx: Ctx, seed: int) -> None:
    assert ctx.loaded is not None
    inner = SyntheticExecutor(spec=ctx.loaded.spec, seed=seed, world=ctx.world)
    with pytest.raises(RuntimeError):
        run_seed(ctx, seed, Interrupting(inner, 3))
    ctx.data_seed = seed  # type: ignore[attr-defined]


@when("it runs again on the same run")
def again(ctx: Ctx) -> None:
    run_seed(ctx, ctx.data_seed)  # type: ignore[attr-defined]


@then("the plan and the baseline were recorded once")
def once(ctx: Ctx) -> None:
    log = ctx.logs[ctx.data_seed]  # type: ignore[attr-defined]
    assert sum(isinstance(e.payload, LabPlanned) for e in log) == 1
    assert sum(1 for s in steps(log) if s.layer == "baseline") == 1


@then("the steps are numbered without a gap or a repeat")
def numbered(ctx: Ctx) -> None:
    found = [s.step for s in steps(ctx.logs[ctx.data_seed])]  # type: ignore[attr-defined]
    assert found == list(range(len(found)))


@then("the run finished with its scorecard")
def finished(ctx: Ctx) -> None:
    report = ctx.reports[ctx.data_seed]  # type: ignore[attr-defined]
    assert report.stop is not None


@when(parsers.parse("it runs through the command line on the synthetic world with seed {seed:d}"))
def through_cli(ctx: Ctx, seed: int) -> None:
    from habitat_control.cli import app

    assert ctx.loaded is not None
    result = CliRunner().invoke(
        app,
        [
            "experiment",
            ctx.loaded.name,
            "--simulate",
            "--seed",
            str(seed),
            "--workspace",
            str(ctx.root),
            "--direct",
        ],
        env={"HABITAT_DATA_DIR": str(ctx.data)},
    )
    assert result.exit_code == 0, result.output
    ctx.output = result.output
    ctx.data_seed = seed  # type: ignore[attr-defined]


@then("the run's folder holds report.md and report.json")
def files(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    folder = ctx.data / f"sim-{ctx.loaded.name}-s{ctx.data_seed}" / "lab"  # type: ignore[attr-defined]
    assert (folder / "report.md").is_file()
    assert (folder / "report.json").is_file()


@then(parsers.parse('report.md says "{words}"'))
def report_says(ctx: Ctx, words: str) -> None:
    assert ctx.loaded is not None
    folder = ctx.data / f"sim-{ctx.loaded.name}-s{ctx.data_seed}" / "lab"  # type: ignore[attr-defined]
    assert words in (folder / "report.md").read_text(encoding="utf-8")


def loaded_log(path: Path) -> Log:
    found = load(path.read_text(encoding="utf-8"))
    assert isinstance(found, Loaded), found
    return found.log


__all__ = ["dataclasses", "loaded_log"]


# --- The stack executor on fake services (B098.4, B098.10) ---------------------------------

BETTER = "Follow the policy. Quote order ids with their #."
WORKSPACE_RUN = "commerce-demo"


def better_learner(request: Any, token: str) -> Any:
    """A context learner that proposes better instructions after one job episode."""
    import httpx
    from habitat_core.learning import ContextResult, ProposedContext

    candidate = request.active.model_copy(
        update={"instructions": {**request.active.instructions, "resolve": BETTER}}
    )
    with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
        body = {
            "department": "retail",
            "task_id": "1",
            "context": candidate.model_dump(mode="json"),
        }
        response = http.post(
            "/jobs/episodes", json=body, headers={"authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200, response.text
    return ContextResult(
        candidates=(
            ProposedContext(
                instructions={"resolve": request.active.instructions["resolve"]}, parents=()
            ),
            ProposedContext(instructions={"resolve": BETTER}, parents=(0,)),
        ),
        best=1,
        episodes=1,
    )


def write_stack_spec(ctx: Ctx) -> LoadedLab:
    spec = {
        "version": 0,
        "kind": "layers",
        "profile": ctx.settings().profile,
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0],
        "budget": {"tokens": 5_000_000},
        "panel": {"tasks": 2, "repeats": 2},
        "layers": {"prompt": {"budget": 6, "minibatch": 2, "validation_limit": 1}},
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": True,
    }
    path = spec_file(ctx.root, "constitution", "layers-stack")
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    settings = ctx.settings()
    found = load_layers(
        path, "layers-stack", models=settings.workspace.models, profile=settings.profile
    )
    assert isinstance(found, LoadedLab), found
    return found


@given(parsers.parse('the workspace run in which "{agent}" has the seed context active'))
def workspace_run(ctx: Ctx, agent: str) -> None:
    from habitat_control.shell.runner import run_episode

    from .fake_services import REGISTRY, FakeServices

    ctx.fakes = FakeServices()  # type: ignore[attr-defined]
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=WORKSPACE_RUN, client=ctx.fakes.client,  # type: ignore[attr-defined]
    )  # fmt: skip
    ctx.workspace_before = (ctx.data / WORKSPACE_RUN / "events.jsonl").read_text()  # type: ignore[attr-defined]


@given("a context learner that proposes better instructions")
def scripted_learner(ctx: Ctx) -> None:
    from .fake_services import FakeServices

    if not hasattr(ctx, "fakes"):
        ctx.fakes = FakeServices()  # type: ignore[attr-defined]

    def behaviour(resolve: str, department: str, task: str) -> tuple[Any, bool]:
        del department, task
        return ("pass" if resolve == BETTER else "fail"), False

    ctx.fakes.behaviour = behaviour  # type: ignore[attr-defined]


def run_on_services(ctx: Ctx) -> None:
    from habitat_control.shell.environments import Searcher
    from habitat_control.shell.lab_stack import LabLearners, StackExecutor

    from .fake_services import REGISTRY

    loaded = write_stack_spec(ctx)
    ctx.loaded = loaded
    settings = dataclasses.replace(ctx.settings(), judges=None)
    run_id = "exp-layers-stack-layers-s0"

    def no_search(request: Any, token: str) -> Any:
        raise AssertionError("no environment layer in this spec")

    executor = StackExecutor(
        settings=settings, services=REGISTRY, run_id=run_id, spec=loaded.spec, seed=0,
        learners=LabLearners(
            context=lambda _: better_learner, harness=lambda _: better_learner,  # type: ignore[arg-type,return-value]
            searcher=no_search,  # type: ignore[arg-type]
        ),
        client=ctx.fakes.client,  # type: ignore[attr-defined]
    )  # fmt: skip
    del Searcher
    runner = LabRunner(
        store=ensure_run(settings, run_id, 0), loaded=loaded, seed=0, executor=executor
    )
    ctx.reports[0] = runner.run()
    ctx.logs[0] = loaded_log(ctx.data / run_id / "events.jsonl")


@when("a layer run with the prompt layer runs on the services")
def on_services(ctx: Ctx) -> None:
    run_on_services(ctx)


@when("the layer run is played again on the services")
def again_on_services(ctx: Ctx) -> None:
    ctx.before_again = len(ctx.logs[0])  # type: ignore[attr-defined]
    run_on_services(ctx)


@then("the prompt layer was promoted by an autonomous decision in the layer run")
def promoted_autonomously(ctx: Ctx) -> None:
    from habitat_core.events import ArtefactPromoted, GateDecided
    from habitat_core.registry import active_artefact, registry

    log = ctx.logs[0]
    decided = [e.payload for e in log if isinstance(e.payload, GateDecided)]
    assert [(d.layer, d.mode, d.outcome) for d in decided] == [("context", "autonomous", "promote")]
    assert decided[0].validation is not None
    promoted = [
        e.payload for e in log if isinstance(e.payload, ArtefactPromoted) and e.payload.gate
    ]
    assert len(promoted) == 1
    assert active_artefact(registry(log), "gus", "context") == promoted[0].artefact
    assert any(s.outcome == "promoted" and s.layer == "prompt" for s in steps(log))
    innovation = next(s.innovation for s in steps(log) if s.outcome == "promoted")
    assert innovation is not None
    assert any(BETTER in line for line in innovation.lines)
    assert any(isinstance(e.payload, LabMeasured) for e in log)


@then("the workspace run's log is unchanged")
def workspace_log_unchanged(ctx: Ctx) -> None:
    after = (ctx.data / WORKSPACE_RUN / "events.jsonl").read_text()
    assert after == ctx.workspace_before  # type: ignore[attr-defined]


@then("no panel episode ran twice for one configuration")
def no_panel_twice(ctx: Ctx) -> None:
    from habitat_core.events import EpisodeStarted

    log = ctx.logs[0]
    names = [
        e.payload.episode_id.rsplit("-", 1)[0]
        for e in log
        if isinstance(e.payload, EpisodeStarted)
        and e.payload.episode_id is not None
        and e.payload.episode_id.startswith("lab-")
    ]
    assert names
    assert len(names) == len(set(names)), names
    assert len(log) == ctx.before_again  # type: ignore[attr-defined]
