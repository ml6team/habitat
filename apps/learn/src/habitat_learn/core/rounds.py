"""Rounds on the learn service (design note 072). Pure.

What a posted round may do, given what the service already knows of it; what a learner's exit
means; where its checkpoint goes. The service's shell runs the learners and keeps the files.
"""

import hashlib
from typing import Literal

from habitat_core.domain import Value
from habitat_core.learning import (
    ROUND_COMMANDS,
    ROUND_REQUESTS,
    ROUND_RESULTS,
    RoundCommand,
    RoundStart,
    RoundState,
    round_id_problem,
)
from pydantic import JsonValue, ValidationError

EX_TEMPFAIL = 75
NO_TOKEN = "none"

Admission = Literal["answer", "start", "supersede"]


class Known(Value):
    """What the service knows of a round: a live learner's attempt, or a stored outcome."""

    command: RoundCommand
    state: RoundState
    attempt: str
    result: dict[str, JsonValue] | None = None
    reason: str = ""


def attempt_of(token: str | None) -> str:
    """A digest that names the attempt; the token itself is never kept (B072.12)."""
    if token is None:
        return NO_TOKEN
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def start_problems(round_id: str, start: RoundStart) -> tuple[str, ...]:
    """Why a posted round cannot start (B072.1); empty when it can."""
    problems: list[str] = []
    found = round_id_problem(round_id)
    if found is not None:
        problems.append(found)
    if start.command not in ROUND_COMMANDS:
        problems.append(f"the command must be one of {', '.join(ROUND_COMMANDS)}")
        return tuple(problems)
    command: RoundCommand = start.command
    try:
        ROUND_REQUESTS[command].model_validate(start.request)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        problems.append(f"the request is not a {command} request: {where} {first['msg']}")
    if not start.token:
        problems.append(f"a {command} round needs the job API's token")
    return tuple(problems)


def admit(known: Known | None, attempt: str) -> Admission:
    """What a new post of a round does (B072.11): answer what is known, start a learner, or
    stop the earlier attempt's learner and start this one."""
    if known is None:
        return "start"
    if known.state == "succeeded":
        return "answer"
    if known.state == "running":
        return "answer" if known.attempt == attempt else "supersede"
    return "start"


def learner_request(command: RoundCommand, request: dict[str, JsonValue], checkpoint: str) -> str:
    """The request the learner reads on stdin: the posted one, with its checkpoint in the
    service's own volume when the command keeps one (control's path means nothing here)."""
    value = ROUND_REQUESTS[command].model_validate(request)
    if "run_dir" in type(value).model_fields:
        value = value.model_copy(update={"run_dir": checkpoint})
    return value.model_dump_json()


def result_of(command: RoundCommand, stdout: str) -> dict[str, JsonValue] | None:
    """The learner's result: its last non-empty line on stdout, valid for the command."""
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        return None
    try:
        found = ROUND_RESULTS[command].model_validate_json(lines[-1])
    except ValidationError:
        return None
    return found.model_dump(mode="json")


def outcome(
    command: RoundCommand, code: int, stdout: str, stderr_tail: str
) -> tuple[RoundState, dict[str, JsonValue] | None, str]:
    """A learner's exit (B072.12): 0 with a result is succeeded, 75 interrupted, anything
    else failed with the tail of its standard error."""
    if code == 0:
        result = result_of(command, stdout)
        if result is not None:
            return "succeeded", result, ""
        return "failed", None, "the learner exited 0 without a result"
    if code == EX_TEMPFAIL:
        return "interrupted", None, "the learner stopped: its job API stopped answering"
    tail = stderr_tail.strip()[-500:]
    return "failed", None, f"the learner exited {code}" + (f": {tail}" if tail else "")
