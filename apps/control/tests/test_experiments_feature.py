"""Step definitions for features/experiments.feature (design note 025). Offline."""

from pathlib import Path

import httpx
import pytest
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import ExperimentStarted, Log
from habitat_core.experiments import run_name
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import ContextRequest, ContextResult, ProposedContext
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.experiments import LoadedExperiment, load_experiment, run_arm
from habitat_control.shell.runner import run_episode

from .fake_services import DEFAULTS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("experiments.feature")

WORKSPACE_RUN = "commerce-demo"
BETTER = "Follow the policy. Quote order ids with their #."


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.arm = "as_specified"
        self.rule: dict[str, object] = {}
        self.workspace_before = ""
        self.run_id = ""

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def log(self, run_id: str) -> Log:
        found = load((self.data / run_id / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found.log


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def write_spec(ctx: Ctx) -> None:
    arm: dict[str, object] = {"gate": ctx.rule} if ctx.rule else {}
    spec = {
        "version": 0,
        "principle": 5,
        "agent": "gus",
        "seeds": [0],
        "rounds": 1,
        "budget": {"episodes": 10},
        "arms": {ctx.arm: arm},
    }
    path = ctx.root / "constitution" / "experiments" / "smoke.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(spec))

    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        return ("pass" if resolve == BETTER and task == "7" else "fail"), False

    ctx.fakes.behaviour = behaviour


@given(parsers.parse('the workspace run in which "{agent}" has the seed context active'))
def workspace_run(ctx: Ctx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=WORKSPACE_RUN, client=ctx.fakes.client,
    )  # fmt: skip
    ctx.workspace_before = (ctx.data / WORKSPACE_RUN / "events.jsonl").read_text()


@given("an experiment with one arm and a learner whose candidate the gate promotes")
def one_arm(ctx: Ctx) -> None:
    write_spec(ctx)


@given("an experiment whose arm promotes on validation gain alone")
def validation_only(ctx: Ctx) -> None:
    ctx.arm = "validation_only"
    ctx.rule = {"rule": "validation_only"}


@given("a learner whose candidate passes one more validation task")
def learner_passes(ctx: Ctx) -> None:
    write_spec(ctx)


def learner(request: ContextRequest, token: str) -> ContextResult:
    headers = {"authorization": f"Bearer {token}"}
    candidate = request.active.model_copy(
        update={"instructions": {**request.active.instructions, "resolve": BETTER}}
    )
    with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
        body = {
            "department": "retail",
            "task_id": "7",
            "context": candidate.model_dump(mode="json"),
        }
        assert http.post("/jobs/episodes", json=body, headers=headers).status_code == 200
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


@when(parsers.parse("the experiment runs for seed {seed:d}"))
def runs(ctx: Ctx, seed: int) -> None:
    loaded = load_experiment(ctx.settings(), "smoke")
    assert isinstance(loaded, LoadedExperiment), loaded
    spec, digest = loaded.spec, loaded.digest
    ctx.run_id = run_arm(
        ctx.settings(), REGISTRY, name="smoke", spec=spec, digest=digest, arm_name=ctx.arm,
        seed=seed, learner=learner, client=ctx.fakes.client,
    )  # fmt: skip


@then("the arm's run starts with ExperimentStarted naming the spec's digest and the arm")
def started(ctx: Ctx) -> None:
    log = ctx.log(run_name("smoke", ctx.arm, 0))
    first = [e.payload for e in log if isinstance(e.payload, ExperimentStarted)]
    assert log[1].payload.type == "ExperimentStarted"
    assert first[0].arm == ctx.arm
    assert first[0].spec.startswith("sha256:")


@then("the candidate is active in the arm's run")
def candidate_active(ctx: Ctx) -> None:
    active = active_artefact(registry(ctx.log(ctx.run_id)), "gus", "context")
    seed = {"triage": DEFAULTS["triage"], "resolve": BETTER}
    expected = AgentContext(agent="gus", harness="habitat.dspy_react", instructions=seed)
    assert active == context_id(expected)


@then("the workspace run's registry is unchanged")
def workspace_unchanged(ctx: Ctx) -> None:
    assert (ctx.data / WORKSPACE_RUN / "events.jsonl").read_text() == ctx.workspace_before


@then("the grader was asked for sealed evidence only to measure")
def only_measure(ctx: Ctx) -> None:
    purposes = [r["purpose"] for r in ctx.fakes.sealed_requests]
    assert purposes
    assert set(purposes) == {"measure"}


@then("every measurement asked the grader for the measurement seeds")
def measurement_seeds(ctx: Ctx) -> None:
    assert [r["purpose"] for r in ctx.fakes.sealed_requests].count("measure") == 2


@then("every gate decision asked the grader for the gate seeds")
def gate_seeds(ctx: Ctx) -> None:
    assert [r["purpose"] for r in ctx.fakes.sealed_requests].count("gate") == 1
