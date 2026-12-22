"""Step definitions for features/simulated_person.feature (design note 083)."""

from datetime import UTC, datetime
from itertools import pairwise

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Actor, Envelope, Log, Payload, PersonRequested, envelope_hash
from habitat_core.jobs import Job, JobLog, PersonJob, argv, calls_models, make_job
from habitat_core.people import (
    Approve,
    PersonAnswer,
    Review,
    ScriptedPerson,
    answer_request,
    script_digest,
)
from habitat_core.problems import Problem
from habitat_core.requests import named_request, request_rows
from habitat_core.simulated import (
    FAIL_LIMIT,
    Attempt,
    AttemptOutcome,
    PersonPlan,
    ScriptAnswerer,
    actor_of,
    failures,
    plan,
)
from habitat_core.state import check
from tests import layer_logs as lg
from tests import people_logs as pl
from tests.workspaces import reference_workspace

scenarios("simulated_person.feature")

SCRIPT = ScriptedPerson.model_validate(
    {
        "version": 0,
        "rules": [
            {"route": "gate", "answer": {"kind": "approve", "reason": "Within every bound."}},
            {"route": "review_desk", "answer": {"kind": "review", "verdict": "ok"}},
            {"route": "plugins", "answer": {"kind": "approve_plugin"}},
        ],
    }
)
AT = datetime(2026, 10, 9, 21, 0, tzinfo=UTC)


def scripted(script: ScriptedPerson = SCRIPT) -> ScriptAnswerer:
    return ScriptAnswerer(script=script, digest=script_digest(script))


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.answerer = scripted()
        self.attempts: list[Attempt] = []
        self.plan: PersonPlan | None = None
        self.decision = -1
        self.refused: list[str] = []
        self.job: PersonJob | None = None
        self.argv: tuple[str, ...] = ()
        self.made: Job | None = None
        self.jobs: JobLog = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def made(ctx: Ctx) -> Job:
    assert ctx.made is not None
    return ctx.made


def planned(ctx: Ctx) -> PersonPlan:
    assert ctx.plan is not None
    return ctx.plan


def skipped_why(ctx: Ctx, request: int) -> str:
    found = [s.why for s in planned(ctx).skipped if s.request == request]
    assert found, f"seq {request} was not skipped: {planned(ctx)}"
    return found[0]


# --- Given -----------------------------------------------------------------------------------


@given(
    "a run with a handed-off episode, a supervised recommendation and a plugin that passed its "
    "suite"
)
def three_subjects(ctx: Ctx) -> None:
    ctx.log = pl.episode(ctx.log, "ava", "4", "ep-handed", handed_off=True)
    ctx.log, ctx.decision = pl.recommendation(ctx.log, "ben")
    ctx.log = pl.passing_plugin(ctx.log)


@given("their requests were raised with only real people allowed on the review desk")
def raised_desk_real_only(ctx: Ctx) -> None:
    ctx.log = pl.raise_due(ctx.log, pl.DESK_REAL_ONLY)


@given("a run with an open review request on an episode whose start names the sealed split")
def sealed_request(ctx: Ctx) -> None:
    ctx.log = pl.episode(ctx.log, "ava", "4", "ep-sealed", handed_off=True, split="test")
    ctx.log = pl.raise_due(ctx.log)
    assert [r.state for r in request_rows(ctx.log)] == ["open"]


@given("a run with a supervised recommendation and its request")
def recommendation(ctx: Ctx) -> None:
    ctx.log, ctx.decision = pl.recommendation(ctx.log, "ava")
    ctx.log = pl.raise_due(ctx.log)


def attempts(ctx: Ctx, outcome: AttemptOutcome, times: int) -> None:
    request = pl.request_on(ctx.log, "decision")
    ctx.attempts.extend(
        Attempt(
            request=request,
            answerer=SCRIPT.id,
            digest=ctx.answerer.digest,
            outcome=outcome,
            reason="refused by the entry point",
            at=AT,
        )
        for _ in range(times)
    )


@given(
    parsers.parse("the scripted person's answer to it was refused {times:d} times under its digest")
)
def refused_times(ctx: Ctx, times: int) -> None:
    assert times == FAIL_LIMIT
    attempts(ctx, "refused", times)


@given(
    parsers.parse(
        "the scripted person's attempts on it were lost twice and found the model unreachable "
        "{times:d} times"
    )
)
def lost_and_unreachable(ctx: Ctx, times: int) -> None:
    attempts(ctx, "lost", 2)
    attempts(ctx, "unreachable", times)


@given(
    parsers.parse(
        'a scripted person job serving the runs "{first}" and "{second}" every {seconds:d} seconds'
    )
)
def scripted_job(ctx: Ctx, first: str, second: str, seconds: int) -> None:
    ctx.job = PersonJob(runs=(first, second), script="scripted/person.yaml", interval=seconds)


@given(
    parsers.parse(
        'a model person job serving the run "{run}" with the personas "{first}" and "{second}"'
    )
)
def model_job(ctx: Ctx, run: str, first: str, second: str) -> None:
    ctx.job = PersonJob(runs=(run,), personas=(first, second))


# --- When ------------------------------------------------------------------------------------


@when("the scripted person plans")
def plans(ctx: Ctx) -> None:
    ctx.plan = plan(ctx.log, ctx.answerer, failures(ctx.attempts))


@when("the scripted person's script changes and it plans again")
def script_changes(ctx: Ctx) -> None:
    changed = SCRIPT.model_copy(
        update={"rules": (*SCRIPT.rules, *ScriptedPerson.model_validate(
            {"version": 0, "rules": [{"route": "alarms", "answer": {"kind": "acknowledge"}}]}
        ).rules)}
    )  # fmt: skip
    ctx.answerer = scripted(changed)
    plans(ctx)


@when("an actor of each kind but a simulated person is given a digest")
def digest_on_others(ctx: Ctx) -> None:
    for kind in ("human", "system", "agent", "learner", "grader"):
        try:
            Actor(kind=kind, id="someone", digest="sha256:" + "0" * 64)  # type: ignore[arg-type]
        except ValidationError as error:
            ctx.refused.append(f"{kind}: {error.errors()[0]['msg']}")


@when("the scripted person's answer is recorded with its script's digest")
def answer_recorded(ctx: Ctx) -> None:
    plans(ctx)
    (task,) = planned(ctx).tasks
    assert task.answer is not None
    found = answer_request(ctx.log, task.request, task.answer, "simulated_person")
    assert not isinstance(found, Problem), found
    ctx.log = lg.add(ctx.log, found, actor_of(task))


@when("the digest of a script is computed twice")
def digest_twice(ctx: Ctx) -> None:
    """Checked in the Then steps."""


@when("its command line is built")
def command_line(ctx: Ctx) -> None:
    assert ctx.job is not None
    job = make_job(
        ctx.job, workspace=reference_workspace(), workspace_path="/workspace", profile="test",
        direct=False, salt="s",
    )  # fmt: skip
    ctx.argv = argv(job)
    ctx.made = job


@when("a person job is made with both a script and personas")
def both_modes(ctx: Ctx) -> None:
    try:
        PersonJob(runs=("library-desk",), script="person.yaml", personas=("desk_reviewer",))
    except ValidationError as error:
        ctx.refused.append(str(error))


# --- Then ------------------------------------------------------------------------------------


@then("it plans an answer to the decision's request only")
def decision_only(ctx: Ctx) -> None:
    tasks = planned(ctx).tasks
    assert [t.request for t in tasks] == [pl.request_on(ctx.log, "decision")]
    assert isinstance(tasks[0].answer, Approve)
    assert (tasks[0].answerer, tasks[0].digest) == (SCRIPT.id, ctx.answerer.digest)


@then("it skips the handoff's and the plugin's requests, saying only a real person may answer them")
def skips_real_only(ctx: Ctx) -> None:
    for kind in ("episode", "plugin"):
        assert skipped_why(ctx, pl.request_on(ctx.log, kind)) == "only a real person may answer it"


@then("it plans nothing")
def plans_nothing(ctx: Ctx) -> None:
    assert planned(ctx).tasks == ()


@then("it skips the request, saying sealed episodes stay in the grader's zone")
def skips_sealed(ctx: Ctx) -> None:
    why = skipped_why(ctx, pl.request_on(ctx.log, "episode"))
    assert "sealed episodes stay in the grader's zone" in why


@then("it skips the request, leaving it to a real person")
def leaves_it(ctx: Ctx) -> None:
    why = skipped_why(ctx, pl.request_on(ctx.log, "decision"))
    assert why.startswith("left for a real person"), why
    assert f"{FAIL_LIMIT} attempts failed" in why


@then("it plans an answer to the decision's request")
def plans_decision(ctx: Ctx) -> None:
    assert [t.request for t in planned(ctx).tasks] == [pl.request_on(ctx.log, "decision")]


@then("each is refused")
def each_refused(ctx: Ctx) -> None:
    assert len(ctx.refused) == 5, ctx.refused
    assert all("persona digest" in r for r in ctx.refused), ctx.refused


@then("an envelope recorded before this note keeps its hash")
def keeps_hash(ctx: Ctx) -> None:
    from habitat_core.canonical import canonical_json, sha256_hex

    envelope = lg.add(lg.started(), _payload(), lg.PERSON)[-1]
    body = {
        "seq": envelope.seq, "run": envelope.run,
        "at": envelope.at.isoformat().replace("+00:00", "Z"),
        "actor": {"kind": "human", "id": lg.PERSON.id},
        "payload": envelope.payload.model_dump(mode="json"), "prev": envelope.prev,
    }  # fmt: skip
    assert envelope.hash == sha256_hex(canonical_json(body))
    assert "digest" not in envelope.actor.model_dump(mode="json")
    assert (
        envelope_hash(
            envelope.seq, envelope.run, envelope.at, envelope.actor, envelope.payload, envelope.prev
        )
        == envelope.hash
    )


def _payload() -> Payload:
    from habitat_core.events import TaskQueued

    return TaskQueued(department="retail", task_id="1")


@then("the run's log checks clean")
def log_clean(ctx: Ctx) -> None:
    assert check(ctx.log) == ()


@then(parsers.parse("the request's row names \"{who}\" and the script's digest"))
def row_names(ctx: Ctx, who: str) -> None:
    (row,) = [r for r in request_rows(ctx.log) if r.subject.kind == "decision"]
    assert row.state == "answered"
    assert (row.answered_by, row.answerer) == ("simulated_person", who)
    assert row.answerer_digest == script_digest(SCRIPT)
    answer: Envelope = ctx.log[row.closed_seq or 0]
    assert answer.actor.digest == script_digest(SCRIPT)


@then("both are equal")
def equal(ctx: Ctx) -> None:
    copy = ScriptedPerson.model_validate(SCRIPT.model_dump(mode="json"))
    assert script_digest(SCRIPT) == script_digest(copy)
    assert script_digest(SCRIPT).startswith("sha256:")


@then("a script with another rule has another digest")
def another(ctx: Ctx) -> None:
    other = ScriptedPerson.model_validate(
        {"version": 0, "rules": [{"route": "gate", "answer": {"kind": "decline"}}]}
    )
    assert script_digest(other) != script_digest(SCRIPT)


@then(parsers.parse('it runs "person serve" with both runs, the script and the interval'))
def serve_scripted(ctx: Ctx) -> None:
    line = ctx.argv
    assert line[:2] == ("person", "serve")
    assert ("--run", "library-desk") in pairs(line)
    assert ("--run", "desk-floor") in pairs(line)
    assert ("--scripted", "scripted/person.yaml") in pairs(line)
    assert ("--interval", "10") in pairs(line)
    assert "--persona" not in line


def pairs(line: tuple[str, ...]) -> set[tuple[str, str]]:
    return set(pairwise(line))


@then(parsers.parse('it claims no model slot and holds "{run}" as its run'))
def claims_and_run(ctx: Ctx, run: str) -> None:
    job = made(ctx)
    assert job.claims == ()
    assert job.run == run
    assert isinstance(job.spec, PersonJob)
    assert not calls_models(job.spec)


@then(parsers.parse('it runs "person serve" with the run and both personas'))
def serve_model(ctx: Ctx) -> None:
    line = ctx.argv
    assert line[:2] == ("person", "serve")
    assert ("--run", "library-desk") in pairs(line)
    assert ("--persona", "desk_reviewer") in pairs(line)
    assert ("--persona", "gate_approver") in pairs(line)
    assert "--scripted" not in line


@then("it claims no model slot")
def no_slot(ctx: Ctx) -> None:
    assert made(ctx).claims == ()


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert ctx.refused, "a person job with two modes was accepted"


# --- B083.10, the first answer wins (Hypothesis) ---------------------------------------------

Step = tuple[str, int]


def base_log() -> Log:
    """Three handoffs the lab lets simulated people answer, a decision, and two handoffs
    raised while only real people could answer the review desk."""
    log = lg.started()
    for n in range(3):
        log = pl.episode(log, "ava", str(n), f"ep-{n}", handed_off=True)
    log, _ = pl.recommendation(log, "ben")
    log = pl.raise_due(log, pl.LAB)
    for n in range(3, 5):
        log = pl.episode(log, "ava", str(n), f"ep-{n}", handed_off=True)
    return pl.raise_due(log, pl.DESK_REAL_ONLY)


BASE = base_log()
REQUESTS = tuple(r.seq for r in request_rows(BASE))


def accepted(log: Log, payload: Payload, actor: Actor) -> Log:
    """Append as the run's store does: only when the whole log still checks clean."""
    extended = lg.add(log, payload, actor)
    return extended if check(extended) == () else log


def real_answer(log: Log, request: int) -> Log:
    kind = log[request].payload.subject.kind  # type: ignore[union-attr]
    answer: PersonAnswer = Approve() if kind == "decision" else Review(verdict="rework")
    found = answer_request(log, request, answer, "human")
    return log if isinstance(found, Problem) else accepted(log, found, lg.PERSON)


@settings(max_examples=60, deadline=None)
@hypothesis_given(
    st.lists(
        st.tuples(st.sampled_from(("real", "read", "write")), st.integers(0, len(REQUESTS) - 1)),
        max_size=14,
    )
)
def first_answer_wins(steps: list[Step]) -> None:
    """B083.10: real people answer, the simulated person plans and answers from stale reads; the
    store appends only what the log check accepts."""
    log = BASE
    answerer = scripted()
    pending: list[tuple[Payload, Actor]] = []
    for action, index in steps:
        if action == "real":
            log = real_answer(log, REQUESTS[index])
        elif action == "read":
            snapshot = plan(log, answerer, {})
            for task in snapshot.tasks:
                assert task.answer is not None
                found = answer_request(log, task.request, task.answer, "simulated_person")
                if not isinstance(found, Problem):
                    pending.append((found, actor_of(task)))
        else:
            for payload, actor in pending:
                log = accepted(log, payload, actor)
            pending.clear()
    assert check(log) == ()
    answers: dict[int, list[Envelope]] = {}
    for envelope in log:
        named = named_request(envelope.payload)
        if named is not None:
            answers.setdefault(named, []).append(envelope)
    for request, found in answers.items():
        assert len(found) == 1, (request, [e.actor for e in found])
        raised = log[request].payload
        assert isinstance(raised, PersonRequested)
        if found[0].actor.kind == "simulated_person":
            assert "simulated_person" in raised.answerers
            assert found[0].actor.digest == answerer.digest


@given(
    "any interleaving of raised requests, real people's answers and the simulated person's "
    "answers computed from stale reads"
)
def interleavings(ctx: Ctx) -> None:
    """The property test above (B083.10)."""


@when("each answer is appended only where the log check accepts it")
def appended_where_accepted(ctx: Ctx) -> None:
    first_answer_wins()


@then("every request has at most one answer")
def at_most_one(ctx: Ctx) -> None:
    """Asserted by the property."""


@then("every simulated answer is to a request that allows simulated people")
def allowed_only(ctx: Ctx) -> None:
    """Asserted by the property."""


@then("the log checks clean")
def clean(ctx: Ctx) -> None:
    """Asserted by the property."""


# --- B083.14, a pause that meets an orchestrator stopping -----------------------------------


@given("a person job the orchestrator started")
def person_started(ctx: Ctx) -> None:
    from habitat_core.jobs import JobStarted, JobSubmitted, append_job

    job = make_job(
        PersonJob(runs=("library-desk",), script="scripted/person.yaml"),
        workspace=reference_workspace(), workspace_path="/workspace", profile="test",
        direct=False, salt="s",
    )  # fmt: skip
    ctx.made = job
    log = append_job((), at=AT, actor=lg.PERSON, payload=JobSubmitted(job=job))
    ctx.jobs = append_job(
        log, at=AT, actor=lg.GATE, payload=JobStarted(job=job.id, attempt=1, pid=42,
                                                      orchestrator="o1"),
    )  # fmt: skip


@given("a person asked to pause it")
def pause_asked(ctx: Ctx) -> None:
    from habitat_core.jobs import PauseRequested, append_job

    ctx.jobs = append_job(
        ctx.jobs,
        at=AT,
        actor=lg.PERSON,
        payload=PauseRequested(job=made(ctx).id),
    )


@when("the orchestrator stops before it reaps the pause, recording the job interrupted")
def stopped_first(ctx: Ctx) -> None:
    from habitat_core.jobs import JobFinished, append_job

    ctx.jobs = append_job(
        ctx.jobs, at=AT, actor=lg.GATE,
        payload=JobFinished(job=made(ctx).id, attempt=1, outcome="interrupted", exit_code=75,
                            reason="the orchestrator stopped"),
    )  # fmt: skip


@then("the job is paused, not queued")
def paused_not_queued(ctx: Ctx) -> None:
    from habitat_core.jobs import fold_jobs

    (view,) = fold_jobs(ctx.jobs).jobs
    assert view.status == "paused", view.status
    assert not view.pause_requested


@then("it is not started again until it is resumed")
def not_started(ctx: Ctx) -> None:
    from datetime import timedelta

    from habitat_core.jobs import ResumeRequested, append_job, fold_jobs, runnable

    later = AT + timedelta(minutes=5)
    assert runnable(fold_jobs(ctx.jobs), later, {}) == ()
    resumed = append_job(
        ctx.jobs,
        at=later,
        actor=lg.PERSON,
        payload=ResumeRequested(job=made(ctx).id),
    )
    assert runnable(fold_jobs(resumed), later, {}) == (made(ctx).id,)
