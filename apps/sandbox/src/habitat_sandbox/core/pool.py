"""The pool backend's pure parts (design note 074): the spec the pool declares, and what a
worker's answer means.

The pool starts no container itself, so its spec describes the compose workers rather than a
command line; its hash names the policy on every answer, as the `docker` backend's does.
"""

import json
from dataclasses import dataclass
from typing import cast

from habitat_core.problems import Problem

from .outcome import Outcome, classify
from .spec import Mount, Runtime, SandboxSpec

POOL_IMAGE = "habitat/sandbox:dev"
POOL_WALL_S = 20.0
SUITES_TARGET = "/opt/habitat/suites"
BUSY = "pool_busy"


def pool_spec(runtime: Runtime) -> SandboxSpec:
    """What every compose worker runs with (B074.6 checks compose.yaml against the same)."""
    return SandboxSpec(
        image=POOL_IMAGE,
        runtime=runtime,
        network="none",
        wall_s=POOL_WALL_S,
        ro_mounts=(Mount(source="constitution/plugins", target=SUITES_TARGET),),
        worker_command=("python", "-I", "-m", "habitat_sandbox.pool_worker"),
    )


@dataclass(frozen=True, slots=True)
class Answer:
    """A worker's answer header. The worker's own code writes it; a call that died inside the
    sandbox leaves no header at all."""

    exit_code: int | None
    timed_out: bool
    stderr_tail: str
    wall_ms: float


def read_header(raw: bytes) -> Answer | None:
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    data = cast("dict[str, object]", found)
    code = data.get("exit_code")
    wall = data.get("wall_ms", 0.0)
    return Answer(
        exit_code=code if isinstance(code, int) else None,
        timed_out=data.get("timed_out") is True,
        stderr_tail=str(data.get("stderr_tail", "")),
        wall_ms=float(wall) if isinstance(wall, int | float) else 0.0,
    )


def outcome_of(answer: Answer | None) -> Outcome:
    """As the `docker` backend classifies (note 006), and a worker that closed without an
    answer died inside its sandbox: a violation (B074.4)."""
    if answer is None:
        return "violation"
    return classify(answer.exit_code, timed_out=answer.timed_out)


def busy_problem(waited_s: float) -> Problem:
    return Problem(
        code=BUSY,
        message=f"every sandbox pool worker stayed busy or restarting for {waited_s:g} s",
        path="pool",
    )
