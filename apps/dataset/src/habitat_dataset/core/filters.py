"""The filters every tool takes (design note 159 §4): experiment, experiment run, loop,
department, process, agent, case and outcome, and a run to tell two cases of one id apart.

The workspace and the environment are not filters (B159.25): they are fixed by the address
the server was started with, and a request that names one is refused as unknown.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any

from habitat_dataset.core.query import Refused

OUTCOMES = ("pass", "fail", "none")

# A unit's verdict in one word: a step's own grade, else its case's outcome, else none. A
# case without a verdict is never a pass (note 159 §2).
STEP_VERDICT = (
    "CASE WHEN s.outcome = 'pass' THEN 'pass' WHEN s.outcome IS NOT NULL THEN 'fail' "
    "WHEN c.outcome = 'right' THEN 'pass' WHEN c.outcome = 'wrong' THEN 'fail' ELSE 'none' END"
)
CASE_VERDICT = (
    "CASE WHEN c.outcome = 'right' THEN 'pass' WHEN c.outcome = 'wrong' THEN 'fail' ELSE 'none' END"
)

# The steps a tool reads, each with its verdict. Written against the contract's view names
# with no schema: the search path decides the partition.
STEPS = (
    "SELECT s.run, s.case_id, s.step, s.episode, s.trace_id, s.department, s.agent, s.task, "
    "s.process, s.experiment, s.loop, s.started_at, s.seconds, s.to_person, "
    f"{STEP_VERDICT} AS verdict "
    "FROM steps s LEFT JOIN cases c ON c.run = s.run AND c.case_id = s.case_id"
)


@dataclass(frozen=True)
class Where:
    experiment: str | None = None
    experiment_run: int | None = None
    loop: int | None = None
    department: str | None = None
    process: str | None = None
    agent: str | None = None
    case: str | None = None
    outcome: str | None = None
    run: str | None = None

    def names(self) -> tuple[str, ...]:
        return tuple(f.name for f in fields(self) if getattr(self, f.name) is not None)


NUMBERS = ("experiment_run", "loop")
FILTERS = tuple(f.name for f in fields(Where))


def where_of(given: object) -> Where | Refused:
    """The filters of a request, or why they are refused: an unknown name (a workspace and
    an environment among them), a value of the wrong kind, an outcome that is no outcome."""
    if given is None:
        return Where()
    if not isinstance(given, Mapping):
        return Refused("`where` is an object of filters")
    found: dict[str, Any] = {}
    for key, value in given.items():  # pyright: ignore[reportUnknownVariableType]
        name = str(key)  # pyright: ignore[reportUnknownArgumentType]
        if name not in FILTERS:
            return Refused(f"unknown filter {name!r}: the filters are {', '.join(FILTERS)}")
        if value is None:
            continue
        if name in NUMBERS:
            if isinstance(value, bool) or not isinstance(value, int):
                return Refused(f"the filter {name!r} is a whole number")
        elif not isinstance(value, str):
            return Refused(f"the filter {name!r} is text")
        found[name] = value
    if found.get("outcome") not in (None, *OUTCOMES):
        return Refused(f"the filter 'outcome' is one of {', '.join(OUTCOMES)}")
    return Where(**found)


def conditions(where: Where, alias: str = "u") -> tuple[tuple[str, ...], tuple[Any, ...]]:
    """The filters as SQL conditions on a unit (a row of `STEPS`, or a case with the same
    column names) and their parameters. An experiment run selects the cases whose indexed
    interactions carry it, since only the index records it per row."""
    columns = {
        "experiment": "experiment", "loop": "loop", "department": "department",
        "process": "process", "agent": "agent", "case": "case_id", "outcome": "verdict",
        "run": "run",
    }  # fmt: skip
    parts: list[str] = []
    values: list[Any] = []
    for name in where.names():
        if name == "experiment_run":
            parts.append(
                f"({alias}.run, {alias}.case_id) IN "
                "(SELECT i.run, i.case_id FROM interactions i WHERE i.experiment_run = %s)"
            )
        else:
            parts.append(f"{alias}.{columns[name]} = %s")
        values.append(getattr(where, name))
    return tuple(parts), tuple(values)


def clause(where: Where, alias: str = "u", *more: str) -> tuple[str, tuple[Any, ...]]:
    """`WHERE ...` for the filters and any further conditions; empty when there are none."""
    parts, values = conditions(where, alias)
    every = (*parts, *more)
    return (" WHERE " + " AND ".join(every) if every else ""), values
