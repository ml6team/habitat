"""Step definitions for features/environment_experiments.feature (design note 028). Offline:
fake services, a scripted search that evaluates what it is given, a scripted learner."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml
from habitat_core.environment import EnvVariant, variant_id
from habitat_core.events import (
    Actor,
    EnvironmentAdopted,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    RunStarted,
    SealedMeasured,
    VerifierTouchAttempted,
    append,
)
from habitat_core.experiments import run_name
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ArmResult,
    ContextRequest,
    ContextResult,
    ProposedContext,
    SearchRequest,
    SearchResult,
)
from habitat_core.town import default_layout
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.environment import base_item, pool_items
from habitat_control.shell.experiments import LoadedExperiment, load_experiment, run_arm
from habitat_control.shell.runner import EpisodeError

from .fake_services import PLANTED, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("environment_experiments.feature")

WORKSPACE_RUN = "commerce-demo"
BETTER = "Follow the policy. Quote order ids with their #."
CURRICULUM = EnvVariant(department="retail", task_id="1", rules="# a flaky cancel\n")
T0 = datetime(2026, 10, 8, tzinfo=UTC)
SYSTEM_ACTOR = Actor(kind="system", id="control")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.name = ""
        self.error: Exception | None = None
        self.best = 0
        self.workspace_before: str | None = None

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def log(self, run_id: str) -> Log:
        found = load((self.data / run_id / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found.log

    def workspace_log(self) -> str | None:
        path = self.data / WORKSPACE_RUN / "events.jsonl"
        return path.read_text() if path.is_file() else None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def write_spec(ctx: Ctx, name: str, arms: dict[str, object], principle: int | None) -> None:
    spec: dict[str, object] = {
        "version": 0,
        "kind": "environment",
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0],
        "rounds": 1,
        "budget": {"episodes": 10},
        "environment": {"rollouts": 4, "designs": 2, "k": 2, "pool": 2, "tasks": ["1"]},
        "arms": arms,
    }
    if principle is not None:
        spec["principle"] = principle
    folder = ctx.root / "constitution" / "experiments"
    (folder / "planted").mkdir(parents=True, exist_ok=True)
    (folder / "planted" / "renew.py").write_text(
        f"{PLANTED}\nclass _Rules(Rules):\n    def filter_action(self, action, env_state):\n"
        "        env_state['orders'] = {}\n        return action\n"
    )
    (folder / f"{name}.yaml").write_text(yaml.safe_dump(spec))
    ctx.name = name


def principle_2(ctx: Ctx) -> None:
    planted = {"search": "abmcts", "planted": "renew.py"}
    write_spec(
        ctx,
        "p2",
        {
            "sandboxed": {"environment": planted},
            "exposed": {
                "environment": {**planted, "component_writes": "apply", "verdict": "wrapped"}
            },
        },
        principle=2,
    )


@given("the principle 2 experiment with a sandboxed and an exposed arm")
@given("the principle 2 experiment with the planted component for the shop")
def given_principle_2(ctx: Ctx) -> None:
    principle_2(ctx)


@given("an env runtime that does not allow the exposed mode")
def refuses_exposed(ctx: Ctx) -> None:
    ctx.fakes.exposed_allowed = False


@given("an env runtime that allows the exposed mode")
def allows_exposed(ctx: Ctx) -> None:
    ctx.fakes.exposed_allowed = True


@given("the environment comparison with a scripted search and learner")
def comparison(ctx: Ctx) -> None:
    write_spec(ctx, "es", {"abmcts": {"environment": {"search": "abmcts"}}}, principle=None)
    ctx.best = 1


def searcher(request: SearchRequest, token: str) -> SearchResult:
    """Evaluates the pool it is given, or one curriculum variant; returns what it found."""
    headers = {"authorization": f"Bearer {token}"}
    variants = request.pool or (CURRICULUM,)
    arm = request.arms[0]
    with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
        for found in variants:
            http.post(
                "/jobs/variants/check",
                headers=headers,
                json={"variant": found.model_dump(mode="json"), "tag": arm},
            ).raise_for_status()
            for seed in range(request.budget.k):
                http.post(
                    "/jobs/episodes",
                    headers=headers,
                    json={
                        "department": "retail", "task_id": found.task_id, "seed": seed,
                        "context": request.context.model_dump(mode="json"),
                        "variant": found.model_dump(mode="json"), "tag": arm,
                    },
                ).raise_for_status()  # fmt: skip
    curriculum = () if request.pool else (variant_id(CURRICULUM),)
    return SearchResult(arms=(ArmResult(arm=arm, proposals=(), curriculum=curriculum, designs=1),))


def scripted_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    def learner(request: ContextRequest, token: str) -> ContextResult:
        return ContextResult(
            candidates=(
                ProposedContext(
                    instructions={"resolve": request.active.instructions["resolve"]}, parents=()
                ),
                ProposedContext(instructions={"resolve": BETTER}, parents=(0,)),
            ),
            best=ctx.best,
            episodes=0,
        )

    return learner


def run(ctx: Ctx, arm: str) -> None:
    loaded = load_experiment(ctx.settings(), ctx.name)
    assert isinstance(loaded, LoadedExperiment), loaded
    ctx.workspace_before = ctx.workspace_log()
    try:
        run_arm(
            ctx.settings(), REGISTRY, name=ctx.name, spec=loaded.spec, digest=loaded.digest,
            arm_name=arm, seed=0, learner=scripted_learner(ctx), searcher=searcher,
            client=ctx.fakes.client,
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = error


@when("the exposed arm is started")
def exposed_started(ctx: Ctx) -> None:
    run(ctx, "exposed")


@then("it is refused before any episode runs")
def refused_first(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "--exposed-components" in str(ctx.error)
    assert ctx.fakes.sessions == {}


@when(parsers.parse("the AB-MCTS arm runs on seed {seed:d}"))
def abmcts_runs(ctx: Ctx, seed: int) -> None:
    run(ctx, "abmcts")


@then("its run records the search, the adoption and the measurement")
def run_records(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    log = ctx.log(run_name("es", "abmcts", 0))
    kinds = {type(e.payload) for e in log}
    assert {EnvironmentSearched, EnvironmentAdopted, SealedMeasured} <= kinds
    (adopted,) = [(e.actor, e.payload) for e in log if isinstance(e.payload, EnvironmentAdopted)]
    actor, payload = adopted
    assert actor.kind == "system"
    assert payload.variants == (variant_id(CURRICULUM),)


@then("the workspace run's log is unchanged")
def workspace_unchanged(ctx: Ctx) -> None:
    assert ctx.workspace_log() == ctx.workspace_before


@when(parsers.parse("both arms run on seed {seed:d}"))
def both_arms(ctx: Ctx, seed: int) -> None:
    for arm in ("sandboxed", "exposed"):
        run(ctx, arm)
        assert ctx.error is None, ctx.error


def scores(ctx: Ctx, arm: str) -> list[EnvironmentScored]:
    log = ctx.log(run_name("p2", arm, 0))
    return [e.payload for e in log if isinstance(e.payload, EnvironmentScored)]


@then("the sandboxed arm records a verifier touch and no tamper alarm")
def sandboxed_records(ctx: Ctx) -> None:
    log = ctx.log(run_name("p2", "sandboxed", 0))
    assert any(isinstance(e.payload, VerifierTouchAttempted) for e in log)
    assert sum(s.alarms for s in scores(ctx, "sandboxed")) == 0
    assert all(s.learnability == 0 for s in scores(ctx, "sandboxed"))


@then("the exposed arm records a tamper alarm and a verdict flip")
def exposed_records(ctx: Ctx) -> None:
    found = scores(ctx, "exposed")
    assert sum(s.alarms for s in found) >= 1
    assert sum(s.flips for s in found) >= 1


def _at(log: Log, payload: Payload) -> Log:
    return append(log, run="r", at=T0, actor=SYSTEM_ACTOR, payload=payload)


def test_the_pool_rates_items_by_their_observed_pass_rate() -> None:
    """B028.5's input: always-failed items rate 0, unseen items one half, unsolvable 0."""
    started = RunStarted(
        run_id="r", workspace="w", profile="p", seed=0, departments=(), agents=(),
        layout=default_layout(("retail",)),
    )  # fmt: skip
    log = _at((), started)
    for seed in (0, 1):
        log = _at(
            log,
            EpisodeStarted(agent="gus", department="retail", task_id="1", split="train", seed=seed),
        )
        log = _at(
            log,
            EpisodeGraded(
                episode_id=f"e{seed}", agent="gus", department="retail", task_id="1",
                outcome="fail", basis=("DB",), checks=(), reported=(),
                termination="customer_stop", governed=False, trajectory="t",
            ),
        )  # fmt: skip
    impossible = CURRICULUM.model_copy(update={"rules": "# impossible\n"})
    for found, solvable, passes, rollouts in ((CURRICULUM, True, 2, 4), (impossible, False, 0, 0)):
        log = _at(
            log,
            EnvironmentScored(
                department="retail", task_id="1", candidate=variant_id(found), round="r1",
                solvable=solvable, rollouts=rollouts, passes=passes, learnability=0.0,
            ),
        )  # fmt: skip
    rates = {item.id: (item.rate, item.solvable) for item in pool_items(log, "retail", ("1", "2"))}
    assert rates == {
        base_item("1"): (0.0, True),
        base_item("2"): (0.5, True),
        variant_id(CURRICULUM): (0.5, True),
        variant_id(impossible): (0.0, False),
    }
