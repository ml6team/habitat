"""The orchestrator: one loop that runs the scheduler's jobs as subprocesses (note 037).

Each pass recovers jobs a previous orchestrator left running, cancels jobs of a kind note 121
removed, reaps finished processes by exit code, acts on pause and cancel requests, records
progress checkpoints from the jobs' run logs, and starts what `runnable` allows. A job that
exits 77 waits for its models (note 161): it is probed when its probe is due, queued again
when the probe answers, and ended at its deadline. The launcher, the probe and the clock are
passed in.
"""

import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from habitat_core.events import Actor
from habitat_core.jobs import (
    EX_HELD,
    EX_WAITING,
    HELD_REASON,
    REMOVED_REASON,
    Job,
    JobCheckpointed,
    JobFinished,
    JobOutcome,
    JobStarted,
    JobView,
    JobWaitExpired,
    JobWaiting,
    ModelsProbed,
    argv,
    expired_reason,
    fold_jobs,
    job_deadline,
    retired,
    runnable,
)

from habitat_control.ports import RecordUnavailable
from habitat_control.shell.jobstore import JobStore, scheduler_dir
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import stores_at

EX_TEMPFAIL = 75
# A job killed by one of these was stopped, which says nothing about the job (B037.13);
# SIGKILL may be the kernel's out-of-memory killer, so it counts as a failure.
STOP_SIGNALS = frozenset({signal.SIGTERM, signal.SIGINT, signal.SIGHUP})
ORCHESTRATOR = Actor(kind="system", id="orchestrator")
CHECKPOINT_EVERY = timedelta(seconds=20)


class Process(Protocol):
    @property
    def pid(self) -> int: ...
    def poll(self) -> int | None: ...
    def send_signal(self, sig: int) -> None: ...


Launcher = Callable[[Job, int, Path], Process]
# Design note 161: what a waiting job's model routes say: none when they answer, else what
# was found, in a few words.
Probe = Callable[[Job], str | None]
AWAY_REASON = "its models stayed away"
REASON_LIMIT = 300
TAIL_BYTES = 4096


def last_line(log_file: Path) -> str:
    """The last line with text of a job's attempt log, which is the error the job printed
    (B161.11); empty when there is none."""
    try:
        with log_file.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - TAIL_BYTES))
            tail = handle.read().decode(errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    return lines[-1][:REASON_LIMIT] if lines else ""


def habitat_command() -> tuple[str, ...]:
    """The CLI as this interpreter runs it: the same environment natively and in the image."""
    return (sys.executable, "-m", "habitat_control.cli")


def subprocess_launcher(environ: Mapping[str, str] | None = None) -> Launcher:
    def launch(job: Job, attempt: int, log_file: Path) -> Process:  # noqa: ARG001
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("ab") as out:
            return subprocess.Popen(
                [*habitat_command(), *argv(job)],
                stdout=out,
                stderr=subprocess.STDOUT,
                env=dict(environ if environ is not None else os.environ),
                start_new_session=True,
            )

    return launch


def command_line(pid: int) -> str | None:
    """A live process's command line, its arguments joined by spaces; None when there is none."""
    proc = Path(f"/proc/{pid}/cmdline")
    if Path("/proc/self").exists():
        try:
            raw = proc.read_bytes()
        except OSError:
            return None
        return " ".join(part.decode(errors="replace") for part in raw.split(b"\0") if part) or None
    # macOS has no /proc; ps prints the whole command.
    shown = subprocess.run(
        ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return shown.stdout.strip() or None


def runs_job(command: str, job: Job) -> bool:
    """Whether a command line is this job's own process (B037.10): pids are reused."""
    return command.endswith(" ".join(("-m", "habitat_control.cli", *argv(job))))


def send(pid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, sig)


def outcome_of(code: int, view: JobView) -> JobOutcome:
    """What an exit code means for a job, given the requests made of it (B037.5)."""
    if code == 0:
        return "succeeded"
    if code == EX_HELD:
        return "paused"
    if view.cancel_requested:
        return "cancelled"
    if view.pause_requested:
        return "paused"
    if code == EX_TEMPFAIL or -code in STOP_SIGNALS:
        return "interrupted"
    return "failed"


@dataclass
class _Running:
    process: Process
    attempt: int
    signalled: datetime | None = None
    checkpointed: datetime | None = None
    seq: int = -1


def run_log_tail(data_dir: Path, run: str) -> tuple[int, str] | None:
    """The last complete envelope's seq and hash in a run's log, from the store (design note
    150 §8): its head. None for no such run, an empty log, or one the store cannot read now
    (the checkpoint waits for the next pass); a line still being appended is not yet in it
    (B094.5)."""
    try:
        found = stores_at(data_dir).runs.log(run)
        seq, head = found.head() if found is not None else (-1, "")
    except (StoreError, RecordUnavailable):
        return None
    return (seq, head) if seq >= 0 else None


@dataclass
class Orchestrator:
    store: JobStore
    data_dir: Path
    capacity: Mapping[str, int]
    launcher: Launcher
    name: str = field(default_factory=lambda: f"orchestrator-{os.getpid()}")
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    command_of: Callable[[int], str | None] = command_line
    kill: Callable[[int, int], None] = send
    # Unset: every probe answers, so a waiting job's next attempt is its probe (note 161).
    probe: Probe = lambda _: None
    grace: timedelta = timedelta(seconds=30)
    running: dict[str, _Running] = field(default_factory=lambda: dict[str, _Running]())
    # Jobs that outlived the orchestrator that started them, and when they were last signalled.
    orphans: dict[str, datetime] = field(default_factory=lambda: dict[str, datetime]())
    notes: list[str] = field(default_factory=lambda: list[str]())

    def _record(
        self,
        payload: JobStarted
        | JobFinished
        | JobCheckpointed
        | JobWaiting
        | ModelsProbed
        | JobWaitExpired,
    ) -> None:
        self.store.append(payload, ORCHESTRATOR, self.now())

    def log_file(self, job: str, attempt: int) -> Path:
        return scheduler_dir(self.data_dir) / "jobs" / f"{job}-{attempt}.log"

    def step(self) -> None:
        """One pass of the loop (B037.5 to B037.7)."""
        state = fold_jobs(self.store.read())
        views = {v.job.id: v for v in state.jobs}
        for job, held in list(self.running.items()):
            code = held.process.poll()
            if code is None:
                continue
            view = views[job]
            if code == EX_WAITING:
                # Design note 161 (B161.11): its models stayed away. No attempt is used; the
                # fold lets a cancel or a pause asked meanwhile win.
                tail = run_log_tail(self.data_dir, view.job.run)
                self._record(
                    JobWaiting(
                        job=job,
                        attempt=held.attempt,
                        reason=last_line(self.log_file(job, held.attempt)) or AWAY_REASON,
                        exit_code=code,
                        seq=None if tail is None else tail[0],
                    )
                )
                self.notes.append(f"{job} waits for its models (exit {code})")
                del self.running[job]
                continue
            outcome = outcome_of(code, view)
            reason = HELD_REASON if code == EX_HELD else ""
            self._record(
                JobFinished(
                    job=job, attempt=held.attempt, outcome=outcome, exit_code=code, reason=reason
                )
            )
            self.notes.append(f"{job} {outcome} (exit {code})")
            del self.running[job]
        self._recover(fold_jobs(self.store.read()).jobs, self.now())
        self._retire()
        self._wait(fold_jobs(self.store.read()).jobs, self.now())
        state = fold_jobs(self.store.read())
        now = self.now()
        for view in state.jobs:
            held = self.running.get(view.job.id)
            if held is None or not (view.pause_requested or view.cancel_requested):
                continue
            if held.signalled is None:
                held.process.send_signal(signal.SIGTERM)
                held.signalled = now
            elif now - held.signalled > self.grace:
                # A second signal stops the run at once; it resumes from its log (note 036).
                held.process.send_signal(signal.SIGTERM)
                held.signalled = now
        for view in state.jobs:
            held = self.running.get(view.job.id)
            if held is None:
                continue
            if held.checkpointed is not None and now - held.checkpointed < CHECKPOINT_EVERY:
                continue
            tail = run_log_tail(self.data_dir, view.job.run)
            if tail is not None and tail[0] > held.seq:
                self._record(
                    JobCheckpointed(job=view.job.id, run=view.job.run, seq=tail[0], head=tail[1])
                )
                held.seq, held.checkpointed = tail[0], now
        for job in runnable(fold_jobs(self.store.read()), now, self.capacity):
            view = fold_jobs(self.store.read()).get(job)
            if view is None:
                continue
            attempt = view.attempt + 1
            process = self.launcher(view.job, attempt, self.log_file(job, attempt))
            self.running[job] = _Running(process=process, attempt=attempt)
            self._record(
                JobStarted(job=job, attempt=attempt, pid=process.pid, orchestrator=self.name)
            )
            self.notes.append(f"{job} started (attempt {attempt})")

    def _recover(self, views: Sequence[JobView], now: datetime) -> None:
        """Jobs recorded running that this orchestrator did not start (B037.6, B037.10, B037.11)."""
        for view in views:
            job = view.job.id
            if view.status != "running" or job in self.running:
                continue
            command = None if view.pid is None else self.command_of(view.pid)
            if view.pid is not None and command is not None and runs_job(command, view.job):
                signalled = self.orphans.get(job)
                if signalled is None or now - signalled > self.grace:
                    sig = signal.SIGTERM if signalled is None else signal.SIGKILL
                    self.kill(view.pid, sig)
                    self.orphans[job] = now
                    self.notes.append(f"{job} outlived its orchestrator: sent {sig.name}")
                continue
            self.orphans.pop(job, None)
            self._record(
                JobFinished(
                    job=job,
                    attempt=max(view.attempt, 1),
                    outcome=outcome_of(EX_TEMPFAIL, view),
                    reason="the orchestrator that started it is gone",
                )
            )
            self.notes.append(f"{job} recovered as interrupted")

    def _wait(self, views: Sequence[JobView], now: datetime) -> None:
        """Design note 161: a waiting job past its deadline is ended (B161.3); one whose
        probe is due is probed, and queued again by the fold when the probe answers (B161.5,
        B161.12). A probe that raises found nothing."""
        for view in views:
            if view.status != "waiting":
                continue
            job = view.job.id
            deadline = job_deadline(view.job)
            if deadline is not None and now >= deadline:
                self._record(JobWaitExpired(job=job, reason=expired_reason(view)))
                self.notes.append(f"{job} failed: its models never came back before its deadline")
                continue
            if view.not_before is not None and view.not_before > now:
                continue
            try:
                found = self.probe(view.job)
            except Exception as error:
                found = f"the probe failed: {type(error).__name__}"
            self._record(ModelsProbed(job=job, answered=found is None, detail=found or ""))
            self.notes.append(f"{job} probed: " + ("its models answer" if found is None else found))

    def _retire(self) -> None:
        """Cancel the jobs of a kind note 121 removed (B121.2). One still running under a live
        process is stopped by `_recover` first and cancelled once it is recorded interrupted."""
        for view in retired(fold_jobs(self.store.read())):
            if view.status == "running":
                continue
            self._record(
                JobFinished(
                    job=view.job.id,
                    attempt=max(view.attempt, 1),
                    outcome="cancelled",
                    reason=REMOVED_REASON,
                )
            )
            self.notes.append(f"{view.job.id} cancelled: {REMOVED_REASON}")

    def shutdown(self, wait: Callable[[float], None]) -> None:
        """Stop every job this orchestrator runs; the next orchestrator resumes them."""
        for held in self.running.values():
            held.process.send_signal(signal.SIGTERM)
        deadline = self.now() + self.grace
        while self.running and self.now() < deadline:
            wait(0.5)
            for job, held in list(self.running.items()):
                code = held.process.poll()
                if code is not None:
                    self._record(
                        JobFinished(
                            job=job,
                            attempt=held.attempt,
                            outcome="succeeded" if code == 0 else "interrupted",
                            exit_code=code,
                            reason="the orchestrator stopped",
                        )
                    )
                    del self.running[job]
        for held in self.running.values():
            held.process.send_signal(signal.SIGKILL)
