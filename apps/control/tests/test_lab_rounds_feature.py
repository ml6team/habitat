"""Step definitions for features/lab_rounds.feature (design note 102). Offline: a layers run on
the stack executor with fake env, rollout and grader, scripted learners that call the real job
API over HTTP, and a scripted environment search."""

import dataclasses
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.environment import EnvVariant, variant_id
from habitat_core.events import (
    ArtefactPromoted,
    EnvironmentAdopted,
    LabInterrupted,
    LabPlanned,
    LabStepped,
    Log,
)
from habitat_core.harness import HarnessSettings, settings_text
from habitat_core.jsonl import Loaded, load
from habitat_core.lab_learning import carry_over
from habitat_core.lab_types import Carried, LabConfig
from habitat_core.learning import (
    ArmResult,
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobResult,
    LearnTask,
    Proposal,
    ProposedContext,
    ProposedHarness,
    SearchRequest,
    SearchResult,
)
from habitat_core.registry import active_artefact, registry
from habitat_core.state import check
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.artefacts import get_context
from habitat_control.shell.lab import (
    LabInterruptedError,
    LabRunner,
    LoadedLab,
    StepRequest,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import RoundFailedError
from habitat_control.shell.runner import Settings, artefact_store, ensure_run

from .fake_services import DEFAULTS, REGISTRY, FakeServices, copy_reference
from .fake_services import settings_for as fake_settings

scenarios("lab_rounds.feature")

SPEC = "layers-rounds"
RUN = f"exp-{SPEC}-layers-s0"
BETTER = "Follow the policy. Quote order ids with their #."
AGENT = "gus"


def variant(task: str, name: str) -> EnvVariant:
    return EnvVariant(department="retail", task_id=task, rules=f"Rule {name}: be brief.")


VARIANTS = {"A": variant("1", "A"), "B": variant("2", "B")}


def episode(url: str, token: str, body: dict[str, Any]) -> JobResult:
    with httpx.Client(base_url=url, timeout=30) as http:
        response = http.post(
            "/jobs/episodes", json=body, headers={"authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    return JobResult.model_validate(response.json())


class Learners:
    """Scripted learners: what each round was asked, and what it answers."""

    def __init__(self) -> None:
        self.context_requests: list[ContextRequest] = []
        self.harness_requests: list[HarnessRequest] = []
        self.context_mode = "better"
        self.harness_mode = "three"
        self.variant_plays: dict[str, int] = {}
        self.before_round: list[str | None] = []
        self.settings: Settings | None = None

    def context(self, request: ContextRequest, token: str) -> ContextResult:
        self.context_requests.append(request)
        if self.settings is not None:
            found = registry(ensure_run(self.settings, RUN).read())
            self.before_round.append(active_artefact(found, AGENT, "context"))
        seed = request.active.instructions["resolve"]
        played = [("1", seed), ("2", seed)]
        if self.context_mode == "better":
            played += [("1", BETTER), ("2", BETTER)]
        for task, resolve in played:
            episode(request.jobs_url, token, {
                "department": "retail", "task_id": task,
                "context": request.active.model_copy(
                    update={"instructions": {**request.active.instructions, "resolve": resolve}}
                ).model_dump(mode="json"),
            })  # fmt: skip
        for name, times in self.variant_plays.items():
            for seed_ in range(times):
                found = VARIANTS[name]
                episode(request.jobs_url, token, {
                    "department": "retail", "task_id": found.task_id, "seed": 10 + seed_,
                    "context": request.active.model_dump(mode="json"),
                    "variant": found.model_dump(mode="json"),
                })  # fmt: skip
        proposals = [ProposedContext(instructions={"resolve": seed}, parents=())]
        if self.context_mode == "better":
            proposals.append(ProposedContext(instructions={"resolve": BETTER}, parents=(0,)))
        return ContextResult(
            candidates=tuple(proposals), best=len(proposals) - 1, episodes=len(played)
        )

    def harness(self, request: HarnessRequest, token: str) -> HarnessResult:
        self.harness_requests.append(request)
        if self.harness_mode == "fails":
            raise RoundFailedError("the learner exited with 70")
        # The active profile on train and on validation, so the gate's checks compare.
        active = request.active.model_dump(mode="json")
        for task in ("1", "2", "7"):
            episode(
                request.jobs_url,
                token,
                {"department": "retail", "task_id": task, "profile": active},
            )
        settings = [HarnessSettings(max_steps=20 + i) for i in range(3)]
        for found in settings:
            profile = request.active.model_copy(update={"settings": found}).model_dump(mode="json")
            episode(
                request.jobs_url,
                token,
                {"department": "retail", "task_id": "7", "profile": profile},
            )
        return HarnessResult(
            candidates=(
                ProposedHarness(settings=request.active.settings, parents=()),
                *(ProposedHarness(settings=s, parents=(0,)) for s in settings),
            ),
            best=1,
            episodes=6,
        )


def searcher(request: SearchRequest, token: str) -> SearchResult:
    """Checks both variants solvable, plays each once, and keeps both."""
    headers = {"authorization": f"Bearer {token}"}
    with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
        for found in VARIANTS.values():
            http.post("/jobs/variants/check", headers=headers,
                      json={"variant": found.model_dump(mode="json"), "tag": "designer"}
                      ).raise_for_status()  # fmt: skip
    proposals = tuple(Proposal(variant=v, parent=None, operator="write") for v in VARIANTS.values())
    arm = ArmResult(
        arm="designer", proposals=proposals,
        curriculum=tuple(variant_id(v) for v in VARIANTS.values()), designs=1,
    )  # fmt: skip
    return SearchResult(arms=(arm,))


def write_spec(
    root: Path, layers: dict[str, Any], profile: str = "local", **extra: Any
) -> LoadedLab:
    spec = {
        "version": 0,
        "kind": "layers",
        "profile": profile,
        "agent": AGENT,
        "departments": ["retail"],
        "seeds": [0],
        "budget": {"tokens": 50_000_000},
        "panel": {"tasks": 2, "repeats": 1},
        "layers": layers,
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": False,
        **extra,
    }
    path = spec_file(root, "constitution", SPEC)
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    workspace = load_workspace(root)
    assert isinstance(workspace, Workspace), workspace
    found = load_layers(path, SPEC, models=workspace.models, profile=profile)
    assert isinstance(found, LoadedLab), found
    return found


ROUND = {"budget": 10, "minibatch": 2, "validation_limit": 1}
ENVIRONMENT = {**ROUND, "targets": 1, "rollouts": 1, "designs": 1, "k": 1}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.fakes.behaviour = lambda resolve, d, t: (
            ("pass" if resolve == BETTER else "fail"),
            False,
        )
        self.learners = Learners()
        self.loaded = write_spec(self.root, {"prompt": ROUND})
        self.crash_promotion = False
        self.crash_step: int | None = None
        self.interrupted: LabInterruptedError | None = None
        self.carried: Carried | None = None

    def settings(self) -> Settings:
        return dataclasses.replace(fake_settings(self.root, self.data), judges=None)

    def executor(self) -> StackExecutor:
        learners = LabLearners(
            context=lambda _: self.learners.context,
            harness=lambda _: self.learners.harness,
            searcher=searcher,
        )
        found = StackExecutor(
            settings=self.settings(), services=REGISTRY, run_id=RUN, spec=self.loaded.spec,
            seed=0, learners=learners, client=self.fakes.client,
        )  # fmt: skip
        if not self.crash_promotion and self.crash_step is None:
            return found
        return Crashing(found, self)  # type: ignore[return-value]

    def run(self) -> None:
        self.learners.settings = self.settings()
        runner = LabRunner(
            store=ensure_run(self.settings(), RUN, 0), loaded=self.loaded, seed=0,
            executor=self.executor(),
        )  # fmt: skip
        try:
            runner.run()
        except LabInterruptedError as error:
            self.interrupted = error

    def log(self) -> Log:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found.log

    def steps(self, layer: str | None = None) -> list[LabStepped]:
        return [
            e.payload
            for e in self.log()
            if isinstance(e.payload, LabStepped) and (layer is None or e.payload.layer == layer)
        ]


class Crashing:
    """The stack executor, stopped where an interruption cuts a run short."""

    def __init__(self, inner: StackExecutor, ctx: Ctx) -> None:
        self.inner = inner
        self.ctx = ctx

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def promote(self, *args: Any, **kwargs: Any) -> None:
        if self.ctx.crash_promotion:
            self.ctx.crash_promotion = False
            raise KeyboardInterrupt("stopped before the promotion")
        self.inner.promote(*args, **kwargs)

    def propose(self, request: StepRequest) -> Any:
        if self.ctx.crash_step is not None and request.step >= self.ctx.crash_step:
            self.ctx.crash_step = None
            raise KeyboardInterrupt("stopped before the next step")
        return self.inner.propose(request)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- B102.6: the round's own choice ------------------------------------------------------------


@given("a layers run whose prompt round's best is the incumbent")
def best_is_incumbent(ctx: Ctx) -> None:
    ctx.learners.context_mode = "seed"


@given(
    parsers.parse(
        "a layers run whose harness round proposed {n:d} candidates, none passing the gate's checks"
    )
)
def none_pass(ctx: Ctx, n: int) -> None:
    assert n == 3
    ctx.loaded = write_spec(ctx.root, {"harness": ROUND})
    # The active profile passes and every candidate (a changed step limit) fails.
    ctx.fakes.harness_behaviour = lambda settings, d, t: (
        ("fail" if settings.get("max_steps") in (20, 21, 22) else "pass"),
        False,
    )


@when(parsers.parse("the {layer} step runs"))
def step_runs(ctx: Ctx, layer: str) -> None:
    if layer == "harness" and ctx.learners.harness_mode == "fails":
        ctx.loaded = write_spec(ctx.root, {"harness": ROUND})
    ctx.run()


def first(ctx: Ctx, layer: str) -> LabStepped:
    found = ctx.steps(layer)
    assert found, [s.layer for s in ctx.steps()]
    return found[0]


@then(parsers.parse('the step is "{outcome}" with the round\'s selection lines among its reasons'))
def nothing_proposed(ctx: Ctx, outcome: str) -> None:
    step = next(s for s in ctx.steps() if s.layer != "baseline")
    assert step.outcome == outcome
    assert any(
        "put forward" in r or "stayed best" in r or "validation" in r for r in step.reasons
    ), step.reasons


@then("no candidate was played on the panel")
def not_played(ctx: Ctx) -> None:
    step = next(s for s in ctx.steps() if s.layer != "baseline")
    assert step.candidate is None
    assert step.runs == ()


@then("the step's spend holds the round's episodes")
def spend_holds(ctx: Ctx) -> None:
    step = first(ctx, "prompt")
    assert step.episodes == 2
    assert step.spend.tokens > 0


# --- B102.7: what a round trains on --------------------------------------------------------


def adopted_config(ctx: Ctx) -> LabConfig:
    """The run with both variants scored and adopted, and its incumbent naming them."""
    executor = ctx.executor()
    plan = executor.plan()
    request = StepRequest(layer="environment", incumbent=plan.baseline, step=1, budget=10,
                          option=None, earlier=0)  # fmt: skip
    ctx.loaded = write_spec(
        ctx.root, {"prompt": ROUND, "harness": ROUND, "environment": ENVIRONMENT}
    )
    executor = ctx.executor()
    proposal = executor.propose(request)
    assert proposal.candidate is not None, proposal.note
    from habitat_core.events import Actor

    from habitat_control.shell.environments import adopt

    person = Actor(kind="human", id="test")
    adopt(ctx.settings(), RUN, "retail", proposal.candidate.curriculum, person, "test")
    return proposal.candidate


@given(parsers.parse("a layers run whose environment step was promoted with {n:d} variants"))
def environment_promoted(ctx: Ctx, n: int) -> None:
    assert n == len(VARIANTS)
    ctx.loaded = write_spec(
        ctx.root, {"prompt": ROUND, "harness": ROUND, "environment": ENVIRONMENT}
    )
    ctx.incumbent = adopted_config(ctx)  # type: ignore[attr-defined]
    ctx.learners.context_requests.clear()


@when("the next prompt step and the next harness step start their rounds")
def next_rounds(ctx: Ctx) -> None:
    executor = ctx.executor()
    for index, layer in enumerate(("prompt", "harness"), start=2):
        executor.propose(StepRequest(layer=layer, incumbent=ctx.incumbent, step=index,  # type: ignore[attr-defined,arg-type]
                                     budget=10, option=None, earlier=0))  # fmt: skip


@then("each round's train items are the base train tasks only")
def base_only(ctx: Ctx) -> None:
    requests: list[Any] = [*ctx.learners.context_requests, *ctx.learners.harness_requests]
    assert len(requests) == 2
    for request in requests:
        assert all(t.variant is None for t in request.train)
        assert [t.task_id for t in request.train] == ["1", "2", "3"]


@given(parsers.parse("a layers run whose environment search found {n:d} variants"))
def search_found(ctx: Ctx, n: int) -> None:
    assert n == len(VARIANTS)
    ctx.loaded = write_spec(ctx.root, {"environment": ENVIRONMENT})


@when("the environment step starts its round")
def environment_round(ctx: Ctx) -> None:
    executor = ctx.executor()
    plan = executor.plan()
    executor.propose(StepRequest(layer="environment", incumbent=plan.baseline, step=1,
                                 budget=10, option=None, earlier=0))  # fmt: skip


@then(parsers.parse("the round's train items are the base train tasks and the {n:d} variants"))
def base_and_variants(ctx: Ctx, n: int) -> None:
    (request,) = ctx.learners.context_requests
    items: tuple[LearnTask, ...] = request.train
    assert [t.task_id for t in items if t.variant is None] == ["1", "2", "3"]
    assert {variant_id(t.variant) for t in items if t.variant is not None} == {
        variant_id(v) for v in VARIANTS.values()
    }
    assert sum(t.variant is not None for t in items) == n


# --- B102.13: exposure on the step ---------------------------------------------------------


@given(
    parsers.parse(
        'a layers run whose environment round played variant "{a}" twice and variant "{b}" never'
    )
)
def exposure_run(ctx: Ctx, a: str, b: str) -> None:
    ctx.loaded = write_spec(ctx.root, {"environment": ENVIRONMENT})
    ctx.learners.variant_plays = {a: 2}


@when("the environment step is recorded")
def environment_recorded(ctx: Ctx) -> None:
    ctx.run()


@then(parsers.parse('its exposure holds "{a}" with {n:d} episodes and "{b}" with {m:d}'))
def exposure_holds(ctx: Ctx, a: str, n: int, b: str, m: int) -> None:
    step = first(ctx, "environment")
    assert step.exposure == {variant_id(VARIANTS[a]): n, variant_id(VARIANTS[b]): m}


@then(parsers.parse('its reasons say variant "{b}" was never played'))
def never_played(ctx: Ctx, b: str) -> None:
    step = first(ctx, "environment")
    short = variant_id(VARIANTS[b]).removeprefix("sha256:")[:12]
    assert any("never played" in r and short in r for r in step.reasons), step.reasons


# --- B102.4: a failed round ----------------------------------------------------------------


@given("a layers run whose harness learner exits 70")
def harness_fails(ctx: Ctx) -> None:
    ctx.learners.harness_mode = "fails"


@then('the step is recorded as "failed" with the learner\'s error and its spend')
def recorded_failed(ctx: Ctx) -> None:
    step = first(ctx, "harness")
    assert step.outcome == "failed"
    assert any("exited with 70" in r for r in step.reasons)
    assert step.spend is not None


@then("the run is interrupted for a defect, not finished")
def interrupted_for_defect(ctx: Ctx) -> None:
    assert ctx.interrupted is not None
    found = [e.payload for e in ctx.log() if isinstance(e.payload, LabInterrupted)]
    assert [(i.reason, i.step) for i in found] == [("defect", first(ctx, "harness").step)]
    from habitat_core.lab import lab_state

    assert lab_state(ctx.log()).finished is None


@given("a layers run whose rollout answers 500 on the baseline's first panel episode")
def panel_defect(ctx: Ctx) -> None:
    ctx.fakes.episode_statuses = [500]


@when("the run starts")
def run_starts(ctx: Ctx) -> None:
    ctx.run()


@then("the run is interrupted for a defect, with no baseline step recorded")
def panel_interrupted(ctx: Ctx) -> None:
    assert ctx.interrupted is not None
    found = [e.payload for e in ctx.log() if isinstance(e.payload, LabInterrupted)]
    assert [(i.reason, i.step) for i in found] == [("defect", 0)]
    assert ctx.steps("baseline") == []


@then("the baseline is recorded once")
def baseline_once(ctx: Ctx) -> None:
    assert len(ctx.steps("baseline")) == 1


# --- B102.14: a promotion cut short --------------------------------------------------------


@given(
    "a layers run interrupted after its prompt step was recorded as promoted and before the "
    "promotion"
)
def cut_before_promotion(ctx: Ctx) -> None:
    ctx.crash_promotion = True
    with pytest.raises(KeyboardInterrupt):
        ctx.run()
    step = first(ctx, "prompt")
    assert step.outcome == "promoted"
    assert active_artefact(registry(ctx.log()), AGENT, "context") != step.candidate.context  # type: ignore[union-attr]


@when("it runs again")
def runs_again(ctx: Ctx) -> None:
    ctx.learners.context_mode = "seed"
    ctx.learners.before_round.clear()
    ctx.run()


@then("the run registry's active context is the step's candidate before the next round starts")
def promoted_before_round(ctx: Ctx) -> None:
    step = first(ctx, "prompt")
    assert step.candidate is not None
    assert ctx.learners.before_round
    assert ctx.learners.before_round[0] == step.candidate.context


@given(
    "a layers run interrupted after its environment step was recorded as promoted and before "
    "the promotion"
)
def environment_cut(ctx: Ctx) -> None:
    ctx.loaded = write_spec(ctx.root, {"environment": ENVIRONMENT})
    ctx.crash_promotion = True
    with pytest.raises(KeyboardInterrupt):
        ctx.run()
    assert first(ctx, "environment").outcome == "promoted"


@when("it runs again, is interrupted before its next step, and runs again")
def again_twice(ctx: Ctx) -> None:
    ctx.crash_step = first(ctx, "environment").step + 1
    with pytest.raises(KeyboardInterrupt):
        ctx.run()
    ctx.run()


@then("the log holds one promotion and one adoption for that step")
def once_each(ctx: Ctx) -> None:
    step = first(ctx, "environment")
    reason = f"layer experiment step {step.step}"
    promotions = [
        e.payload for e in ctx.log()
        if isinstance(e.payload, ArtefactPromoted) and e.payload.reason == reason
    ]  # fmt: skip
    adoptions = [
        e.payload for e in ctx.log()
        if isinstance(e.payload, EnvironmentAdopted) and e.payload.reason == reason
    ]  # fmt: skip
    assert len(promotions) == 1
    assert len(adoptions) == 1


# --- Design note 131 ----------------------------------------------------------------------


@given(parsers.parse("a layers run whose {layer} layer names the components {names}"))
def named_components(ctx: Ctx, layer: str, names: str) -> None:
    components = [n.strip() for n in names.split(",")]
    ctx.loaded = write_spec(ctx.root, {layer: {**ROUND, "components": components}})


@then(parsers.parse("the context round was asked to search {names} in that order"))
def searched_in_order(ctx: Ctx, names: str) -> None:
    assert ctx.learners.context_requests
    request = ctx.learners.context_requests[0]
    assert request.components == tuple(n.strip() for n in names.split(","))


@then("the harness round was sent no coding endpoint")
def no_coding(ctx: Ctx) -> None:
    assert ctx.learners.harness_requests
    request = ctx.learners.harness_requests[0]
    assert request.coding is None
    assert request.components == ()


RUN2 = f"exp-{SPEC}-layers-s1"


@given("a finished chained layers run whose prompt step was promoted")
def chained_first(ctx: Ctx) -> None:
    ctx.loaded = write_spec(ctx.root, {"prompt": ROUND}, chain=True, seeds=[0, 1])
    ctx.run()
    assert first(ctx, "prompt").outcome == "promoted"


@when("the next iteration runs from what it carried")
def next_iteration(ctx: Ctx) -> None:
    carried = carry_over(ctx.log(), ctx.loaded.spec, RUN, 2)
    learners = LabLearners(
        context=lambda _: ctx.learners.context,
        harness=lambda _: ctx.learners.harness,
        searcher=searcher,
    )
    executor = StackExecutor(
        settings=ctx.settings(), services=REGISTRY, run_id=RUN2, spec=ctx.loaded.spec,
        seed=1, learners=learners, client=ctx.fakes.client,
    )  # fmt: skip
    executor.inherit(carried.start)
    runner = LabRunner(
        store=ensure_run(ctx.settings(), RUN2, 1), loaded=ctx.loaded, seed=1,
        executor=executor, carried=carried,
    )  # fmt: skip
    runner.run()
    ctx.carried = carried


def second_log(ctx: Ctx) -> Log:
    found = load((ctx.data / RUN2 / "events.jsonl").read_text())
    assert isinstance(found, Loaded), found
    return found.log


@then("its plan's start is the carried start, with the promoted instructions")
def started_carried(ctx: Ctx) -> None:
    carried = ctx.carried
    assert carried is not None
    planned = next(e.payload for e in second_log(ctx) if isinstance(e.payload, LabPlanned))
    assert isinstance(planned, LabPlanned)
    assert planned.baseline == carried.start
    assert planned.carried == carried
    context = get_context(artefact_store(ctx.settings()), carried.start.context)
    assert context.instructions["resolve"] == BETTER


@then("its log holds the carried context as its seed and passes the log's checks")
def seeded(ctx: Ctx) -> None:
    carried = ctx.carried
    assert carried is not None
    log = second_log(ctx)
    promoted = [
        e.payload for e in log
        if isinstance(e.payload, ArtefactPromoted) and e.payload.layer == "context"
    ]  # fmt: skip
    assert promoted[0].artefact == carried.start.context
    assert promoted[0].gate is None
    assert check(log) == ()


assert DEFAULTS
assert settings_text
