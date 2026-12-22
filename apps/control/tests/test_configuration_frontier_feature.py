"""Step definitions for features/configuration_frontier.feature (design note 123 §3). Offline:
the synthetic world, and the reference workspace on the stub with fake services and a scripted
context learner on the job API."""

import dataclasses
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.cfrontier import cfrontier_run_name
from habitat_core.cfrontier_types import CfPlay, RegisteredAgent
from habitat_core.context import AgentContext, context_id
from habitat_core.events import EpisodeStarted, RunStarted
from habitat_core.harness import HarnessSettings, profile_id
from habitat_core.lab_types import LabConfig
from habitat_core.learning import ContextRequest, ContextResult, ProposedContext
from habitat_core.registry import active_artefact
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.registry import seed_context, seed_harness
from habitat_control.shell.cfrontier import (
    CfRefusedError,
    CfResult,
    Learners,
    LoadedCf,
    SyntheticCfExecutor,
    Tuned,
    load_cfrontier,
    run_cfrontier,
    spec_path,
    stack_executor,
)
from habitat_control.shell.runner import Settings, event_store, registry_of, run_episode

from .fake_services import DEFAULTS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("configuration_frontier.feature")

SEED = 0
BETTER = "Check the order number before acting."


class StepInterruptedError(Exception):
    pass


class Spy:
    """The synthetic executor, interrupted at its n-th tune or play, as a crash would."""

    def __init__(self, inner: SyntheticCfExecutor, at: int | None) -> None:
        self.inner, self.at, self.calls = inner, at, 0
        self.run_id, self.synthetic = inner.run_id, True

    def _count(self) -> None:
        self.calls += 1
        if self.at is not None and self.calls == self.at:
            raise StepInterruptedError(f"interrupted at call {self.calls}")

    def start(self, agent: str) -> LabConfig:
        return self.inner.start(agent)

    def held_out(self, agent: str, department: str) -> tuple[str, ...]:
        return self.inner.held_out(agent, department)

    def tune(self, agent: RegisteredAgent, arm: int, start: LabConfig) -> Tuned:
        self._count()
        return self.inner.tune(agent, arm, start)

    def play(
        self,
        agent: RegisteredAgent,
        block: int,
        configs: Mapping[str, LabConfig],
        tasks: Sequence[str],
    ) -> tuple[CfPlay, ...]:
        self._count()
        return self.inner.play(agent, block, configs, tasks)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.profile = "local_fast"
        self.fakes = FakeServices()
        self.name = "cf-check"
        self.result: CfResult | None = None
        self.refusal = ""
        self.length = 0
        self.requests: list[ContextRequest] = []
        self.workspace_length = 0
        self.pool: dict[str, Any] | None = None

    def settings(self, data: Path | None = None) -> Settings:
        base = settings_for(self.root, data or self.data)
        environ = {"FAKE_LLM_BASE_URL": "http://stub:8080"} if self.profile == "stub" else {}
        return dataclasses.replace(base, profile=self.profile, judges=None, environ=environ)

    def write_spec(
        self,
        *,
        arms: int,
        cap: int = 6,
        limit: int = 6,
        block: int = 3,
        customers: dict[str, Any] | None = None,
    ) -> None:
        settings = self.settings()
        options = settings.workspace.models.options[self.profile]
        own = settings.workspace.models.profiles[self.profile]["agent.*"]
        baseline = {"model": own.model, "reasoning": own.reasoning_effort or "default"}
        listed: dict[str, list[str]] = {}
        for route in options.values():
            pair = (route.model, route.reasoning_effort or "default")
            fresh = route.model not in listed and len(listed) < arms - 1
            if fresh and pair != (baseline["model"], baseline["reasoning"]):
                listed[route.model] = [pair[1]]
        spec = {
            "version": 0, "kind": "configuration_frontier", "profile": self.profile,
            "budget": {"tokens": 50_000_000}, "dev": True,
            "statistics": {
                "alpha": 0.05, "margin": 0.1, "futility": 0.1, "block": block, "cap": cap,
            },
            "seeds": [SEED],
            "agents": [{
                "agent": "gus", "department": "retail", "held_out": {"limit": limit},
                "budget_share": 1.0, "modules": ["triage", "resolve"],
                "baseline": baseline, "models": listed,
                "tuning": {"context": {"episodes": 6, "minibatch": 2, "validation_limit": 1}},
            }],
        }  # fmt: skip
        if customers is not None:
            spec["customers"] = customers
        path = spec_path(settings, self.name)
        path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")

    def loaded(self, *, simulate: bool) -> LoadedCf:
        settings = self.settings()
        found = load_cfrontier(
            spec_path(settings, self.name), self.name, models=settings.workspace.models,
            profile=None if simulate else settings.profile,
        )  # fmt: skip
        assert isinstance(found, LoadedCf), found
        return found

    def synthetic(self, data: Path, at: int | None) -> CfResult:
        loaded = self.loaded(simulate=True)
        inner = SyntheticCfExecutor(
            run_id=cfrontier_run_name(self.name, SEED, simulated=True), seed=SEED
        )
        return run_cfrontier(self.settings(data), loaded, SEED, Spy(inner, at))

    def log(self, run: str) -> Any:
        return event_store(self.settings(), run).read()

    def workspace_log(self) -> Any:
        return self.log(self.settings().workspace.habitat.name)

    def start(self) -> LabConfig:
        assert self.result is not None, self.refusal
        registration = self.result.state.registration
        assert registration is not None
        (agent,) = registration.agents
        return agent.start


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(
    parsers.parse('the reference workspace with a configuration frontier "{name}" of {arms:d} arms')
)
def with_spec(ctx: Ctx, name: str, arms: int) -> None:
    ctx.name = name
    ctx.write_spec(arms=arms)


@when("it runs on the synthetic world, interrupted after its third step, and runs again")
def interrupted(ctx: Ctx) -> None:
    with pytest.raises(StepInterruptedError):
        ctx.synthetic(ctx.data, at=3)
    ctx.result = ctx.synthetic(ctx.data, at=None)


@then("its report equals the report of an uninterrupted run")
def same_report(ctx: Ctx) -> None:
    whole = ctx.synthetic(ctx.tmp / "whole", at=None)
    assert ctx.result is not None
    assert ctx.result.report.markdown == whole.report.markdown
    assert ctx.result.report.charts == whole.report.charts


@given("it ran on the synthetic world until its first block")
def until_block(ctx: Ctx) -> None:
    with pytest.raises(StepInterruptedError):
        ctx.synthetic(ctx.data, at=3)  # two tunings, then the first block
    ctx.length = len(ctx.log(cfrontier_run_name(ctx.name, SEED, simulated=True)))


@when("the spec's cap changes and it runs again")
def cap_changes(ctx: Ctx) -> None:
    ctx.write_spec(arms=2, cap=3, limit=6, customers=ctx.pool)
    try:
        ctx.synthetic(ctx.data, at=None)
    except CfRefusedError as error:
        ctx.refusal = str(error)


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert text in ctx.refusal, ctx.refusal


@then("nothing more was recorded")
def nothing_more(ctx: Ctx) -> None:
    assert len(ctx.log(cfrontier_run_name(ctx.name, SEED, simulated=True))) == ctx.length


# --- On the stack ---------------------------------------------------------------------------


@given("the reference workspace on the stub with fake services and scripted rounds")
def on_stub(ctx: Ctx) -> None:
    ctx.profile = "stub"
    # The agent's seed context in the workspace's own run: what every arm starts from.
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent="gus", seed=0,
        run_id=ctx.settings().workspace.habitat.name, client=ctx.fakes.client,
    )  # fmt: skip
    ctx.workspace_length = len(ctx.workspace_log())


@given("the reference workspace on the stub with fake services and no episode played")
def on_stub_fresh(ctx: Ctx) -> None:
    ctx.profile = "stub"


@given("the rollout cannot describe the agent's harness")
def no_harness(ctx: Ctx) -> None:
    ctx.fakes.harness_status = 404


@given(
    parsers.parse('a configuration frontier "{name}" of {arms:d} arms on {tasks:d} held-out tasks')
)
def stack_spec(ctx: Ctx, name: str, arms: int, tasks: int) -> None:
    ctx.name = name
    ctx.write_spec(arms=arms, cap=tasks, limit=tasks, block=tasks)


def learner(ctx: Ctx) -> Any:
    def run(request: ContextRequest, token: str) -> ContextResult:
        ctx.requests.append(request)
        headers = {"authorization": f"Bearer {token}"}
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for task in ("1", "2"):
                body = {
                    "department": "retail", "task_id": task,
                    "context": request.active.model_dump(mode="json"),
                }  # fmt: skip
                answer = http.post("/jobs/episodes", json=body, headers=headers)
                assert answer.status_code == 200, answer.text
        return ContextResult(
            candidates=(
                ProposedContext(instructions=dict(request.active.instructions), parents=()),
                ProposedContext(
                    instructions={**request.active.instructions, "resolve": BETTER},
                    parents=(0,),
                ),
            ),
            best=1,
            episodes=2,
        )

    return run


@when("it runs on the stack")
def runs_on_stack(ctx: Ctx) -> None:
    loaded = ctx.loaded(simulate=False)

    def unused(round_id: str) -> Any:
        raise AssertionError(f"no harness round in this spec ({round_id})")

    executor = stack_executor(
        ctx.settings(), REGISTRY, loaded, SEED,
        learners=Learners(context=lambda _: learner(ctx), harness=unused),
        client=ctx.fakes.client,
    )  # fmt: skip
    try:
        ctx.result = run_cfrontier(ctx.settings(), loaded, SEED, executor)
    except CfRefusedError as error:
        ctx.refusal = str(error)


def starts(ctx: Ctx) -> list[EpisodeStarted]:
    log = ctx.log(cfrontier_run_name(ctx.name, SEED))
    return [e.payload for e in log if isinstance(e.payload, EpisodeStarted)]


@then("each arm's rounds ran on its option, from the agent's start")
def rounds_on_options(ctx: Ctx) -> None:
    assert ctx.result is not None
    registration = ctx.result.state.registration
    assert registration is not None
    (agent,) = registration.agents
    assert len(ctx.requests) == len(agent.arms)
    assert all(r.active.instructions == ctx.requests[0].active.instructions for r in ctx.requests)
    for index, arm in enumerate(agent.arms):
        run = f"{cfrontier_run_name(ctx.name, SEED)}-gus-a{index}-context"
        log = ctx.log(run)
        found = [
            e.payload
            for e in log
            if isinstance(e.payload, EpisodeStarted)
            and e.payload.round == f"cf-gus-a{index}-context"
        ]
        assert len(found) == 2, index
        assert all(s.model_option == arm.option for s in found)
        assert all(s.context == agent.start.context for s in found)


@then("every configuration played each held-out task once")
def played_once(ctx: Ctx) -> None:
    assert ctx.result is not None
    state = ctx.result.state
    (agent,) = state.registration.agents  # type: ignore[union-attr]
    plays = [p for b in state.blocks for p in b.plays]
    assert len(plays) == 2 * len(agent.arms) * len(agent.tasks)
    assert {(p.config, p.task_id) for p in plays} == {
        (f"gus:{a}:{kind}", t)
        for a in range(len(agent.arms))
        for kind in ("plain", "tuned")
        for t in agent.tasks
    }
    held_out = [s for s in starts(ctx) if s.round is None]
    assert len(held_out) == len(plays)


@then("the report names the arms by model and reasoning level")
def names_arms(ctx: Ctx) -> None:
    assert ctx.result is not None
    text = ctx.result.report.markdown
    assert "| stub-agent | medium | plain |" in text, text
    assert "Dev run: not a result" in text
    assert ctx.result.path.is_file()
    assert (ctx.result.path.parent / "frontier-gus.svg").is_file()


@then(parsers.parse('it is refused naming the agent "{first}" and its harness "{second}"'))
def refused_both(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.result is None
    assert first in ctx.refusal, ctx.refusal
    assert second in ctx.refusal, ctx.refusal


@then("the frontier's run records no registration and no seed")
def nothing_registered(ctx: Ctx) -> None:
    log = ctx.log(cfrontier_run_name(ctx.name, SEED))
    assert all(isinstance(e.payload, RunStarted) for e in log), [type(e.payload) for e in log]


@then("the registered start is the harness defaults' seed context and seed profile")
def start_is_seed(ctx: Ctx) -> None:
    gus = next(a for a in ctx.settings().workspace.agents if a.id == "gus")
    context = seed_context(gus, dict(DEFAULTS))
    assert isinstance(context, AgentContext), context
    start = ctx.start()
    assert start.context == context_id(context)
    assert start.harness == profile_id(seed_harness(gus, HarnessSettings()))


@then("both are promoted as seeds in the frontier's own run")
def seeds_promoted(ctx: Ctx) -> None:
    store = event_store(ctx.settings(), cfrontier_run_name(ctx.name, SEED))
    found = registry_of(store)
    start = ctx.start()
    assert active_artefact(found, "gus", "context") == start.context
    assert active_artefact(found, "gus", "harness") == start.harness


@then("the workspace run has no event")
def workspace_empty(ctx: Ctx) -> None:
    assert not ctx.workspace_log()


@then("the registered start is the workspace run's active context and harness")
def start_is_workspace(ctx: Ctx) -> None:
    store = event_store(ctx.settings(), ctx.settings().workspace.habitat.name)
    found = registry_of(store)
    start = ctx.start()
    assert start.context == active_artefact(found, "gus", "context")
    assert start.harness == active_artefact(found, "gus", "harness")
    assert start.harness is not None


@then("the workspace run gained no event")
def workspace_unchanged(ctx: Ctx) -> None:
    assert len(ctx.workspace_log()) == ctx.workspace_length


# --- Note 122 §2: simulator pools ------------------------------------------------------------


def crossed(a: str, b: str) -> dict[str, Any]:
    return {"pool": [a, b], "mode": "crossed"}


@given(
    parsers.parse(
        'the reference workspace with a configuration frontier "{name}" of {arms:d} arms on the '
        'crossed pool "{a}" and "{b}"'
    )
)
def with_pool(ctx: Ctx, name: str, arms: int, a: str, b: str) -> None:
    ctx.name = name
    ctx.pool = crossed(a, b)
    ctx.write_spec(arms=arms, customers=ctx.pool)


@when(parsers.parse('it is loaded for the profile "{profile}"'))
def loaded_for(ctx: Ctx, profile: str) -> None:
    settings = ctx.settings()
    found = load_cfrontier(
        spec_path(settings, ctx.name), ctx.name, models=settings.workspace.models, profile=profile
    )
    assert isinstance(found, tuple), found
    ctx.refusal = " ".join(p.render() for p in found)


@when(parsers.parse('the spec\'s pool changes to "{member}" alone and it runs again'))
def pool_changes(ctx: Ctx, member: str) -> None:
    ctx.write_spec(arms=2, customers={"pool": [member], "mode": "fixed"})
    try:
        ctx.synthetic(ctx.data, at=None)
    except CfRefusedError as error:
        ctx.refusal = str(error)


@given(
    parsers.parse(
        'a configuration frontier "{name}" of {arms:d} arms on {tasks:d} held-out tasks on the '
        'crossed pool "{a}" and "{b}"'
    )
)
def stack_spec_pooled(ctx: Ctx, name: str, arms: int, tasks: int, a: str, b: str) -> None:
    ctx.name = name
    ctx.write_spec(arms=arms, cap=tasks, limit=tasks, block=tasks, customers=crossed(a, b))


@then("every held-out episode started on its task's drawn member, and each play records it")
def on_drawn_member(ctx: Ctx) -> None:
    assert ctx.result is not None, ctx.refusal
    registration = ctx.result.state.registration
    assert registration is not None
    (agent,) = registration.agents
    assert set(agent.members) == {"alpha", "beta"}
    held_out = [s for s in starts(ctx) if s.round is None]
    assert held_out
    assert all(s.customer_member == agent.member(s.task_id) for s in held_out)
    plays = [p for b in ctx.result.state.blocks for p in b.plays]
    assert all(p.member == agent.member(p.task_id) for p in plays)
    sessions = [s for s in ctx.fakes.sessions.values() if s.get("customer_model")]
    roles = {s["customer_model"]["role"] for s in sessions}
    assert {"customer.retail@alpha", "customer.retail@beta"} <= roles, roles


@then("the report shows success per member")
def report_per_member(ctx: Ctx) -> None:
    assert ctx.result is not None
    text = ctx.result.report.markdown
    assert "### Per simulator" in text
    assert "| alpha | beta |" in text
