"""The scheduler's log as a JSONL file: the local adapter of the `JobQueue` port (note 037).

Every append takes the file's exclusive lock, reads the log, checks the chain, appends one
envelope and writes it, so the CLI and the orchestrator can both write. The log is small.
Reads take no lock and keep the lines before the last newline (note 094).
"""

import fcntl
import json
from datetime import datetime
from pathlib import Path

from habitat_core.events import Actor
from habitat_core.jobs import (
    JobEnvelope,
    JobLog,
    JobPayload,
    append_job,
    check_jobs,
    job_envelope_json,
)
from pydantic import ValidationError

from habitat_control.shell.store import StoreError, complete_lines


def _parse(text: str, path: Path) -> JobLog:
    try:
        log = tuple(
            JobEnvelope.model_validate(json.loads(line))
            for line in text.splitlines()
            if line.strip()
        )
    except (ValueError, ValidationError) as error:
        raise StoreError(f"{path}: not a scheduler log ({error})") from error
    problems = check_jobs(log)
    if problems:
        raise StoreError(f"{path}: {problems[0].render()}")
    return log


class JobStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> JobLog:
        if not self.path.exists():
            return ()
        """The complete lines: a line still being appended waits for the next read
        (B094.6)."""
        return _parse(complete_lines(self.path.read_text(encoding="utf-8")), self.path)

    def append(self, payload: JobPayload, actor: Actor, at: datetime) -> JobEnvelope:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            log = _parse(handle.read(), self.path)
            extended = append_job(log, at=at, actor=actor, payload=payload)
            if check_jobs(extended):
                raise StoreError(check_jobs(extended)[0].render())
            handle.write(job_envelope_json(extended[-1]) + "\n")
            handle.flush()
            return extended[-1]


def scheduler_dir(data_dir: Path) -> Path:
    return data_dir / "scheduler"


def job_store(data_dir: Path) -> JobStore:
    return JobStore(scheduler_dir(data_dir) / "events.jsonl")
