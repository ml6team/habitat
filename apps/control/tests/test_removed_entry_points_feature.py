"""Step definitions for features/removed_entry_points.feature (design note 121). Offline: the
CLI in-process, the real orchestrator on a fake launcher, the Makefile read as text."""

import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from habitat_core.events import Actor
from habitat_core.jobs import (
    REMOVED_REASON,
    AutopilotJob,
    GateJob,
    ImproveJob,
    Job,
    JobFinished,
    JobStarted,
    JobSubmitted,
    fold_jobs,
)
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.shell.jobstore import JobStore
from habitat_control.shell.orchestrator import Orchestrator

scenarios("removed_entry_points.feature")

REPO = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="cli")
ORCHESTRATOR = Actor(kind="system", id="orchestrator")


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
        self.data = tmp / "runs"
        self.data.mkdir()
        self.store = JobStore(self.data / "scheduler" / "events.jsonl")
        self.result = None
        self.code: int | None = None
        self.output = ""
        self.launched: list[str] = []
        self.jobs: dict[str, Job] = {}
        self.makefile = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def files_under(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


@when(parsers.parse('"{command}" is called'))
def called(ctx: Ctx, command: str) -> None:
    arguments = command.split()[1:]
    result = CliRunner().invoke(cli.app, arguments, env={"HABITAT_DATA_DIR": str(ctx.data)})
    ctx.code = result.exit_code
    ctx.output = result.output


@then("the CLI says there is no such command")
def no_such_command(ctx: Ctx) -> None:
    assert ctx.code == 2, ctx.output
    assert "No such command" in ctx.output, ctx.output


@then("nothing is written to any run or to the scheduler's log")
def nothing_written(ctx: Ctx) -> None:
    assert files_under(ctx.data) == []


@when(parsers.parse('the learn app is started with the command "{command}"'))
def learn_started(ctx: Ctx, command: str) -> None:
    found = subprocess.run(
        [
            "uv", "run", "--frozen", "--project", str(REPO / "apps" / "learn"),
            "python", "-m", "habitat_learn", command,
        ],
        input="{}",
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )  # fmt: skip
    ctx.code = found.returncode
    ctx.output = found.stderr


@then("it is refused as an unknown command")
def unknown_learn_command(ctx: Ctx) -> None:
    assert ctx.code == 2, ctx.output
    assert "usage: python -m habitat_learn" in ctx.output
    assert "lessons" not in ctx.output.split("usage:", 1)[1]
    assert "code" not in ctx.output.split("usage:", 1)[1]


def old_job(name: str, spec: object, run: str) -> Job:
    """A job as a scheduler before note 121 recorded it."""
    return Job(
        id=f"job-{name:0>10}"[:14],
        spec=spec,  # type: ignore[arg-type]
        workspace="examples/commerce-demo",
        profile="local",
        run=run,
    )


@given(
    "a scheduler log recorded before note 121 holding a finished context round job, a queued "
    "harness round job, a running autopilot job and a queued gate job"
)
def old_log(ctx: Ctx) -> None:
    jobs = {
        "context": old_job("ctx", ImproveJob(kind="improve_context", agent="ava"), "commerce-demo"),
        "harness": old_job("har", ImproveJob(kind="improve_harness", agent="ava"), "commerce-demo"),
        "autopilot": old_job("auto", AutopilotJob(run="commerce-demo"), "autopilot:commerce-demo"),
        "gate": old_job(
            "gate",
            GateJob(agent="ava", layer="context", candidate="sha256:" + "a" * 64),
            "commerce-demo",
        ),
    }
    for job in jobs.values():
        ctx.store.append(JobSubmitted(job=job), PERSON, T0)
    context, autopilot = jobs["context"].id, jobs["autopilot"].id
    ctx.store.append(
        JobStarted(job=context, attempt=1, pid=4001, orchestrator="old"), ORCHESTRATOR, T0
    )
    ctx.store.append(
        JobFinished(job=context, attempt=1, outcome="succeeded", exit_code=0), ORCHESTRATOR, T0
    )
    ctx.store.append(
        JobStarted(job=autopilot, attempt=1, pid=4002, orchestrator="old"), ORCHESTRATOR, T0
    )
    ctx.jobs = jobs


@when("the orchestrator reads it and ticks")
def orchestrator_ticks(ctx: Ctx) -> None:
    def launch(job: Job, attempt: int, log_file: Path) -> FakeProcess:
        ctx.launched.append(job.id)
        return FakeProcess(pid=5000 + len(ctx.launched))

    orchestrator = Orchestrator(
        store=ctx.store,
        data_dir=ctx.data,
        capacity={"ollama": 1},
        launcher=launch,  # type: ignore[arg-type]
        name="new",
        now=lambda: T0,
        command_of=lambda pid: None,  # the old processes are gone
        kill=lambda pid, sig: None,
    )
    orchestrator.step()
    orchestrator.step()


@then("it lists all four jobs")
def lists_four(ctx: Ctx) -> None:
    state = fold_jobs(ctx.store.read())
    assert {v.job.id for v in state.jobs} == {j.id for j in ctx.jobs.values()}


@then("the finished job keeps its recorded status")
def finished_kept(ctx: Ctx) -> None:
    view = fold_jobs(ctx.store.read()).get(ctx.jobs["context"].id)
    assert view is not None
    assert view.status == "succeeded"


@then(parsers.parse('the queued and running jobs are cancelled with the reason "{reason}"'))
def cancelled(ctx: Ctx, reason: str) -> None:
    assert reason == REMOVED_REASON
    state = fold_jobs(ctx.store.read())
    for name in ("harness", "autopilot", "gate"):
        view = state.get(ctx.jobs[name].id)
        assert view is not None
        assert (view.status, view.reason) == ("cancelled", reason), (name, view)


@then("none of them started")
def none_started(ctx: Ctx) -> None:
    assert ctx.launched == []
    started = [
        e.payload.job
        for e in ctx.store.read()
        if isinstance(e.payload, JobStarted) and e.payload.orchestrator == "new"
    ]
    assert started == []


@when("the Makefile is read")
def makefile_read(ctx: Ctx) -> None:
    ctx.makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    help_ = subprocess.run(
        ["make", "-s", "-C", str(REPO), "help"], capture_output=True, text=True, check=True
    )
    ctx.output = help_.stdout


@then('no target calls "habitat improve", "habitat autopilot" or "jobs submit improve"')
def no_round_targets(ctx: Ctx) -> None:
    recipes = [line for line in ctx.makefile.splitlines() if line.startswith("\t")]
    joined = "\n".join(recipes)
    rounds = r"\bimprove (context|lessons|harness|environment|model|code|meta)\b"
    assert not re.search(rounds, joined)
    assert "RUN_AT) autopilot" not in joined
    assert "habitat autopilot" not in joined
    assert "submit improve" not in joined
    assert "submit autopilot" not in joined


@then(
    '"make help" lists none of improve-context, improve-lessons, improve-harness, '
    "improve-environment, improve-model, improve-code, improve-meta and autopilot"
)
def help_lists_none(ctx: Ctx) -> None:
    names = {line.split()[0] for line in ctx.output.splitlines() if line.startswith("  ")}
    names = {re.sub(r"\x1b\[[0-9;]*m", "", n) for n in names}
    removed = {
        "improve-context", "improve-lessons", "improve-harness", "improve-environment",
        "improve-model", "improve-code", "improve-meta", "autopilot",
    }  # fmt: skip
    assert names, ctx.output
    assert not (names & removed), names & removed
