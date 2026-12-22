"""Step definitions for features/parallel_rounds.feature (design note 130 §9). Offline: the job
client is a fake that holds each episode until the others it may run beside have started."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile
from habitat_core.learning import HarnessRequest, JobResult, LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.shell.gepa_round import EpisodeAdapter
from habitat_learn.shell.harness_round import HarnessEvaluator

from .archives import ACTIVE, HARNESS, scored_job

scenarios("parallel_rounds.feature")

# How long an episode waits for company before it finishes alone.
LINGER = 0.3


class CountingJobs:
    """Each episode stays in flight for a moment, so episodes that may overlap do; it passes
    tasks with an odd id and records the most episodes in flight at once."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.in_flight = 0
        self.most = 0

    def _play(self, task: LearnTask) -> JobResult:
        with self.lock:
            self.in_flight += 1
            self.most = max(self.most, self.in_flight)
        time.sleep(LINGER)
        with self.lock:
            self.in_flight -= 1
        return scored_job(task.task_id, task.split, "pass" if int(task.task_id) % 2 else "fail")

    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        return self._play(task)


class Ctx:
    def __init__(self) -> None:
        self.jobs = CountingJobs()
        self.tasks: list[LearnTask] = []
        self.scores: list[float] = []
        self.logged: list[str] = []
        self.ledger_order: list[str] = []
        self.evaluator: HarnessEvaluator | None = None


def train(ids: str) -> list[LearnTask]:
    names = [i.strip().strip('"') for i in ids.replace(" and ", ", ").split(",")]
    return [LearnTask(department="retail", task_id=n, split="train") for n in names]


@given("a job client that counts the episodes in flight", target_fixture="ctx")
def counting() -> Ctx:
    return Ctx()


@when(parsers.parse("an adapter allowing {parallel:d} {unit} at once evaluates train tasks {ids}"))
def adapter_evaluates(ctx: Ctx, parallel: int, unit: str, ids: str) -> None:
    ctx.tasks = train(ids)
    adapter = EpisodeAdapter(ACTIVE, ctx.jobs, log=ctx.logged.append, parallel=parallel)  # type: ignore[arg-type]
    batch = adapter.evaluate(ctx.tasks, {"resolve": "Follow the policy."})
    ctx.scores = list(batch.scores)
    ctx.ledger_order = [task for _, task in adapter.ledger.costs]


@then(parsers.parse("at most {n:d} episode was in flight"))
def at_most(ctx: Ctx, n: int) -> None:
    assert ctx.jobs.most <= n, ctx.jobs.most


@then(parsers.parse("{n:d} episodes were in flight together"))
def together(ctx: Ctx, n: int) -> None:
    assert ctx.jobs.most == n, ctx.jobs.most


@then("the scores come back in the batch's order")
def in_order(ctx: Ctx) -> None:
    assert ctx.scores == [1.0 if int(t.task_id) % 2 else 0.0 for t in ctx.tasks]


@then("the ledger and the log hold the episodes in the batch's order")
def bookkeeping_in_order(ctx: Ctx) -> None:
    ids = [t.task_id for t in ctx.tasks]
    assert [key.split("/")[2] for key in ctx.ledger_order] == ids, ctx.ledger_order
    assert [line.split(" ")[4] for line in ctx.logged] == ids, ctx.logged


@when(
    parsers.parse("a harness evaluator scores train tasks {ids} from {threads:d} threads at once")
)
def harness_scores(ctx: Ctx, ids: str, threads: int) -> None:
    ctx.tasks = train(ids)
    active = HarnessProfile(agent="ava", harness=HARNESS)
    request = HarnessRequest(
        agent="ava",
        round="h1",
        active=active,
        envelope=HarnessEnvelope(),
        train=tuple(ctx.tasks),
        validation=(LearnTask(department="retail", task_id="9", split="validation"),),
        budget=8,
        reflection=ModelEndpoint(
            role="reflect.gepa", model="scripted", base_url="http://x", governed=False
        ),
        jobs_url="http://jobs.invalid",
    )
    ctx.evaluator = HarnessEvaluator(request, ctx.jobs, log=lambda _: None)
    text = active.settings.model_dump_json()
    evaluator = ctx.evaluator
    with ThreadPoolExecutor(max_workers=threads) as pool:
        list(pool.map(lambda task: evaluator(text, task), ctx.tasks))


@then(parsers.parse("it counted {n:d} episodes and its ledger holds {m:d} costs"))
def counted(ctx: Ctx, n: int, m: int) -> None:
    assert ctx.evaluator is not None
    assert ctx.jobs.most > 1, "the episodes did not overlap"
    assert ctx.evaluator.episodes == n
    assert len(ctx.evaluator.ledger.costs) == m
