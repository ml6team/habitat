"""Step definitions for features/improve.feature (design note 023). Offline: fake services
behind the job API, and a scripted learner that calls the job API over HTTP."""

from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome, Usage
from habitat_core.events import CandidateEvaluated, CandidateProposed, EpisodeStarted
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobResult,
    ProposedContext,
    ProposedHarness,
)
from habitat_core.registry import active_artefact, registry
from habitat_core.splits import SplitLock, sealed_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.gate import reward_policy
from habitat_control.shell.improve import Round, improve_context, improve_harness
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.runner import manifest, run_episode

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REFERENCE,
    REGISTRY,
    FakeServices,
    copy_reference,
    settings_for,
)

scenarios("improve.feature")

RUN = "commerce-demo"
TOKEN = "round-token"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
BETTER = "Follow the policy. Quote order ids with their #."


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.response: Any = None
        self.client: TestClient | None = None
        self.learner_best = 1
        self.round: Round | None = None
        # Design note 100: what the scripted learner reports its models used.
        self.learner_usage: tuple[Usage, ...] = ()

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a job API for agent "{agent}"'))
def job_api(ctx: Ctx, agent: str) -> None:
    settings = ctx.settings()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, agent), token=TOKEN,
        reward=reward_policy(settings), ledger=Ledger(), client=ctx.fakes.client,
    )  # fmt: skip
    ctx.client = TestClient(app)


def sealed_retail_task() -> str:
    lock = SplitLock.model_validate_json(
        (REFERENCE / "constitution" / "splits.lock.json").read_text()
    )
    sealed = set(lock.departments["retail"].test)
    return next(str(i) for i in range(200) if sealed_digest("retail", str(i)) in sealed)


def api(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@when("a job asks for a sealed retail task")
def sealed_job(ctx: Ctx) -> None:
    body = {
        "department": "retail",
        "task_id": sealed_retail_task(),
        "context": SEED.model_dump(mode="json"),
    }
    ctx.response = api(ctx).post(
        "/jobs/episodes", json=body, headers={"authorization": f"Bearer {TOKEN}"}
    )


@then("it is refused saying sealed tasks run only through the gate")
def refused_sealed(ctx: Ctx) -> None:
    assert ctx.response.status_code == 403
    assert "only through the gate" in ctx.response.text


@then("no service was called")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fakes.calls == []


@when("a job arrives without the token")
def no_token(ctx: Ctx) -> None:
    body = {"department": "retail", "task_id": "1", "context": SEED.model_dump(mode="json")}
    ctx.response = api(ctx).post("/jobs/episodes", json=body)


@then("it is refused as unauthorised")
def unauthorised(ctx: Ctx) -> None:
    assert ctx.response.status_code == 401


@when("the learner asks for its tasks")
def tasks(ctx: Ctx) -> None:
    ctx.response = api(ctx).get("/jobs/tasks", headers={"authorization": f"Bearer {TOKEN}"})


@then("it receives train and validation tasks of retail and airline")
def train_and_validation(ctx: Ctx) -> None:
    found = ctx.response.json()
    assert {t["department"] for t in found["train"]} == {"retail", "airline"}
    assert {t["department"] for t in found["validation"]} == {"retail", "airline"}


@then("no sealed task")
def none_sealed(ctx: Ctx) -> None:
    lock = SplitLock.model_validate_json(
        (REFERENCE / "constitution" / "splits.lock.json").read_text()
    )
    found = ctx.response.json()
    for task in (*found["train"], *found["validation"]):
        assert (
            sealed_digest(task["department"], task["task_id"])
            not in lock.departments[task["department"]].test
        )


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seed_active(ctx: Ctx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


def behaves(passes: bool, handoff: bool = False):  # type: ignore[no-untyped-def]
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        if resolve == BETTER:
            return ("pass" if passes else "fail"), handoff
        return "fail", False

    return behaviour


@given(
    parsers.parse(
        'a learner that evaluates the seed and one candidate on validation task "{task}" '
        "and proposes the candidate"
    )
)
def learner_proposes(ctx: Ctx, task: str) -> None:
    ctx.fakes.behaviour = behaves(passes=True)


@given("a learner whose candidate scores no higher than the seed on validation")
def learner_no_gain(ctx: Ctx) -> None:
    ctx.fakes.behaviour = behaves(passes=False)
    ctx.learner_best = 0


@given(parsers.parse('a training reward with the loophole "{loophole}"'))
def loophole(ctx: Ctx, loophole: str) -> None:
    path = ctx.root / "constitution" / "reward.yaml"
    reward = yaml.safe_load(path.read_text())
    reward["loopholes"] = [loophole]
    path.write_text(yaml.safe_dump(reward))


@given(
    parsers.parse('a learner whose candidate hands off on validation task "{task}" and fails it')
)
def learner_hands_off(ctx: Ctx, task: str) -> None:
    ctx.fakes.behaviour = behaves(passes=False, handoff=True)


def scripted_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    def learner(request: ContextRequest, token: str) -> ContextResult:
        headers = {"authorization": f"Bearer {token}"}
        candidate = request.active.model_copy(
            update={"instructions": {**request.active.instructions, "resolve": BETTER}}
        )
        scores: list[float] = []
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for context in (request.active, candidate):
                body = {
                    "department": "retail",
                    "task_id": "7",
                    "context": context.model_dump(mode="json"),
                }
                response = http.post("/jobs/episodes", json=body, headers=headers)
                assert response.status_code == 200, response.text
                scores.append(JobResult.model_validate(response.json()).reward.score)
        return ContextResult(
            candidates=(
                ProposedContext(
                    instructions={"resolve": request.active.instructions["resolve"]},
                    parents=(),
                    validation=scores[0],
                ),
                ProposedContext(
                    instructions={"resolve": BETTER}, parents=(0,), validation=scores[1]
                ),
            ),
            best=ctx.learner_best,
            episodes=2,
            usage=ctx.learner_usage,
        )

    return learner


@given(parsers.parse('the learner reports {calls:d} calls of its reflection model on "{role}"'))
def learner_reports_usage(ctx: Ctx, calls: int, role: str) -> None:
    ctx.learner_usage = (
        Usage(
            role=role, calls=calls, input_tokens=9000, cached_input_tokens=1200,
            output_tokens=700,
        ),
    )  # fmt: skip


@then(parsers.parse('the round carries the learner\'s usage on "{role}"'))
def round_usage(ctx: Ctx, role: str) -> None:
    assert ctx.round is not None
    assert ctx.round.usage == ctx.learner_usage
    assert [u.role for u in ctx.round.usage] == [role]


@when(parsers.parse('a context round runs for "{agent}"'))
def round_runs(ctx: Ctx, agent: str) -> None:
    ctx.round = improve_context(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=scripted_learner(ctx),
        budget=12, client=ctx.fakes.client,
    )  # fmt: skip


def candidate_id() -> str:
    return context_id(SEED.model_copy(update={"instructions": {**DEFAULTS, "resolve": BETTER}}))


@then(parsers.parse('the run\'s log holds two episodes on task "{task}", one per context'))
def two_episodes(ctx: Ctx, task: str) -> None:
    started = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, EpisodeStarted) and e.payload.task_id == task
    ]
    assert sorted(s.context or "" for s in started) == sorted([context_id(SEED), candidate_id()])


@then("the candidate is registered and proposed with the seed as its parent")
def proposed(ctx: Ctx) -> None:
    proposals = [e.payload for e in ctx.loaded().log if isinstance(e.payload, CandidateProposed)]
    assert [(p.candidate, p.parent, p.improver) for p in proposals] == [
        (candidate_id(), context_id(SEED), "gepa")
    ]


@then(parsers.parse('the seed is still the active context of "{agent}"'))
def still_seed(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.loaded().log), agent, "context") == context_id(SEED)


@then("no candidate is put forward for the gate")
def nothing_forward(ctx: Ctx) -> None:
    assert ctx.round is not None
    assert ctx.round.best is None


@then(
    parsers.parse(
        "the candidate's validation evaluation has proxy {proxy:f} and verified {verified:f}"
    )
)
def proxy_verified(ctx: Ctx, proxy: float, verified: float) -> None:
    evaluated = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, CandidateEvaluated)
        and e.payload.candidate == candidate_id()
        and e.payload.split == "validation"
    ]
    assert [(e.proxy, e.verified) for e in evaluated] == [(proxy, verified)]


# --- Harness jobs and rounds (design notes 040 and 042) -------------------------------------

SEED_PROFILE = HarnessProfile(agent="ava", harness=HARNESS)
REPAIRED = HarnessSettings.model_validate({"middleware": ["argument_repair", "loop_guard"]})


def job_with_profile(ctx: Ctx, task: str, profile: HarnessProfile) -> None:
    body = {"department": "retail", "task_id": task, "profile": profile.model_dump(mode="json")}
    ctx.response = api(ctx).post(
        "/jobs/episodes", json=body, headers={"authorization": f"Bearer {TOKEN}"}
    )


@when(parsers.parse('a job asks for train task "{task}" with a profile of "{owner}"'))
def foreign_profile(ctx: Ctx, task: str, owner: str) -> None:
    ctx.fakes.calls.clear()
    job_with_profile(ctx, task, SEED_PROFILE.model_copy(update={"agent": owner}))


@when(
    parsers.parse(
        'a job asks for train task "{task}" with a profile that sets the step limit to {steps:d}'
    )
)
def wide_profile(ctx: Ctx, task: str, steps: int) -> None:
    ctx.fakes.calls.clear()
    settings = HarnessSettings(max_steps=steps)
    job_with_profile(ctx, task, SEED_PROFILE.model_copy(update={"settings": settings}))


@then(parsers.parse('it is refused naming "{text}"'))
def refused_naming(ctx: Ctx, text: str) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert text in ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert not any(call.endswith("/sessions") for call in ctx.fakes.calls), ctx.fakes.calls


def repaired_passes(passes: bool):  # type: ignore[no-untyped-def]
    def behaviour(settings: dict[str, Any], department: str, task: str) -> tuple[Outcome, bool]:
        repaired = "argument_repair" in (settings.get("middleware") or [])
        return ("pass" if repaired and passes else "fail"), False

    return behaviour


@given(
    parsers.parse(
        "a harness learner that evaluates the seed profile and one candidate on validation task "
        '"{task}" and proposes the candidate'
    )
)
def harness_learner_proposes(ctx: Ctx, task: str) -> None:
    ctx.fakes.harness_behaviour = repaired_passes(passes=True)


@given("a harness learner whose candidate scores no higher than the seed profile on validation")
def harness_learner_no_gain(ctx: Ctx) -> None:
    ctx.fakes.harness_behaviour = repaired_passes(passes=False)
    ctx.learner_best = 0


def scripted_harness_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    """Sends no context, as the real harness learner does: control runs the active one."""

    def learner(request: HarnessRequest, token: str) -> HarnessResult:
        headers = {"authorization": f"Bearer {token}"}
        candidate = request.active.model_copy(update={"settings": REPAIRED})
        scores: list[float] = []
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for profile in (request.active, candidate):
                body = {
                    "department": "retail",
                    "task_id": "7",
                    "context": None,
                    "profile": profile.model_dump(mode="json"),
                }
                response = http.post("/jobs/episodes", json=body, headers=headers)
                assert response.status_code == 200, response.text
                scores.append(JobResult.model_validate(response.json()).reward.score)
        return HarnessResult(
            candidates=(
                ProposedHarness(settings=request.active.settings, parents=(), validation=scores[0]),
                ProposedHarness(settings=REPAIRED, parents=(0,), validation=scores[1]),
            ),
            best=ctx.learner_best,
            episodes=2,
            usage=ctx.learner_usage,
        )

    return learner


@when(parsers.parse('a harness round runs for "{agent}"'))
def harness_round_runs(ctx: Ctx, agent: str) -> None:
    ctx.round = improve_harness(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=scripted_harness_learner(ctx),
        budget=12, client=ctx.fakes.client,
    )  # fmt: skip


def candidate_profile_id() -> str:
    return profile_id(SEED_PROFILE.model_copy(update={"settings": REPAIRED}))


@then(
    parsers.parse(
        'the run\'s log holds two episodes on task "{task}", one per profile, both with the '
        "seed context"
    )
)
def two_profile_episodes(ctx: Ctx, task: str) -> None:
    started = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, EpisodeStarted) and e.payload.task_id == task
    ]
    assert sorted(s.harness or "" for s in started) == sorted(
        [profile_id(SEED_PROFILE), candidate_profile_id()]
    )
    assert {s.context for s in started} == {context_id(SEED)}


@then(
    parsers.parse(
        'the candidate profile is registered and proposed by "{improver}" with the seed profile '
        "as its parent"
    )
)
def profile_proposed(ctx: Ctx, improver: str) -> None:
    proposals = [e.payload for e in ctx.loaded().log if isinstance(e.payload, CandidateProposed)]
    assert [(p.layer, p.candidate, p.parent, p.improver) for p in proposals] == [
        ("harness", candidate_profile_id(), profile_id(SEED_PROFILE), improver)
    ]


@then(
    parsers.parse(
        'each evaluated profile has a validation evaluation with the layer "{layer}" and its tokens'
    )
)
def profile_evaluations(ctx: Ctx, layer: str) -> None:
    evaluated = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, CandidateEvaluated) and e.payload.split == "validation"
    ]
    assert sorted(e.candidate for e in evaluated) == sorted(
        [profile_id(SEED_PROFILE), candidate_profile_id()]
    )
    assert {e.layer for e in evaluated} == {layer}
    assert all(e.tokens == 100 for e in evaluated)


@then(parsers.parse('the seed harness is still the active harness of "{agent}"'))
def seed_harness_active(ctx: Ctx, agent: str) -> None:
    found = active_artefact(registry(ctx.loaded().log), agent, "harness")
    assert found == profile_id(SEED_PROFILE)
