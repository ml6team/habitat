"""Step definitions for features/log_readers.feature (design note 094). Offline: the sample
run's log copied to a data directory, with half of one more envelope appended as a writer
leaves it mid-append, or a complete line that is not an event."""

import ast
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from habitat_core.events import Actor, ClockAdvanced, GateDecided, Log, append, envelope_json
from habitat_core.jobs import GateJob, Job, JobEnvelope, JobSubmitted
from habitat_core.jsonl import Loaded, Rejected, load
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import (
    app,
)
from habitat_control.shell.jobstore import JobStore
from habitat_control.shell.orchestrator import run_log_tail
from habitat_control.shell.store import StoreError, latest_log, load_log

scenarios("log_readers.feature")

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "fixtures" / "sample-run" / "events.jsonl"
REFERENCE = REPO / "examples" / "commerce-demo"
CONTROL_SRC = REPO / "apps" / "control" / "src" / "habitat_control"
RUN = "sample-run"
AT = datetime(2026, 10, 10, 18, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="test")
# The sample run's harness decision for ben that still waits for a person (seq 1439).
WAITING = 1439


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.data = tmp / "runs"
        self.log_path = self.data / RUN / "events.jsonl"
        self.jobs_path = self.data / "scheduler" / "events.jsonl"
        self.sample: Log = ()
        self.read: Loaded | Rejected | Log | None = None
        self.output = ""
        self.exit_code = 0
        self.tail: tuple[int, str] | None = None
        self.rest = ""
        self.jobs: tuple[JobEnvelope, ...] | StoreError | None = None
        self.written_jobs: tuple[JobEnvelope, ...] = ()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def sample_log() -> Log:
    loaded = load(SAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    return loaded.log


def next_line(log: Log) -> str:
    """The envelope a writer would append next, as its line."""
    minute = 1960
    extended = append(log, run=RUN, at=AT, actor=SYSTEM, payload=ClockAdvanced(minute=minute))
    return envelope_json(extended[-1]) + "\n"


def write_sample(ctx: Ctx, tail: str) -> None:
    ctx.sample = sample_log()
    ctx.log_path.parent.mkdir(parents=True, exist_ok=True)
    ctx.log_path.write_text(SAMPLE.read_text(encoding="utf-8") + tail, encoding="utf-8")


@given("the sample run's log whose last line is complete but not an event")
def damaged(ctx: Ctx) -> None:
    write_sample(ctx, '{"seq": 2753, "payload": \n')


@given("the sample run's log whose last line is half written")
def half_written(ctx: Ctx) -> None:
    line = next_line(sample_log())
    write_sample(ctx, line[: len(line) // 2])


def invoke(ctx: Ctx, *arguments: str) -> None:
    result = CliRunner().invoke(
        app, list(arguments), env={**os.environ, "HABITAT_DATA_DIR": str(ctx.data)}
    )
    ctx.output, ctx.exit_code = result.output, result.exit_code


@when("the shared reader reads it")
def shared_reader(ctx: Ctx) -> None:
    ctx.read = load_log(ctx.log_path)


@then(parsers.parse("it is refused naming line {line:d}"))
def refused(ctx: Ctx, line: int) -> None:
    assert isinstance(ctx.read, Rejected), ctx.read
    assert f"line {line}" in ctx.read.problems[0].render()


@when('"habitat replay --check-only" checks it')
def replay_checks(ctx: Ctx) -> None:
    invoke(ctx, "replay", str(ctx.log_path), "--check-only")


@then(parsers.parse("the command fails naming line {line:d}"))
def command_fails(ctx: Ctx, line: int) -> None:
    assert ctx.exit_code != 0, ctx.output
    assert f"line {line}" in ctx.output, ctx.output


# --- B094.2 --------------------------------------------------------------------------------

PARSERS = frozenset({"load", "parse_jsonl"})


def imports_parsers(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "habitat_core.jsonl"
            and any(alias.name in PARSERS for alias in node.names)
        ):
            return True
        if isinstance(node, ast.Import) and any(a.name == "habitat_core.jsonl" for a in node.names):
            return True
        if isinstance(node, ast.Attribute) and node.attr in PARSERS:
            value = node.value
            if isinstance(value, ast.Name) and value.id == "jsonl":
                return True
    return False


@when("control's source is walked", target_fixture="importers")
def walk() -> list[str]:
    return sorted(
        str(path.relative_to(CONTROL_SRC))
        for path in CONTROL_SRC.rglob("*.py")
        if imports_parsers(path)
    )


@then("only shell/store.py imports load or parse_jsonl from habitat_core.jsonl")
def only_store(importers: list[str]) -> None:
    assert importers == ["shell/store.py"], importers


# --- B094.3 --------------------------------------------------------------------------------


def waiting_decision() -> int:
    found = next(e for e in sample_log() if e.seq == WAITING)
    assert isinstance(found.payload, GateDecided)
    return found.seq


COMMANDS = {
    "habitat replay --check-only": lambda ctx: ("replay", str(ctx.log_path), "--check-only"),
    "habitat town replay-check": lambda ctx: ("town", "replay-check", RUN),
    "habitat rescore": lambda ctx: (
        "rescore", "--log", str(ctx.log_path), "--decision", str(waiting_decision()),
        "--workspace", str(REFERENCE),
    ),
    "habitat scorecard": lambda ctx: ("scorecard", "--workspace", str(REFERENCE), "--run", RUN),
    "habitat requests list": lambda ctx: (
        "requests", "list", "--workspace", str(REFERENCE), "--run", RUN,
    ),
}  # fmt: skip


@when(parsers.parse('"{command}" runs on it'))
def runs_on(ctx: Ctx, command: str) -> None:
    invoke(ctx, *COMMANDS[command](ctx))


@then(parsers.parse('it succeeds and prints "{printed}"'))
def succeeds(ctx: Ctx, printed: str) -> None:
    assert ctx.exit_code == 0, ctx.output
    assert printed in ctx.output, ctx.output


# --- B094.4 --------------------------------------------------------------------------------


@when("the orchestrator's page asks for the latest run")
def page_reads(ctx: Ctx) -> None:
    ctx.read = latest_log(ctx.data)


@then(parsers.parse("it holds the sample run's {count:d} events"))
def holds_events(ctx: Ctx, count: int) -> None:
    assert isinstance(ctx.read, tuple), ctx.read
    assert len(ctx.read) == count == len(ctx.sample)
    assert ctx.read[-1].hash == ctx.sample[-1].hash


@when("the orchestrator reads the run's tail")
def reads_tail(ctx: Ctx) -> None:
    ctx.tail = run_log_tail(ctx.data, RUN)


@then(parsers.parse("it names seq {seq:d} and that envelope's hash"))
def names_tail(ctx: Ctx, seq: int) -> None:
    assert ctx.tail == (seq, ctx.sample[seq].hash)


# --- B094.6 --------------------------------------------------------------------------------


def two_jobs(ctx: Ctx) -> list[str]:
    store = JobStore(ctx.jobs_path)
    for name in ("one", "two"):
        job = Job(
            id=f"gate-{name}",
            spec=GateJob(agent="ava", layer="context", candidate=f"sha256:{name}"),
            workspace=str(REFERENCE),
            profile="test",
            run=RUN,
        )
        store.append(JobSubmitted(job=job), SYSTEM, AT)
    ctx.written_jobs = store.read()
    return ctx.jobs_path.read_text(encoding="utf-8").splitlines(keepends=True)


@given("a scheduler's log of two jobs whose last line is half written")
def jobs_half_written(ctx: Ctx) -> None:
    first, last = two_jobs(ctx)
    half = len(last) // 2
    ctx.jobs_path.write_text(first + last[:half], encoding="utf-8")
    ctx.rest = last[half:]


@given("a scheduler's log of two jobs whose last line is complete but not a job event")
def jobs_damaged(ctx: Ctx) -> None:
    first, _ = two_jobs(ctx)
    ctx.jobs_path.write_text(first + '{"seq": 1, "payload": \n', encoding="utf-8")


@when("the scheduler's log is read")
def jobs_read(ctx: Ctx) -> None:
    try:
        ctx.jobs = JobStore(ctx.jobs_path).read()
    except StoreError as error:
        ctx.jobs = error


@when("the rest of that line is written")
def jobs_finish_line(ctx: Ctx) -> None:
    with ctx.jobs_path.open("a", encoding="utf-8") as handle:
        handle.write(ctx.rest)


@then("it holds the job events before that line")
def jobs_before(ctx: Ctx) -> None:
    assert ctx.jobs == ctx.written_jobs[:1], ctx.jobs


@then("it holds every job event")
def jobs_every(ctx: Ctx) -> None:
    assert ctx.jobs == ctx.written_jobs, ctx.jobs


@then("the read is refused as not a scheduler log")
def jobs_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.jobs, StoreError), ctx.jobs
    assert "not a scheduler log" in str(ctx.jobs)
