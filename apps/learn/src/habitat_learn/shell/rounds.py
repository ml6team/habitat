"""The learn service's rounds (design note 072): one learner process per round, its checkpoint
and its stored result in the service's own volume.

A learner is `python -m habitat_learn <command>` with the request on stdin and the job API's
token in its environment, as control starts it natively. The request holds a model key, so it
is never written: a round's directory holds the learner's checkpoint, its standard error per
attempt and, once it succeeded, its result. The process launcher is a parameter.
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Protocol, cast

from habitat_core.learning import RoundCommand, RoundStart, RoundStatus
from pydantic import JsonValue

from habitat_learn.core.rounds import (
    Known,
    admit,
    attempt_of,
    learner_request,
    outcome,
    start_problems,
)

STOP_GRACE_S = 5.0
STDERR_TAIL = 4000
CHECKPOINT = "state"
RESULT = "result.json"


class Process(Protocol):
    def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]: ...
    def send_signal(self, sig: int) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...
    def poll(self) -> int | None: ...


# (command, environment, the attempt's standard-error file) -> the running learner
Launcher = Callable[[RoundCommand, Mapping[str, str], IO[bytes]], Process]


def subprocess_launcher(
    command: RoundCommand, env: Mapping[str, str], stderr: IO[bytes]
) -> Process:
    """The learner in this service's own environment, as `python -m habitat_learn` runs it."""
    return subprocess.Popen(
        [sys.executable, "-m", "habitat_learn", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr,
        env=dict(env),
    )


class RefusedError(Exception):
    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class _Live:
    command: RoundCommand
    attempt: str
    process: Process
    stopping: bool = False


@dataclass
class Rounds:
    """Every round this service runs or ran, behind one lock."""

    root: Path
    launcher: Launcher = subprocess_launcher
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    live: dict[str, _Live] = field(default_factory=lambda: dict[str, _Live]())
    ended: dict[str, Known] = field(default_factory=lambda: dict[str, Known]())
    lock: threading.Lock = field(default_factory=threading.Lock)
    threads: list[threading.Thread] = field(default_factory=lambda: list[threading.Thread]())

    def directory(self, round_id: str) -> Path:
        return self.root / round_id

    def _stored(self, round_id: str) -> Known | None:
        path = self.directory(round_id) / RESULT
        if not path.is_file():
            return None
        stored = json.loads(path.read_text(encoding="utf-8"))
        return Known(
            command=stored["command"],
            state="succeeded",
            attempt=stored["attempt"],
            result=cast("dict[str, JsonValue]", stored["result"]),
        )

    def _known(self, round_id: str) -> Known | None:
        running = self.live.get(round_id)
        if running is not None:
            return Known(command=running.command, state="running", attempt=running.attempt)
        return self._stored(round_id) or self.ended.get(round_id)

    def status(self, round_id: str) -> RoundStatus | None:
        with self.lock:
            known = self._known(round_id)
        return None if known is None else _status(round_id, known)

    def post(self, round_id: str, start: RoundStart) -> RoundStatus:
        """Answer, start or supersede (B072.11); refused before anything runs (B072.1)."""
        problems = start_problems(round_id, start)
        if problems:
            raise RefusedError(problems)
        command = cast("RoundCommand", start.command)
        attempt = attempt_of(start.token)
        with self.lock:
            known = self._known(round_id)
            action = admit(known, attempt)
            if action == "answer":
                assert known is not None
                return _status(round_id, known)
            if action == "supersede":
                self._stop(round_id, "superseded by a new attempt")
            self._start(round_id, command, start, attempt)
            return _status(round_id, Known(command=command, state="running", attempt=attempt))

    def stop(self, round_id: str) -> RoundStatus | None:
        with self.lock:
            if round_id not in self.live:
                known = self._known(round_id)
                return None if known is None else _status(round_id, known)
            self._stop(round_id, "stopped on request")
            known = self._known(round_id)
        return None if known is None else _status(round_id, known)

    def shutdown(self) -> None:
        with self.lock:
            for round_id in list(self.live):
                self._stop(round_id, "the learn service stopped")

    def _start(self, round_id: str, command: RoundCommand, start: RoundStart, attempt: str) -> None:
        folder = self.directory(round_id)
        checkpoint = folder / CHECKPOINT
        checkpoint.mkdir(parents=True, exist_ok=True)
        stdin = learner_request(command, start.request, str(checkpoint)).encode()
        number = len(list(folder.glob("attempt-*.log"))) + 1
        errors = (folder / f"attempt-{number}.log").open("wb")
        env = {**self.environ, "PYTHON_DOTENV_DISABLED": "1"}
        env.pop("HABITAT_JOBS_TOKEN", None)
        if start.token:
            env["HABITAT_JOBS_TOKEN"] = start.token
        process = self.launcher(command, env, errors)
        self.live[round_id] = _Live(command=command, attempt=attempt, process=process)
        self.ended.pop(round_id, None)
        thread = threading.Thread(
            target=self._watch,
            args=(round_id, process, stdin, errors, folder / f"attempt-{number}.log"),
            daemon=True,
        )
        self.threads.append(thread)
        thread.start()

    def _watch(
        self, round_id: str, process: Process, stdin: bytes, errors: IO[bytes], log: Path
    ) -> None:
        stdout, _ = process.communicate(stdin)
        code = process.wait()
        errors.close()
        tail = log.read_bytes()[-STDERR_TAIL:].decode("utf-8", errors="replace")
        with self.lock:
            running = self.live.get(round_id)
            if running is None or running.process is not process:
                return  # superseded or stopped: _stop recorded what happened
            del self.live[round_id]
            state, result, reason = outcome(
                running.command, code, stdout.decode("utf-8", errors="replace"), tail
            )
            known = Known(
                command=running.command,
                state=state,
                attempt=running.attempt,
                result=result,
                reason=reason,
            )
            if state == "succeeded":
                stored = {"command": running.command, "attempt": running.attempt, "result": result}
                path = self.directory(round_id) / RESULT
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(stored, sort_keys=True), encoding="utf-8")
                temporary.replace(path)
            else:
                self.ended[round_id] = known

    def _stop(self, round_id: str, reason: str) -> None:
        """SIGTERM, then SIGKILL after the grace period; the round is interrupted. The
        checkpoint stays, so the next attempt resumes from it."""
        running = self.live.pop(round_id)
        running.stopping = True
        with contextlib.suppress(ProcessLookupError, OSError):
            running.process.send_signal(signal.SIGTERM)
        try:
            running.process.wait(timeout=STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, OSError):
                running.process.send_signal(signal.SIGKILL)
            running.process.wait()
        self.ended[round_id] = Known(
            command=running.command, state="interrupted", attempt=running.attempt, reason=reason
        )


def _status(round_id: str, known: Known) -> RoundStatus:
    return RoundStatus(
        round=round_id,
        command=known.command,
        state=known.state,
        attempt=known.attempt,
        result=known.result,
        reason=known.reason,
    )
