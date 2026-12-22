"""Step definitions for features/jobs_waiting.feature (design note 161)."""

from datetime import UTC, datetime, timedelta

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_core.events import Actor
from habitat_core.jobs import (
    EXPIRED_REASON,
    CancelRequested,
    Job,
    JobFinished,
    JobLog,
    JobPayload,
    JobStarted,
    JobSubmitted,
    JobView,
    JobWaitExpired,
    JobWaiting,
    LabJob,
    MatrixJob,
    ModelsProbed,
    PauseRequested,
    ResumeRequested,
    TownJob,
    append_job,
    capacity_of,
    check_jobs,
    expired_reason,
    fold_jobs,
    job_deadline,
    make_job,
    runnable,
    waiting_text,
)
from habitat_core.workspace import Workspace
from tests.workspaces import reference_workspace

scenarios("jobs_waiting.feature")

T0 = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="jonas")
ORCHESTRATOR = Actor(kind="system", id="orchestrator")
REASON = "gave up after 5 attempts: the customer's model stayed throttled (design note 069)"
UNTIL = "2026-12-12T06:00:00Z"


class Ctx:
    def __init__(self) -> None:
        self.workspace: Workspace = reference_workspace()
        self.log: JobLog = ()
        self.jobs: dict[str, Job] = {}
        self.now = T0
        self.chosen: tuple[str, ...] = ()
        self.name = "job"
        self.waited = T0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def add(ctx: Ctx, payload: JobPayload, actor: Actor = ORCHESTRATOR) -> None:
    ctx.log = append_job(ctx.log, at=ctx.now, actor=actor, payload=payload)
    assert check_jobs(ctx.log) == ()


def submit(ctx: Ctx, name: str, spec: TownJob | MatrixJob | LabJob) -> Job:
    job = make_job(
        spec,
        workspace=ctx.workspace,
        workspace_path="examples/commerce-demo",
        profile="local_fast",
        direct=True,
        salt=name,
    )
    ctx.jobs[name] = job
    add(ctx, JobSubmitted(job=job), PERSON)
    return job


def start(ctx: Ctx, name: str, attempt: int = 1) -> None:
    add(ctx, JobStarted(job=ctx.jobs[name].id, attempt=attempt, pid=100, orchestrator="o1"))


def wait(ctx: Ctx, name: str, attempt: int = 1, seq: int | None = 10) -> None:
    ctx.waited = ctx.now
    add(
        ctx,
        JobWaiting(job=ctx.jobs[name].id, attempt=attempt, reason=REASON, exit_code=77, seq=seq),
    )


def probe(ctx: Ctx, name: str, answered: bool, detail: str = "") -> None:
    add(ctx, ModelsProbed(job=ctx.jobs[name].id, answered=answered, detail=detail))


def view(ctx: Ctx, name: str | None = None) -> JobView:
    found = fold_jobs(ctx.log).get(ctx.jobs[name or ctx.name].id)
    assert found is not None
    return found


def choose(ctx: Ctx) -> None:
    ctx.chosen = runnable(fold_jobs(ctx.log), ctx.now, capacity_of(ctx.workspace))


def names(ctx: Ctx) -> set[str]:
    by_id = {j.id: n for n, j in ctx.jobs.items()}
    return {by_id[i] for i in ctx.chosen}


def waiting(ctx: Ctx, name: str, spec: TownJob | MatrixJob | LabJob) -> None:
    ctx.name = name
    submit(ctx, name, spec)
    start(ctx, name)
    ctx.now += timedelta(minutes=5)
    wait(ctx, name)


# --- B161.3 --------------------------------------------------------------------------------


@given("a layer experiment's job with a deadline, waiting for its models")
def lab_waiting(ctx: Ctx) -> None:
    waiting(ctx, "lab", LabJob(experiment="harness-lab", seed=1, until=UNTIL))
    assert job_deadline(ctx.jobs["lab"]) == datetime(2026, 12, 12, 6, 0, tzinfo=UTC)
    assert job_deadline(make_job(
        TownJob(regime="fixed", run="r"), workspace=ctx.workspace, workspace_path="w",
        profile="local_fast", direct=True, salt="none",
    )) is None  # fmt: skip


@when("its wait expires at the deadline")
def expires(ctx: Ctx) -> None:
    ctx.now = datetime(2026, 12, 12, 6, 0, 1, tzinfo=UTC)
    add(ctx, JobWaitExpired(job=ctx.jobs["lab"].id, reason=expired_reason(view(ctx))))


@then('it has failed with "its models never came back before its deadline" and no failed attempt')
def failed_at_deadline(ctx: Ctx) -> None:
    found = view(ctx)
    assert found.status == "failed"
    assert found.attempts == 0
    assert found.reason.startswith(EXPIRED_REASON)
    assert EXPIRED_REASON == "its models never came back before its deadline"
    assert UNTIL in found.reason
    assert REASON in found.reason
    assert found.not_before is None


@when("a probe answers afterwards")
def late_probe(ctx: Ctx) -> None:
    probe(ctx, "lab", True)
    add(ctx, ResumeRequested(job=ctx.jobs["lab"].id), PERSON)


@then("it is still failed and not runnable")
def still_failed(ctx: Ctx) -> None:
    assert view(ctx).status == "failed"
    choose(ctx)
    assert ctx.chosen == ()


# --- B161.4, B161.12 -----------------------------------------------------------------------


@given("Ollama with one slot and a live town day waiting for its models")
def live_waiting(ctx: Ctx) -> None:
    assert capacity_of(ctx.workspace)["ollama"] == 1
    waiting(ctx, "live", TownJob(regime="dispatcher", executor="live", run="town-live"))


@given("a score matrix on Ollama and a second job on the town day's run, both queued")
def two_queued(ctx: Ctx) -> None:
    assert submit(ctx, "matrix", MatrixJob()).claims == ("ollama",)
    assert submit(ctx, "same-run", TownJob(regime="fixed", run="town-live")).claims == ()


@when("the runnable jobs are chosen")
def chosen(ctx: Ctx) -> None:
    ctx.now += timedelta(hours=1)
    choose(ctx)


@then("nothing is runnable")
def nothing(ctx: Ctx) -> None:
    assert ctx.chosen == ()
    assert view(ctx, "live").status == "waiting"


@when("a probe answers")
def probe_answers(ctx: Ctx) -> None:
    ctx.now += timedelta(seconds=30)
    probe(ctx, "live", True)


@then("only the live town day is runnable")
def only_live(ctx: Ctx) -> None:
    assert names(ctx) == {"live"}
    assert view(ctx, "live").status == "queued"


@then("it has no failed attempt")
def no_failed_attempt(ctx: Ctx) -> None:
    found = view(ctx, "live")
    assert (found.attempts, found.interruptions, found.waits) == (0, 0, 1)


# --- B161.5 --------------------------------------------------------------------------------


@given("a job waiting for its models")
@given("another job waiting for its models")
def a_waiting_job(ctx: Ctx) -> None:
    waiting(ctx, f"job-{len(ctx.jobs)}", TownJob(regime="fixed", run=f"r-{len(ctx.jobs)}"))


@then("its first probe is due 30 seconds after the wait began")
def first_probe_due(ctx: Ctx) -> None:
    found = view(ctx)
    assert found.status == "waiting"
    assert found.waiting_since == ctx.waited
    assert found.not_before == ctx.waited + timedelta(seconds=30)


@when("probes fail one after another")
def probes_fail(ctx: Ctx) -> None:
    ctx.intervals = []  # type: ignore[attr-defined]
    for _ in range(6):
        due = view(ctx).not_before
        assert due is not None
        ctx.now = due
        probe(ctx, ctx.name, False, "the gateway: unreachable: ConnectError")
        after = view(ctx).not_before
        assert after is not None
        ctx.intervals.append((after - ctx.now).total_seconds())  # type: ignore[attr-defined]


@then("the intervals are 60, 120, 240, 480, 600 and 600 seconds")
def intervals(ctx: Ctx) -> None:
    assert ctx.intervals == [60, 120, 240, 480, 600, 600]  # type: ignore[attr-defined]


@then("it is still waiting with no failed attempt")
def still_waiting(ctx: Ctx) -> None:
    found = view(ctx)
    assert (found.status, found.attempts, found.probes) == ("waiting", 0, 6)
    assert found.probed == "the gateway: unreachable: ConnectError"
    assert found.reason == REASON


# --- B161.6 --------------------------------------------------------------------------------


@when("it is cancelled")
def cancel(ctx: Ctx) -> None:
    add(ctx, CancelRequested(job=ctx.jobs[ctx.name].id), PERSON)


@then("it is cancelled")
def is_cancelled(ctx: Ctx) -> None:
    assert view(ctx).status == "cancelled"
    choose(ctx)
    assert ctx.name not in names(ctx)


@when("it is paused")
def pause(ctx: Ctx) -> None:
    add(ctx, PauseRequested(job=ctx.jobs[ctx.name].id), PERSON)


@then("it is paused")
def is_paused(ctx: Ctx) -> None:
    assert view(ctx).status == "paused"
    probe(ctx, ctx.name, True)
    assert view(ctx).status == "paused"


def running(ctx: Ctx) -> None:
    ctx.name = f"job-{len(ctx.jobs)}"
    submit(ctx, ctx.name, TownJob(regime="fixed", run=f"r-{len(ctx.jobs)}"))
    start(ctx, ctx.name)


@given("a running job whose cancel was requested")
def cancel_asked(ctx: Ctx) -> None:
    running(ctx)
    add(ctx, CancelRequested(job=ctx.jobs[ctx.name].id), PERSON)


@given("a running job whose pause was requested")
def pause_asked(ctx: Ctx) -> None:
    running(ctx)
    add(ctx, PauseRequested(job=ctx.jobs[ctx.name].id), PERSON)


@given("a running job")
def a_running_job(ctx: Ctx) -> None:
    running(ctx)


@when("its attempt ends waiting for its models")
def ends_waiting(ctx: Ctx) -> None:
    ctx.now += timedelta(minutes=5)
    wait(ctx, ctx.name)


# --- B161.7 --------------------------------------------------------------------------------


@given("a scheduler log of a failure, an interruption and a success")
def old_log(ctx: Ctx) -> None:
    for name, outcome in (("f", "failed"), ("i", "interrupted"), ("s", "succeeded")):
        submit(ctx, name, TownJob(regime="fixed", run=name))
        start(ctx, name)
        add(ctx, JobFinished(job=ctx.jobs[name].id, attempt=1, outcome=outcome))  # type: ignore[arg-type]


@then("its jobs are queued after a backoff, queued again and succeeded, with no waits")
def as_before(ctx: Ctx) -> None:
    failed, interrupted, succeeded = (view(ctx, n) for n in ("f", "i", "s"))
    assert (failed.status, failed.attempts, failed.not_before) == (
        "queued", 1, T0 + timedelta(seconds=30),
    )  # fmt: skip
    assert (interrupted.status, interrupted.interruptions, interrupted.resuming) == (
        "queued", 1, True,
    )  # fmt: skip
    assert succeeded.status == "succeeded"
    for found in (failed, interrupted, succeeded):
        assert (found.waits, found.probes, found.probed, found.waiting_since) == (0, 0, "", None)
        assert waiting_text(found) == ""


# --- B161.11 -------------------------------------------------------------------------------


@then("it is waiting with that reason, no failed attempt and no interruption")
def waiting_with_reason(ctx: Ctx) -> None:
    found = view(ctx)
    assert found.status == "waiting"
    assert found.reason == REASON
    assert (found.attempts, found.interruptions, found.waits) == (0, 0, 1)
    assert (found.exit_code, found.pid) == (77, None)


# --- B161.13 -------------------------------------------------------------------------------


@given("a job that waited, was probed twice and started again")
def waited_before(ctx: Ctx) -> None:
    waiting(ctx, "job", TownJob(regime="fixed", run="r"))
    ctx.now += timedelta(seconds=30)
    probe(ctx, "job", False, "the gateway: unreachable")
    ctx.now += timedelta(seconds=60)
    probe(ctx, "job", True)
    start(ctx, "job", 2)


@when("it waits again after an attempt of two minutes")
def waits_again_same(ctx: Ctx) -> None:
    ctx.now += timedelta(minutes=2)
    wait(ctx, "job", 2, seq=10)


@then("its next probe is due 120 seconds later")
def due_120(ctx: Ctx) -> None:
    assert view(ctx).not_before == ctx.now + timedelta(seconds=120)
    assert view(ctx).waits == 2


@when("a probe answers and it waits again after an attempt of twenty minutes")
def waits_again_grown(ctx: Ctx) -> None:
    ctx.now += timedelta(seconds=120)
    probe(ctx, "job", True)
    start(ctx, "job", 3)
    ctx.now += timedelta(minutes=20)
    wait(ctx, "job", 3, seq=42)


@then("its next probe is due 30 seconds later")
def due_30(ctx: Ctx) -> None:
    found = view(ctx)
    assert found.not_before == ctx.now + timedelta(seconds=30)
    assert (found.probes, found.waits, found.attempts) == (0, 3, 0)


# --- B161.14 -------------------------------------------------------------------------------


@when("it is resumed")
def resumed(ctx: Ctx) -> None:
    add(ctx, ResumeRequested(job=ctx.jobs[ctx.name].id), PERSON)


@then("it is queued and runnable")
def queued_and_runnable(ctx: Ctx) -> None:
    assert view(ctx).status == "queued"
    choose(ctx)
    assert names(ctx) == {ctx.name}


# --- B161.15 -------------------------------------------------------------------------------


@given("a job waiting for its models that was probed once without an answer")
def probed_once(ctx: Ctx) -> None:
    waiting(ctx, "job", TownJob(regime="fixed", run="r"))
    ctx.now += timedelta(seconds=30)
    probe(ctx, "job", False, "the gateway: unreachable: ConnectError")


@then("its line names the reason, since when, one probe, what it found and when the next is due")
def line(ctx: Ctx) -> None:
    found = view(ctx)
    assert found.reason == REASON
    assert waiting_text(found) == (
        "waiting for its models since 2026-12-11 20:05 UTC; 1 probe, the last: the gateway: "
        "unreachable: ConnectError; next probe 20:06:30 UTC"
    )
