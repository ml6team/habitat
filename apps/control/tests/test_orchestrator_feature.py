"""Step definitions for features/orchestrator.feature (notes 037 and 038). Offline."""

import signal
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.events import Actor
from habitat_core.jobs import (
    Job,
    JobStarted,
    JobSubmitted,
    PauseRequested,
    ResumeRequested,
    TownJob,
    argv,
    fold_jobs,
    make_job,
)
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, scenarios, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.shell import services
from habitat_control.shell.jobstore import JobStore
from habitat_control.shell.orchestrator import Orchestrator, outcome_of
from tests.fake_services import REFERENCE

from .fake_services import copy_reference, layer_check

scenarios("orchestrator.feature")

T0 = datetime(2026, 10, 8, 21, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="test")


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
        self.jobs: dict[str, Job] = {}
        # The process table outside the orchestrator's children: pid to command line.
        self.commands: dict[int, str] = {}
        self.kills: list[tuple[int, int]] = []
        self.orchestrator = self.make()
        self.result = None

    def make(self) -> Orchestrator:
        def launch(job: Job, attempt: int, log_file: Path) -> FakeProcess:
            process = FakeProcess(pid=1000 + len(self.launched))
            self.launched[f"{job.id}#{attempt}"] = process
            return process

        return Orchestrator(
            store=self.store,
            data_dir=self.tmp,
            capacity={"ollama": 1},
            launcher=launch,  # type: ignore[arg-type]
            name="test-orchestrator",
            now=lambda: self.now,
            command_of=self.commands.get,
            kill=lambda pid, sig: self.kills.append((pid, sig)),
        )

    def submit(self, name: str) -> Job:
        workspace = load_workspace(REFERENCE)
        assert not isinstance(workspace, tuple)
        job = make_job(
            TownJob(regime="fixed", run=f"run-{name}"),
            workspace=workspace,
            workspace_path=str(REFERENCE),
            profile="local",
            direct=True,
            salt=name,
        )
        self.store.append(JobSubmitted(job=job), PERSON, self.now)
        self.jobs[name] = job
        return job

    def process(self, name: str, attempt: int = 1) -> FakeProcess:
        return self.launched[f"{self.jobs[name].id}#{attempt}"]

    def view(self, name: str):  # type: ignore[no-untyped-def]
        found = fold_jobs(self.store.read()).get(self.jobs[name].id)
        assert found is not None
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("an orchestrator with a launcher whose jobs exit with chosen codes")
def with_launcher(ctx: Ctx) -> None:
    for name in ("ok", "stopped", "broken"):
        ctx.submit(name)
    ctx.orchestrator.step()
    assert len(ctx.launched) == 3


@when("a job exits 0, another 75 and a third 1")
def exits(ctx: Ctx) -> None:
    ctx.process("ok").code = 0
    ctx.process("stopped").code = 75
    ctx.process("broken").code = 1
    ctx.orchestrator.step()


@then(
    "the first succeeded, the second is queued again with its attempts and the third is "
    "queued after a backoff"
)
def outcomes(ctx: Ctx) -> None:
    assert ctx.view("ok").status == "succeeded"
    stopped = ctx.view("stopped")
    assert (stopped.status, stopped.attempts, stopped.interruptions) == ("queued", 0, 1)
    broken = ctx.view("broken")
    assert (broken.status, broken.attempts) == ("queued", 1)
    assert broken.not_before == T0 + timedelta(seconds=30)
    assert len(ctx.launched) == 3  # nothing restarted before its pause


@given("a scheduler log in which a job is running under a process that no longer exists")
def orphan(ctx: Ctx) -> None:
    job = ctx.submit("orphan")
    ctx.store.append(
        JobStarted(job=job.id, attempt=1, pid=42, orchestrator="gone"),
        Actor(kind="system", id="orchestrator"),
        ctx.now,
    )


@when("an orchestrator starts")
def starts(ctx: Ctx) -> None:
    ctx.orchestrator = ctx.make()
    ctx.orchestrator.step()


@then("the job is recorded interrupted and started again")
def recovered(ctx: Ctx) -> None:
    view = ctx.view("orphan")
    assert view.status == "queued"
    assert view.interruptions == 1
    ctx.now += timedelta(seconds=11)
    ctx.orchestrator.step()
    assert ctx.view("orphan").status == "running"
    assert ctx.process("orphan", 2).pid >= 1000


def started_under(ctx: Ctx, pid: int) -> Job:
    job = ctx.submit("orphan")
    ctx.store.append(
        JobStarted(job=job.id, attempt=1, pid=pid, orchestrator="gone"),
        Actor(kind="system", id="orchestrator"),
        ctx.now,
    )
    return job


@given("a scheduler log in which a job is running under a pid that now belongs to another program")
def reused_pid(ctx: Ctx) -> None:
    started_under(ctx, 7)
    ctx.commands[7] = "/usr/sbin/sshd -D"


@then("that program receives no signal")
def no_signal(ctx: Ctx) -> None:
    assert ctx.kills == []


@given("a scheduler log in which a job is running and its process still runs it")
def still_running(ctx: Ctx) -> None:
    job = started_under(ctx, 42)
    ctx.commands[42] = " ".join(("/app/.venv/bin/python", "-m", "habitat_control.cli", *argv(job)))


@then("it sends that process SIGTERM and the job stays running")
def sent_term(ctx: Ctx) -> None:
    assert ctx.kills == [(42, signal.SIGTERM)]
    assert ctx.view("orphan").status == "running"
    assert ctx.launched == {}


@when("the grace period passes and the process still runs")
def grace_passes(ctx: Ctx) -> None:
    ctx.now += ctx.orchestrator.grace + timedelta(seconds=1)
    ctx.orchestrator.step()


@then("it sends that process SIGKILL")
def sent_kill(ctx: Ctx) -> None:
    assert ctx.kills == [(42, signal.SIGTERM), (42, signal.SIGKILL)]
    assert ctx.view("orphan").status == "running"


@when("the process is gone")
def process_gone(ctx: Ctx) -> None:
    del ctx.commands[42]
    ctx.orchestrator.step()


@given("an orchestrator running a job")
def running(ctx: Ctx) -> None:
    ctx.submit("job")
    ctx.orchestrator.step()
    assert ctx.view("job").status == "running"


@when("the job is paused and its process exits with 75")
def paused(ctx: Ctx) -> None:
    ctx.store.append(PauseRequested(job=ctx.jobs["job"].id), PERSON, ctx.now)
    ctx.orchestrator.step()
    assert ctx.process("job").signals == [signal.SIGTERM]
    ctx.process("job").code = 75
    ctx.orchestrator.step()


@then("the job is paused and not started again")
def is_paused(ctx: Ctx) -> None:
    assert ctx.view("job").status == "paused"
    ctx.now += timedelta(minutes=5)
    ctx.orchestrator.step()
    assert len(ctx.launched) == 1


@when("it is resumed")
def resumed(ctx: Ctx) -> None:
    ctx.store.append(ResumeRequested(job=ctx.jobs["job"].id), PERSON, ctx.now)
    ctx.orchestrator.step()


@then("it is started again")
def started_again(ctx: Ctx) -> None:
    assert ctx.view("job").status == "running"
    assert ctx.view("job").attempt == 2


@given("HABITAT_SERVICES naming the env runtime, the rollout worker and the grader")
def services_env(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "healthy", lambda url: url.startswith("http://"))
    ctx.result = None


@when("control looks for its services")
def look(ctx: Ctx) -> None:
    ctx.result = services.require(  # type: ignore[assignment]
        ctx.tmp,
        {
            "HABITAT_SERVICES": "env=http://env:8080,rollout=http://rollout:8080,grader=http://grader:8080"
        },
    )


@then("it uses those addresses without a services file")
def uses_env(ctx: Ctx) -> None:
    assert not (ctx.tmp / "dev" / "services.json").exists()
    assert {k: v.url for k, v in ctx.result.services.items()} == {  # type: ignore[attr-defined]
        "env": "http://env:8080",
        "rollout": "http://rollout:8080",
        "grader": "http://grader:8080",
    }


@given("an orchestrator in a container")
def in_container(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_IN_CONTAINER", "1")
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.tmp))


@when("a layer experiment with a prompt layer is submitted to a stack without a learn service")
def submit_round(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    # Design note 121: rounds run only inside experiments; layers-check has a prompt layer.
    monkeypatch.setenv("HABITAT_SERVICES", "env=http://env:8080,rollout=http://rollout:8080")
    root = copy_reference(ctx.tmp / "workspace")
    name = layer_check(root, "local")
    ctx.result = CliRunner().invoke(  # type: ignore[assignment]
        cli.app,
        ["jobs", "submit", "experiment", name, "--workspace", str(root), "--profile", "local"],
    )


@then("it is refused with the reason and nothing is queued")
def refused(ctx: Ctx) -> None:
    result = ctx.result
    assert result.exit_code == 2  # type: ignore[attr-defined]
    assert "learn app" in result.output  # type: ignore[attr-defined]
    assert ctx.store.read() == ()


@given("HABITAT_SERVICES naming apps that do not answer")
def services_down(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "healthy", lambda url: False)
    monkeypatch.setenv(
        "HABITAT_SERVICES",
        "env=http://env:8080,rollout=http://rollout:8080,grader=http://grader:8080",
    )
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.tmp))


@when("a town day runs as a job would run it")
def town_job_runs(ctx: Ctx) -> None:
    job = ctx.submit("live")
    live = job.model_copy(update={"spec": TownJob(regime="fixed", executor="live", run="run-live")})
    ctx.result = CliRunner().invoke(cli.app, list(argv(live)))  # type: ignore[assignment]


@then("it exits with 75 and says the services are not running")
def exits_tempfail(ctx: Ctx) -> None:
    result = ctx.result
    assert result.exit_code == 75, result.output  # type: ignore[attr-defined]
    assert "not running" in result.output  # type: ignore[attr-defined]


def test_b037_13_a_job_killed_by_a_stop_signal_is_interrupted(ctx: Ctx) -> None:
    """Popen reports death by signal n as -n: SIGTERM is a stop, SIGKILL may be memory."""
    job = ctx.submit("job")
    view = fold_jobs(ctx.store.read()).get(job.id)
    assert view is not None
    assert outcome_of(-signal.SIGTERM, view) == "interrupted"
    assert outcome_of(-signal.SIGINT, view) == "interrupted"
    assert outcome_of(-signal.SIGKILL, view) == "failed"
    assert outcome_of(1, view) == "failed"
