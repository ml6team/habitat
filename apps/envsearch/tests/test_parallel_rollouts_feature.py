"""Step definitions for features/parallel_rollouts.feature (design note 137). The job API is an
httpx mock that holds every episode until the expected number are in flight; a barrier with a
timeout fails the scenario when they never are."""

import threading
from typing import Any

import httpx
import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import Message, TaskRef
from habitat_core.environment import EnvVariant
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, GradeReport
from habitat_core.learning import JobRequest, JobResult
from habitat_core.reward import Reward
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_envsearch.core.search import RolloutDigest, Rollouts
from habitat_envsearch.shell.jobs import JobError, JobsEvaluator
from habitat_envsearch.shell.run import baselines

scenarios("parallel_rollouts.feature")

CONTEXT = AgentContext(agent="ana", harness="habitat.dspy_react", instructions={"resolve": "Help."})
WAIT = 10.0


class Ctx:
    def __init__(self) -> None:
        self.barrier: threading.Barrier | None = None
        self.peak = 0
        self.flying = 0
        self.lock = threading.Lock()
        self.rollouts: Rollouts | None = None
        self.order: list[str] = []
        # Design note 156 (B156.16): how often each seed's episode is answered with a 500, and
        # how often each seed was asked.
        self.errors: dict[int, int] = {}
        self.asked: dict[int, int] = {}
        self.failed: Exception | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def result(task_id: str, seed: int) -> JobResult:
    record = EpisodeRecord(
        session_id=f"s{seed}", task=TaskRef(id=task_id, department="shop", split="train"),
        pack="shop", domain="shop", seed=seed, counterpart="simulator",
        transcript=(Message(role="customer", content="Please cancel order o1."),),
        calls=(), initial="d0", final="d0", termination="customer_stop",
    )  # fmt: skip
    grade = GradeReport(outcome="fail", basis=("DB",), initial="d0", reported_final="d0")
    archive = EpisodeArchive(
        episode_id=f"e{seed}", agent="ana", governed=False, record=record, grade=grade
    )
    return JobResult(
        episode_id=archive.episode_id, context="sha256:c", split="train", outcome="fail",
        reward=Reward(score=0.0, reasons=()), handed_off=False, tokens=10, archive=archive,
    )  # fmt: skip


def held(ctx: Ctx) -> None:
    with ctx.lock:
        ctx.flying += 1
        ctx.peak = max(ctx.peak, ctx.flying)
    assert ctx.barrier is not None
    ctx.barrier.wait(WAIT)
    with ctx.lock:
        ctx.flying -= 1


@given(parsers.parse("a job API that answers an episode only once {n:d} are in flight"))
def job_api(ctx: Ctx, n: int) -> None:
    ctx.barrier = threading.Barrier(n)


@when(parsers.parse("{k:d} rollouts of a variant are asked for from seed {start:d}"))
def asked(ctx: Ctx, k: int, start: int) -> None:
    if ctx.errors:
        variant = EnvVariant(department="shop", task_id="3", rules="a rule")
        ctx.rollouts = _flaky(ctx).rollouts("3", variant, k, "designer", start)
        return

    def handle(request: httpx.Request) -> httpx.Response:
        body = JobRequest.model_validate_json(request.content)
        held(ctx)
        return httpx.Response(200, content=result(body.task_id, body.seed).model_dump_json())

    client = httpx.Client(base_url="http://jobs", transport=httpx.MockTransport(handle))
    evaluator = JobsEvaluator(
        "http://jobs", "t", department="shop", context=CONTEXT, verdict="replay", client=client
    )
    variant = EnvVariant(department="shop", task_id="3", rules="a rule")
    ctx.rollouts = evaluator.rollouts("3", variant, k, "designer", start)


@then(parsers.parse("all {n:d} were in flight at once"))
def at_once(ctx: Ctx, n: int) -> None:
    assert ctx.peak == n


@then(parsers.parse("the rollouts are in seed order {a:d}, {b:d}, {c:d}"))
def seed_order(ctx: Ctx, a: int, b: int, c: int) -> None:
    assert ctx.rollouts is not None
    assert [d.seed for d in ctx.rollouts.digests] == [a, b, c]


class Holding:
    """An evaluator whose baseline rollouts each wait for the others."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx

    def rollouts(self, task_id: str, variant: Any, k: int, tag: str, start: int = 0) -> Rollouts:
        held(self.ctx)
        return Rollouts(
            digests=tuple(
                RolloutDigest(seed=s, passed=False, gradable=True, actions=(), opening=task_id)
                for s in range(start, start + k)
            )
        )


@given(parsers.parse("an evaluator that answers a baseline only once {n:d} targets are asking"))
def holding(ctx: Ctx, n: int) -> None:
    ctx.barrier = threading.Barrier(n)


@when(parsers.parse('the baselines of targets "{a}", "{b}" and "{c}" are played'))
def played(ctx: Ctx, a: str, b: str, c: str) -> None:
    found = baselines(Holding(ctx), (a, b, c), 2)  # type: ignore[arg-type]
    ctx.order = [found[t].digests[0].opening for t in found]


@then(parsers.parse("all {n:d} targets were asking at once"))
def asking(ctx: Ctx, n: int) -> None:
    assert ctx.peak == n


@then(parsers.parse("the baselines are in the targets' order {a}, {b}, {c}"))
def target_order(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert ctx.order == [a, b, c]


# --- Design note 156 (B156.16): one more play after a server error ---------------------------

LOST = '{"detail":"closing the session failed (404): {\\"detail\\":\\"no session \'6f9d\'\\"}"}'


@given(
    "a job API that answers seed 3's first episode with a server error, a session lost by a "
    "restarted environment"
)
def lost_once(ctx: Ctx) -> None:
    ctx.errors = {3: 1}


@given("a job API that answers seed 3's episodes with a server error every time")
def lost_always(ctx: Ctx) -> None:
    ctx.errors = {3: 99}


def _flaky(ctx: Ctx) -> JobsEvaluator:
    def handle(request: httpx.Request) -> httpx.Response:
        body = JobRequest.model_validate_json(request.content)
        with ctx.lock:
            ctx.asked[body.seed] = ctx.asked.get(body.seed, 0) + 1
            failing = ctx.errors.get(body.seed, 0) > 0
            if failing:
                ctx.errors[body.seed] -= 1
        if failing:
            return httpx.Response(500, content=LOST)
        return httpx.Response(200, content=result(body.task_id, body.seed).model_dump_json())

    client = httpx.Client(base_url="http://jobs", transport=httpx.MockTransport(handle))
    return JobsEvaluator(
        "http://jobs", "t", department="shop", context=CONTEXT, verdict="replay", client=client,
        retry_seconds=0.0,
    )  # fmt: skip


@when(
    parsers.parse(
        "{k:d} rollouts of a variant are asked for from seed {start:d}, expecting a failure"
    )
)
def asked_failing(ctx: Ctx, k: int, start: int) -> None:
    variant = EnvVariant(department="shop", task_id="3", rules="a rule")
    with pytest.raises(JobError) as raised:
        _flaky(ctx).rollouts("3", variant, k, "designer", start)
    ctx.failed = raised.value


@then("seed 3's episode was asked twice and the others once")
def asked_twice(ctx: Ctx) -> None:
    assert ctx.asked == {2: 1, 3: 2, 4: 1}


@then("the search failed naming the server error, after seed 3's episode was asked twice")
def failed_after_two(ctx: Ctx) -> None:
    assert ctx.failed is not None
    assert "failed (500)" in str(ctx.failed)
    assert ctx.asked[3] == 2
