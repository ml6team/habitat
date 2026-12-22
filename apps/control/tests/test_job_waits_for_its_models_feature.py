"""Step definitions for features/job_waits_for_its_models.feature (design note 161). Offline:
an injected launcher, probe and clock; no gateway and no model is called."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.events import Actor
from habitat_core.jobs import (
    EX_HELD,
    EX_WAITING,
    EXPIRED_REASON,
    Job,
    JobSubmitted,
    JobView,
    JobWaitExpired,
    JobWaiting,
    LabJob,
    ModelsProbed,
    TownJob,
    fold_jobs,
    make_job,
)
from habitat_core.lab_types import SpendTotal
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, scenarios, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.lab_cli import lab_exit_code
from habitat_control.shell import services
from habitat_control.shell.jobstore import JobStore
from habitat_control.shell.lab import LabInterruptedError, StepStoppedError
from habitat_control.shell.learners import RoundInterruptedError
from habitat_control.shell.model_probe import probe_models, reached_backends
from habitat_control.shell.orchestrator import Orchestrator
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    BudgetSpentError,
    EpisodeError,
    ModelsAwayError,
    TransientError,
)
from tests.fake_services import REFERENCE

scenarios("job_waits_for_its_models.feature")

T0 = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="test")
UNTIL = "2026-12-11T21:00:00Z"
GAVE_UP = "gave up after 5 attempts: the customer's model stayed throttled (design note 069)"
AWAY = "the gateway is not ready: unreachable: ConnectError"


@dataclass
class FakeProcess:
    pid: int
    code: int | None = None
    signals: list[int] = field(default_factory=lambda: list[int]())

    def poll(self) -> int | None:
        return self.code

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.store = JobStore(tmp / "scheduler" / "events.jsonl")
        self.now = T0
        self.launched: dict[str, FakeProcess] = {}
        self.job: Job | None = None
        # What the probe finds (None: the routes answer), and the jobs it was asked for.
        self.found: str | None = AWAY
        self.probed: list[str] = []
        self.calls = 0
        self.error: BaseException | None = None
        self.asked: list[str] = []
        self.answers: dict[str, int | str] = {}
        self.direct = False

        def launch(job: Job, attempt: int, log_file: Path) -> FakeProcess:
            process = FakeProcess(pid=1000 + len(self.launched))
            self.launched[f"{job.id}#{attempt}"] = process
            return process

        def probe(job: Job) -> str | None:
            self.probed.append(job.id)
            return self.found

        self.orchestrator = Orchestrator(
            store=self.store,
            data_dir=tmp,
            capacity={"ollama": 1},
            launcher=launch,  # type: ignore[arg-type]
            name="test-orchestrator",
            now=lambda: self.now,
            command_of=lambda pid: None,
            kill=lambda pid, sig: None,
            probe=probe,
        )

    def submit(self, spec: TownJob | LabJob) -> Job:
        workspace = load_workspace(REFERENCE)
        assert not isinstance(workspace, tuple)
        self.job = make_job(
            spec, workspace=workspace, workspace_path=str(REFERENCE), profile="local",
            direct=True, salt="waits",
        )  # fmt: skip
        self.store.append(JobSubmitted(job=self.job), PERSON, self.now)
        self.orchestrator.step()
        assert self.view().status == "running"
        return self.job

    def process(self, attempt: int = 1) -> FakeProcess:
        assert self.job is not None
        return self.launched[f"{self.job.id}#{attempt}"]

    def view(self) -> JobView:
        assert self.job is not None
        found = fold_jobs(self.store.read()).get(self.job.id)
        assert found is not None
        return found

    def payloads(self, kind: type) -> list[object]:
        return [e.payload for e in self.store.read() if isinstance(e.payload, kind)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- B161.1, B161.9: the retries ----------------------------------------------------------------


def calling(ctx: Ctx, error: BaseException) -> None:
    def call() -> None:
        ctx.calls += 1
        raise error

    ctx.calls, ctx.error = 0, None
    ctx.call = call  # type: ignore[attr-defined]


@given("a call that meets a key past its gateway budget")
def budget_call(ctx: Ctx) -> None:
    calling(ctx, BudgetSpentError("the agent's model call: Budget exceeded", "agent.retail"))


@given("a call whose models stay away")
def away_call(ctx: Ctx) -> None:
    calling(ctx, ModelsAwayError("the customer's model stayed throttled (design note 069)"))


@given("a call that a service of the stack keeps failing")
def service_call(ctx: Ctx) -> None:
    calling(ctx, TransientError("opening the session failed (503); the service may be down"))


@when("it is made with retries")
def made(ctx: Ctx) -> None:
    try:
        retrying(ctx.call, sleep=lambda _: None)  # type: ignore[attr-defined]
    except Exception as error:
        ctx.error = error


@then("it was made once and the budget's failure is raised, not a models-away failure")
def budget_raised(ctx: Ctx) -> None:
    assert ctx.calls == 1
    assert isinstance(ctx.error, BudgetSpentError)
    assert not isinstance(ctx.error, TransientError)


@then("a lab job stopped by it does not exit 77")
def budget_exit(ctx: Ctx) -> None:
    assert ctx.error is not None
    assert lab_exit_code(ctx.error) == 1
    stopped = StepStoppedError("gateway_budget", "past its gateway budget", SpendTotal())
    assert lab_exit_code(stopped) != EX_WAITING


@then("a models-away failure is raised that says it gave up after 5 attempts")
def away_raised(ctx: Ctx) -> None:
    assert ctx.calls == 5
    assert isinstance(ctx.error, ModelsAwayError)
    assert isinstance(ctx.error, TransientError)
    assert str(ctx.error) == GAVE_UP


@then("a transient failure is raised that is not a models-away failure")
def transient_raised(ctx: Ctx) -> None:
    assert ctx.calls == 5
    assert isinstance(ctx.error, TransientError)
    assert not isinstance(ctx.error, ModelsAwayError)
    assert str(ctx.error).startswith("gave up after 5 attempts: ")


# --- B161.2, B161.10: the exit codes -------------------------------------------------------------


@then("a lab job stopped by a request's own fault exits 1")
def request_fault() -> None:
    assert lab_exit_code(EpisodeError("opening the session failed (422): no such task")) == 1


@then("a lab job stopped by a service of the stack that stayed away exits 1")
def service_away() -> None:
    assert lab_exit_code(TransientError("gave up after 5 attempts: grading failed (503)")) == 1


@then("a lab job interrupted for a person exits 76")
def for_a_person() -> None:
    assert lab_exit_code(LabInterruptedError("interrupted for a defect")) == EX_HELD == 76


@then("a lab job whose services or learner went away exits 75")
def services_gone() -> None:
    assert lab_exit_code(services.ServicesDownError("not running")) == 75
    assert lab_exit_code(RoundInterruptedError("the learner went away")) == 75


@then("a lab job stopped by a models-away failure exits 77")
def away_exit() -> None:
    assert lab_exit_code(ModelsAwayError(GAVE_UP)) == EX_WAITING == 77


# --- The orchestrator ---------------------------------------------------------------------------


@given("an orchestrator running a job whose models are away")
def running(ctx: Ctx) -> None:
    ctx.submit(TownJob(regime="fixed", run="run-waits"))


@given("an orchestrator running a layer experiment's job with a deadline")
def running_lab(ctx: Ctx) -> None:
    ctx.submit(LabJob(experiment="harness-lab", seed=1, until=UNTIL))


@when("its attempt exits 77")
def exits_waiting(ctx: Ctx) -> None:
    ctx.now += timedelta(minutes=5)
    ctx.process().code = EX_WAITING
    ctx.orchestrator.step()


@when("its attempt exits 77 after its log ended on the failure")
def exits_with_log(ctx: Ctx) -> None:
    assert ctx.job is not None
    log = ctx.orchestrator.log_file(ctx.job.id, 1)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        "learning loop 3: the trial, 3 failed learning tasks 2 times a side, at once\n"
        "transient failure (ModelsAwayError: the customer's model stayed throttled "
        f"(design note 069)); retry in 60 s\n{GAVE_UP}\n\n",
        encoding="utf-8",
    )
    exits_waiting(ctx)


@then("the job is waiting with that failure as its reason")
def waiting_with_reason(ctx: Ctx) -> None:
    view = ctx.view()
    assert view.status == "waiting"
    assert view.reason == GAVE_UP
    (wait,) = ctx.payloads(JobWaiting)
    assert isinstance(wait, JobWaiting)
    assert (wait.attempt, wait.exit_code, wait.reason) == (1, 77, GAVE_UP)
    assert view.not_before == ctx.now + timedelta(seconds=30)


@then("no failed attempt and no interruption is counted")
def nothing_counted(ctx: Ctx) -> None:
    view = ctx.view()
    assert (view.attempts, view.interruptions, view.waits) == (0, 0, 1)


@then("it is not probed before 30 seconds have passed")
def not_probed_early(ctx: Ctx) -> None:
    ctx.now += timedelta(seconds=29)
    ctx.orchestrator.step()
    ctx.orchestrator.step()
    assert ctx.probed == []
    assert ctx.payloads(ModelsProbed) == []
    ctx.now -= timedelta(seconds=29)


@when("30 seconds have passed and the probe fails")
def probe_fails(ctx: Ctx) -> None:
    ctx.found = AWAY
    ctx.now += timedelta(seconds=30)
    ctx.orchestrator.step()


@then("the probe is recorded with what it found and the next is due 60 seconds later")
def probe_recorded(ctx: Ctx) -> None:
    (probe,) = ctx.payloads(ModelsProbed)
    assert isinstance(probe, ModelsProbed)
    assert (probe.answered, probe.detail) == (False, AWAY)
    view = ctx.view()
    assert (view.status, view.probes, view.probed) == ("waiting", 1, AWAY)
    assert view.not_before == ctx.now + timedelta(seconds=60)
    ctx.orchestrator.step()
    assert len(ctx.probed) == 1


@then("the job was not started again")
def not_started_again(ctx: Ctx) -> None:
    assert len(ctx.launched) == 1


@when("30 seconds have passed and the probe answers")
def probe_answers(ctx: Ctx) -> None:
    ctx.found = None
    ctx.now += timedelta(seconds=30)
    ctx.orchestrator.step()


@then("the job is started again under attempt 2 with no failed attempt")
def started_again(ctx: Ctx) -> None:
    (probe,) = ctx.payloads(ModelsProbed)
    assert isinstance(probe, ModelsProbed)
    assert probe.answered
    view = ctx.view()
    assert (view.status, view.attempt, view.attempts, view.interruptions) == ("running", 2, 0, 0)
    assert ctx.process(2).pid >= 1000


@when("the deadline passes while its probes fail")
def deadline_passes(ctx: Ctx) -> None:
    ctx.found = AWAY
    deadline = datetime(2026, 12, 11, 21, 0, tzinfo=UTC)
    while ctx.now < deadline:
        ctx.now += timedelta(seconds=30)
        ctx.orchestrator.step()
        assert ctx.view().status == ("waiting" if ctx.now < deadline else "failed")
    assert ctx.probed


@then("the job has failed because its models never came back before its deadline")
def failed_at_deadline(ctx: Ctx) -> None:
    view = ctx.view()
    assert view.status == "failed"
    assert view.reason.startswith(f"{EXPIRED_REASON} {UNTIL}")
    assert len(ctx.payloads(JobWaitExpired)) == 1


@then("it used no attempt and is neither probed nor started again")
def never_again(ctx: Ctx) -> None:
    probes = len(ctx.probed)
    ctx.found = None
    for _ in range(3):
        ctx.now += timedelta(minutes=15)
        ctx.orchestrator.step()
    view = ctx.view()
    assert (view.status, view.attempts) == ("failed", 0)
    assert len(ctx.probed) == probes
    assert len(ctx.launched) == 1
    assert len(ctx.payloads(JobWaitExpired)) == 1


# --- B161.15: the list --------------------------------------------------------------------------


@then("habitat jobs list shows it waiting with the reason, its probe and the next one")
def listed(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.tmp))
    result = CliRunner().invoke(cli.app, ["jobs", "list"])
    assert result.exit_code == 0, result.output
    assert ctx.job is not None
    (line, more) = result.output.strip().splitlines()
    assert line.startswith(f"{ctx.job.id}  waiting ")
    assert GAVE_UP in line
    assert more.strip() == (
        f"waiting for its models since 2026-12-11 20:05 UTC; 1 probe, the last: {AWAY}; "
        "next probe 20:06:30 UTC"
    )


# --- B161.16: what a probe asks -----------------------------------------------------------------

READY = "http://gateway:15021/healthz/ready"


def probing(ctx: Ctx) -> str | None:
    workspace = load_workspace(REFERENCE)
    assert not isinstance(workspace, tuple)
    backends = [
        b
        for b in reached_backends(workspace, ctx.profile)  # type: ignore[attr-defined]
        if workspace.models.backends[b].base_url_env
    ]
    known, unknown = backends[0], backends[1]
    environ = {
        "HABITAT_GATEWAY_READY_URL": READY,
        str(workspace.models.backends[known].base_url_env): "http://known:8000/v1",
    }
    assert workspace.models.backends[unknown].base_url_env not in environ
    job = make_job(
        TownJob(regime="fixed", executor="live", run="run-probe"), workspace=workspace,
        workspace_path=str(REFERENCE), profile=ctx.profile, direct=ctx.direct, salt="probe",  # type: ignore[attr-defined]
    )  # fmt: skip

    def get(url: str, timeout: float) -> int | str:
        ctx.asked.append(url)
        return ctx.answers.get(url, "unreachable: ConnectError")

    ctx.asked.clear()
    ctx.known = known  # type: ignore[attr-defined]
    return probe_models(job, workspace=workspace, environ=environ, get=get)


@given("a job on the gateway whose profile reaches two backends, one with a known address")
def two_backends(ctx: Ctx) -> None:
    workspace = load_workspace(REFERENCE)
    assert not isinstance(workspace, tuple)
    ctx.profile = next(  # type: ignore[attr-defined]
        profile
        for profile in sorted(workspace.models.profiles)
        if len(
            [
                b
                for b in reached_backends(workspace, profile)
                if workspace.models.backends[b].base_url_env
            ]
        )
        >= 2
    )
    ctx.direct = False


@given("the same job calling its models directly")
def direct(ctx: Ctx) -> None:
    ctx.direct = True
    ctx.answers.clear()


@when("the gateway is not ready")
def gateway_down(ctx: Ctx) -> None:
    ctx.answers.clear()
    ctx.result = probing(ctx)  # type: ignore[attr-defined]


@then("the probe reports the gateway and asks no backend")
def reports_gateway(ctx: Ctx) -> None:
    assert ctx.result == "the gateway is not ready: unreachable: ConnectError"  # type: ignore[attr-defined]
    assert ctx.asked == [READY]


@when("the gateway is ready and the known backend does not list its models")
def backend_down(ctx: Ctx) -> None:
    ctx.answers = {READY: 200, "http://known:8000/v1/models": 503}
    ctx.result = probing(ctx)  # type: ignore[attr-defined]


@then("the probe reports that backend")
def reports_backend(ctx: Ctx) -> None:
    assert ctx.result == f"backend {ctx.known} does not list its models: HTTP 503"  # type: ignore[attr-defined]


@when("the gateway is ready and the known backend lists its models")
@when("the known backend lists its models")
def backend_up(ctx: Ctx) -> None:
    ctx.answers = {"http://known:8000/v1/models": 200}
    if not ctx.direct:
        ctx.answers[READY] = 200
    ctx.result = probing(ctx)  # type: ignore[attr-defined]


@then("the probe says the routes answer and the backend without an address was not asked")
def answers(ctx: Ctx) -> None:
    assert ctx.result is None  # type: ignore[attr-defined]
    assert ctx.asked == [READY, "http://known:8000/v1/models"]


@then("the probe says the routes answer and the gateway was not asked")
def answers_direct(ctx: Ctx) -> None:
    assert ctx.result is None  # type: ignore[attr-defined]
    assert ctx.asked == ["http://known:8000/v1/models"]
