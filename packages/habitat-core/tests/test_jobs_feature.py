"""Step definitions for features/jobs.feature (design note 037), and B037.9 as a property."""

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st
from pytest_bdd import given, scenarios, then, when

from habitat_core.events import Actor
from habitat_core.jobs import (
    CancelRequested,
    ImproveJob,
    Job,
    JobFinished,
    JobLog,
    JobPayload,
    JobStarted,
    JobSubmitted,
    MatrixJob,
    PauseRequested,
    ResumeRequested,
    TownJob,
    append_job,
    capacity_of,
    check_jobs,
    expand_allocation,
    fold_jobs,
    make_job,
    runnable,
)
from habitat_core.workspace import Workspace
from tests.workspaces import reference_workspace

scenarios("jobs.feature")

T0 = datetime(2026, 10, 8, 20, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="jonas")
ORCHESTRATOR = Actor(kind="system", id="orchestrator")


class Ctx:
    def __init__(self) -> None:
        self.workspace: Workspace = reference_workspace()
        self.log: JobLog = ()
        self.jobs: dict[str, Job] = {}
        self.now = T0
        self.chosen: tuple[str, ...] = ()
        self.expanded: tuple[Job, ...] = ()
        self.argv: tuple[str, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def add(ctx: Ctx, payload: JobPayload, actor: Actor = ORCHESTRATOR) -> None:
    ctx.log = append_job(ctx.log, at=ctx.now, actor=actor, payload=payload)
    assert check_jobs(ctx.log) == ()


def submit(ctx: Ctx, name: str, spec: TownJob | MatrixJob, **kw: object) -> Job:
    job = make_job(
        spec,
        workspace=ctx.workspace,
        workspace_path="examples/commerce-demo",
        profile="local_fast",
        direct=True,
        salt=name,
        **kw,  # type: ignore[arg-type]
    )
    ctx.jobs[name] = job
    add(ctx, JobSubmitted(job=job), PERSON)
    return job


def start(ctx: Ctx, name: str, attempt: int = 1) -> None:
    add(ctx, JobStarted(job=ctx.jobs[name].id, attempt=attempt, pid=100, orchestrator="o1"))


def choose(ctx: Ctx) -> None:
    ctx.chosen = runnable(fold_jobs(ctx.log), ctx.now, capacity_of(ctx.workspace))


def names(ctx: Ctx) -> set[str]:
    by_id = {j.id: n for n, j in ctx.jobs.items()}
    return {by_id[i] for i in ctx.chosen}


def status(ctx: Ctx, name: str) -> str:
    view = fold_jobs(ctx.log).get(ctx.jobs[name].id)
    assert view is not None
    return view.status


@given("Ollama with one slot and a running live town day on it")
def ollama_busy(ctx: Ctx) -> None:
    assert capacity_of(ctx.workspace)["ollama"] == 1
    submit(ctx, "live", TownJob(regime="dispatcher", executor="live", run="town-live"))
    start(ctx, "live")


@given("a queued score matrix on Ollama and a queued synthetic town day")
def queued_two(ctx: Ctx) -> None:
    assert submit(ctx, "matrix", MatrixJob()).claims == ("ollama",)
    assert submit(ctx, "synthetic", TownJob(regime="fixed", run="town-s")).claims == ()


@when("the runnable jobs are chosen")
def chosen(ctx: Ctx) -> None:
    choose(ctx)


@then("only the synthetic town day is runnable")
def only_synthetic(ctx: Ctx) -> None:
    assert names(ctx) == {"synthetic"}


@given("a queued experiment arm that needs a queued matrix")
def arm_needs_matrix(ctx: Ctx) -> None:
    matrix = submit(ctx, "matrix", MatrixJob(), max_attempts=1)
    submit(
        ctx, "arm", TownJob(regime="fixed", executor="matrix", run="arm-run"), needs=(matrix.id,)
    )


@then("the arm is not runnable")
def arm_waits(ctx: Ctx) -> None:
    assert "arm" not in names(ctx)


@when("the matrix fails for the last time")
def matrix_fails(ctx: Ctx) -> None:
    start(ctx, "matrix")
    add(ctx, JobFinished(job=ctx.jobs["matrix"].id, attempt=1, outcome="failed", exit_code=1))


@then("the arm is blocked")
def arm_blocked(ctx: Ctx) -> None:
    assert status(ctx, "matrix") == "failed"
    assert status(ctx, "arm") == "blocked"


@given("two queued town days on the same run")
def same_run(ctx: Ctx) -> None:
    submit(ctx, "a", TownJob(regime="fixed", run="shared"))
    submit(ctx, "b", TownJob(regime="dispatcher", run="shared"))


@then("exactly one of them is runnable")
def exactly_one(ctx: Ctx) -> None:
    assert names(ctx) == {"a"}


@given("a paused job and a cancelled job")
def paused_and_cancelled(ctx: Ctx) -> None:
    submit(ctx, "paused", TownJob(regime="fixed", run="p"))
    submit(ctx, "cancelled", TownJob(regime="fixed", run="c"))
    add(ctx, PauseRequested(job=ctx.jobs["paused"].id), PERSON)
    add(ctx, CancelRequested(job=ctx.jobs["cancelled"].id), PERSON)


@then("neither is runnable")
def neither(ctx: Ctx) -> None:
    assert names(ctx) == set()


@when("the paused job is resumed")
def resume_paused(ctx: Ctx) -> None:
    add(ctx, ResumeRequested(job=ctx.jobs["paused"].id), PERSON)
    add(ctx, ResumeRequested(job=ctx.jobs["cancelled"].id), PERSON)
    choose(ctx)


@then("it is runnable")
def paused_runnable(ctx: Ctx) -> None:
    assert names(ctx) == {"paused"}


@given("a score matrix on Ollama queued after it")
def matrix_after(ctx: Ctx) -> None:
    ctx.now += timedelta(minutes=1)
    submit(ctx, "matrix", MatrixJob())


@when("the live town day is interrupted")
def live_interrupted(ctx: Ctx) -> None:
    add(ctx, JobFinished(job=ctx.jobs["live"].id, attempt=1, outcome="interrupted"))


@then("nothing is runnable")
def nothing_runnable(ctx: Ctx) -> None:
    assert ctx.chosen == ()


@when("its wait is over and the runnable jobs are chosen")
def wait_over(ctx: Ctx) -> None:
    ctx.now += timedelta(seconds=11)
    choose(ctx)


@then("only the live town day is runnable")
def only_live(ctx: Ctx) -> None:
    assert names(ctx) == {"live"}


@given("a job with three attempts")
def three_attempts(ctx: Ctx) -> None:
    submit(ctx, "job", TownJob(regime="fixed", run="r"), max_attempts=3)


def finish(ctx: Ctx, outcome: str, attempt: int) -> None:
    start(ctx, "job", attempt)
    add(ctx, JobFinished(job=ctx.jobs["job"].id, attempt=attempt, outcome=outcome, exit_code=1))  # type: ignore[arg-type]


@when("it fails once")
def fails_once(ctx: Ctx) -> None:
    finish(ctx, "failed", 1)


@then("it is queued again and not runnable before its backoff has passed")
def backs_off(ctx: Ctx) -> None:
    assert status(ctx, "job") == "queued"
    ctx.now = T0 + timedelta(seconds=29)
    choose(ctx)
    assert names(ctx) == set()
    ctx.now = T0 + timedelta(seconds=31)
    choose(ctx)
    assert names(ctx) == {"job"}


@when("it is interrupted")
def interrupted(ctx: Ctx) -> None:
    finish(ctx, "interrupted", 2)


@then("it is queued again with the same attempts left")
def same_attempts(ctx: Ctx) -> None:
    view = fold_jobs(ctx.log).get(ctx.jobs["job"].id)
    assert view is not None
    assert view.status == "queued"
    assert view.attempts == 1
    assert view.interruptions == 1


@when("it fails twice more")
def fails_twice(ctx: Ctx) -> None:
    finish(ctx, "failed", 3)
    finish(ctx, "failed", 4)


@then("it has failed for good")
def failed_for_good(ctx: Ctx) -> None:
    assert status(ctx, "job") == "failed"


@given("the reference allocation experiment with three arms and three seeds")
def allocation(ctx: Ctx) -> None:
    ctx.expanded = expand_allocation(
        "allocation",
        {"fixed": "fixed", "dispatcher": "dispatcher", "self_organised": "self_organised"},
        (0, 1, 2),
        MatrixJob(tasks=3, k=2),
        workspace=ctx.workspace,
        workspace_path="examples/commerce-demo",
        profile="local_fast",
        direct=True,
        planner="model",
        salt="s",
    )


@when("it is expanded into jobs")
def expanded(ctx: Ctx) -> None:
    assert ctx.expanded


@then("there is one matrix job and nine arm jobs, each arm needing the matrix")
def matrix_and_arms(ctx: Ctx) -> None:
    matrix, *arms = ctx.expanded
    assert matrix.spec.kind == "matrix"
    assert len(arms) == 9
    assert all(a.needs == (matrix.id,) for a in arms)
    assert len({a.run for a in arms}) == 9
    # Only the self-organised arms plan with a model; the others need no model slot.
    assert {a.run for a in arms if a.claims} == {
        f"exp-allocation-self_organised-s{s}" for s in (0, 1, 2)
    }


@hypothesis_settings(max_examples=60, deadline=None)
@hypothesis_given(st.lists(st.integers(min_value=0, max_value=5), min_size=1, max_size=40))
def test_b037_9_running_jobs_never_exceed_capacity(script: list[int]) -> None:
    """Start only what `runnable` allows; finish jobs in any order; capacity always holds."""
    workspace = reference_workspace()
    log: JobLog = ()
    now = T0
    specs = [
        TownJob(regime="dispatcher", executor="live", run=f"live-{i}") if i % 2 else MatrixJob()
        for i in range(6)
    ]
    for i, spec in enumerate(specs):
        job = make_job(spec, workspace=workspace, workspace_path="w", profile="local_fast",
                       direct=True, salt=str(i))  # fmt: skip
        log = append_job(log, at=now, actor=PERSON, payload=JobSubmitted(job=job))
    for choice in script:
        state = fold_jobs(log)
        for job_id in runnable(state, now, capacity_of(workspace)):
            view = state.get(job_id)
            assert view is not None
            log = append_job(log, at=now, actor=ORCHESTRATOR, payload=JobStarted(
                job=job_id, attempt=view.attempts + 1, pid=1, orchestrator="o"))  # fmt: skip
        running = [v for v in fold_jobs(log).jobs if v.status == "running"]
        assert sum(1 for v in running if "ollama" in v.job.claims) <= 1
        assert len({v.job.run for v in running}) == len(running)
        if running:
            done = running[choice % len(running)]
            outcome = ("succeeded", "failed", "interrupted")[choice % 3]
            log = append_job(log, at=now, actor=ORCHESTRATOR, payload=JobFinished(
                job=done.job.id, attempt=done.attempt, outcome=outcome, exit_code=0))  # fmt: skip
        now += timedelta(minutes=10)
        assert check_jobs(log) == ()
        assert fold_jobs(log) == fold_jobs(tuple(log))


def test_an_improve_job_without_a_validation_limit_keeps_its_hash() -> None:
    """Jobs submitted before Phase 5 serialise as they did (design note 042); the kind is
    read-only since note 121, and a recorded log keeps its hashes."""
    spec = ImproveJob(kind="improve_context", agent="ava", budget=24)
    assert "validation_limit" not in spec.model_dump(mode="json")
