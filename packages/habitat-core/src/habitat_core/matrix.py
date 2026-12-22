"""The score matrix: recorded attempts per configuration class and task (note 032). Pure.

RouterBench's precomputed-outcome method: every class attempts every matrix task K times
as real episodes, once; a simulated day then answers each case with one of those attempts.
"""

from collections.abc import Mapping
from typing import Literal

from pydantic import Field

from .artefacts import artifact_id
from .canonical import canonical_json, sha256_hex
from .context import AgentContext
from .domain import Value
from .draws import uniform
from .floor_types import UsageTotals
from .world import Outcome

MATRIX_KIND = "score_matrix"
CLASS_ASSUMPTION = (
    "Agents share a configuration class when their context instructions and lessons, harness "
    "and model routes are equal; role cards, which differ only in the departments they list, "
    "are excluded."
)


class Attempt(Value):
    passed: bool
    minutes: int = Field(ge=0)
    termination: str = ""
    handed_off: bool = False
    usage: UsageTotals | None = None
    episode_id: str | None = None
    trajectory: str | None = None
    failed_checks: tuple[str, ...] = ()


class Cell(Value):
    configuration: str
    department: str
    task_id: str
    attempts: tuple[Attempt, ...] = Field(min_length=1)


class ScoreMatrix(Value):
    version: Literal[0] = 0
    workspace: str
    profile: str
    built_from: str
    by: Literal["behaviour", "agent"] = "behaviour"
    tasks: dict[str, tuple[str, ...]]
    classes: dict[str, str]
    cells: tuple[Cell, ...]
    assumption: str = CLASS_ASSUMPTION


def configuration_class(
    context: AgentContext | None,
    harness: str,
    models: Mapping[str, str],
    agent: str | None = None,
) -> str:
    """The digest of what decides behaviour; with `agent`, one class per agent instead."""
    body = {
        "instructions": dict(context.instructions) if context else {},
        "lessons": [lesson.model_dump(mode="json") for lesson in context.lessons]
        if context
        else [],
        "harness": harness,
        "models": dict(models),
        "agent": agent,
    }
    return "cfg:" + sha256_hex(canonical_json(body))[:16]


def matrix_content(matrix: ScoreMatrix) -> str:
    return canonical_json(matrix.model_dump(mode="json"))


def matrix_id(matrix: ScoreMatrix) -> str:
    return artifact_id(MATRIX_KIND, 0, matrix_content(matrix))


def attempts_of(
    matrix: ScoreMatrix, configuration: str, department: str, task_id: str
) -> tuple[Attempt, ...]:
    cell = next(
        (
            c
            for c in matrix.cells
            if c.configuration == configuration
            and c.department == department
            and c.task_id == task_id
        ),
        None,
    )
    return cell.attempts if cell else ()


def pick_attempt(
    matrix: ScoreMatrix, seed: int, case: str, agent: str, department: str, task_id: str
) -> Attempt | None:
    """The attempt a case gets: fixed by the seed, the case and the agent (B032.7)."""
    configuration = matrix.classes.get(agent)
    if configuration is None:
        return None
    attempts = attempts_of(matrix, configuration, department, task_id)
    if not attempts:
        return None
    index = int(uniform(seed, "attempt", case, agent) * len(attempts))
    return attempts[min(index, len(attempts) - 1)]


def matrix_outcome(
    matrix: ScoreMatrix, seed: int, case: str, agent: str, department: str, task_id: str
) -> Outcome | None:
    attempt = pick_attempt(matrix, seed, case, agent, department, task_id)
    if attempt is None:
        return None
    return Outcome(
        passed=attempt.passed,
        minutes=attempt.minutes,
        termination=attempt.termination,
        handed_off=attempt.handed_off,
        usage=attempt.usage,
        episode_id=attempt.episode_id,
        failed_checks=attempt.failed_checks,
    )
