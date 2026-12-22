"""What a sandbox run produced, and how its exit is classified."""

from dataclasses import dataclass
from typing import Literal

from habitat_core.problems import Problems

from .spec import Runtime

Outcome = Literal["ok", "error", "timeout", "violation", "refused"]

VIOLATION_EXIT_CODES: frozenset[int] = frozenset({2, 137})


@dataclass(frozen=True, slots=True)
class SandboxResult:
    call_id: str
    runtime: Runtime
    policy_hash: str
    outcome: Outcome
    exit_code: int | None
    stdout: bytes
    stderr_tail: str
    problems: Problems
    wall_ms: float


def classify(exit_code: int | None, *, timed_out: bool) -> Outcome:
    """Spike 03: under gVisor, exit 2 is the sandbox dying (for example at the process
    limit) and 137 is a kill, usually memory. Both are violations unless a timeout fired."""
    if timed_out:
        return "timeout"
    if exit_code == 0:
        return "ok"
    if exit_code in VIOLATION_EXIT_CODES:
        return "violation"
    return "error"
