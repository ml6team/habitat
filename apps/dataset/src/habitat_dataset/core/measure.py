"""`metrics.measure` (design note 159 §4, B159.26 and B159.34): a figure per group with its
count, never a group of fewer than five cases, and for held-out cases never a case, a task
or an episode.

The request and its SQL are built here as values; the shell runs the SQL with the search
path of the partition asked for.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from habitat_dataset.core.filters import CASE_VERDICT, STEPS, Where, clause
from habitat_dataset.core.query import Refused

LEAST = 5
Partition = Literal["learning", "held_out"]
Unit = Literal["step", "case"]

NAMES = ("completion_rate", "wall_time", "tokens", "handovers")
NOT_BUILT = ("cost", "learning_rate")
# What a measure may be grouped by. `outcome` is the unit's verdict: pass, fail or none.
GROUPINGS = ("department", "process", "agent", "experiment", "loop", "outcome")
# Groupings and filters that would name one unit of work.
NAMING = ("case", "case_id", "task", "episode", "run", "trace", "trace_id", "step")
STEP_ONLY = ("department", "agent")
SCHEMAS: Mapping[Partition, str] = {"learning": "analysis", "held_out": "analysis_held_out"}


@dataclass(frozen=True)
class Measure:
    name: str
    by: tuple[str, ...]
    where: Where
    partition: Partition
    unit: Unit


@dataclass(frozen=True)
class Group:
    key: Mapping[str, Any]
    cases: int
    figures: Mapping[str, Any]


def measure_of(name: str, by: Sequence[str], where: Where, partition: str) -> Measure | Refused:
    """B159.26, B159.34: the measure asked for, or why it is refused. A measure grouped or
    filtered by department or agent counts steps (a case at one department); any other
    counts cases."""
    if name in NOT_BUILT:
        return Refused(f"the measure {name!r} is not built; the measures are {', '.join(NAMES)}")
    if name not in NAMES:
        return Refused(f"unknown measure {name!r}: the measures are {', '.join(NAMES)}")
    if partition not in SCHEMAS:
        return Refused("the partition is learning or held_out")
    for column in by:
        if column in NAMING:
            return Refused(
                f"a measure has no grouping by {column}: it returns figures, never a unit of work"
            )
        if column not in GROUPINGS:
            return Refused(f"unknown grouping {column!r}: the groupings are {', '.join(GROUPINGS)}")
    if len(set(by)) != len(by):
        return Refused("a grouping is named once")
    if partition == "held_out" and (where.case is not None or where.run is not None):
        return Refused("a measure on held-out cases takes no filter that names a case or a run")
    by_step = any(c in STEP_ONLY for c in by) or where.department is not None
    unit: Unit = "step" if by_step or where.agent is not None else "case"
    return Measure(
        name, tuple(by), where, "held_out" if partition == "held_out" else "learning", unit
    )


FIGURES: Mapping[str, str] = {
    "completion_rate": (
        "count(*) FILTER (WHERE u.verdict = 'pass') AS passed, "
        "count(*) FILTER (WHERE u.verdict <> 'none') AS judged, "
        "count(*) FILTER (WHERE u.verdict = 'none') AS no_verdict, "
        "(count(*) FILTER (WHERE u.verdict = 'pass'))::double precision "
        "/ nullif(count(*) FILTER (WHERE u.verdict <> 'none'), 0) AS rate"
    ),
    "wall_time": (
        "count(u.seconds) AS timed, avg(u.seconds) AS mean_seconds, sum(u.seconds) AS total_seconds"
    ),
    "tokens": (
        "coalesce(sum(t.input_tokens), 0)::bigint AS input_tokens, "
        "coalesce(sum(t.cached_input_tokens), 0)::bigint AS cached_input_tokens, "
        "coalesce(sum(t.output_tokens), 0)::bigint AS output_tokens, "
        "(coalesce(sum(t.input_tokens), 0) + coalesce(sum(t.output_tokens), 0))"
        "::double precision / nullif(count(*), 0) AS mean_tokens"
    ),
    "handovers": (
        "count(*) FILTER (WHERE u.to_person) AS to_person, "
        "(count(*) FILTER (WHERE u.to_person))::double precision "
        "/ nullif(count(*), 0) AS rate"
    ),
}
CASES = (
    "SELECT c.run, c.case_id, NULL::text AS episode, NULL::text AS department, "
    "NULL::text AS agent, c.process, c.experiment, c.loop, c.seconds, c.to_person, "
    f"{CASE_VERDICT} AS verdict FROM cases c"
)
TOKENS: Mapping[Unit, str] = {
    "step": "x.run = u.run AND x.episode = u.episode",
    "case": "x.run = u.run AND x.case_id = u.case_id",
}


def measure_sql(measure: Measure) -> tuple[str, tuple[Any, ...]]:
    """The measure as one SELECT over the contract's views: a row per group with the group's
    columns, `cases` (the distinct cases in it), `units` and the figures."""
    columns = {c: ("u.verdict" if c == "outcome" else f"u.{c}") for c in measure.by}
    keys = "".join(f"{expression} AS {name}, " for name, expression in columns.items())
    tokens = (
        " LEFT JOIN LATERAL (SELECT sum(x.input_tokens) AS input_tokens, "
        "sum(x.cached_input_tokens) AS cached_input_tokens, "
        "sum(x.output_tokens) AS output_tokens FROM spans x "
        f"WHERE {TOKENS[measure.unit]}) t ON true"
        if measure.name == "tokens"
        else ""
    )
    filters, values = clause(measure.where)
    group = f" GROUP BY {', '.join(columns.values())}" if columns else ""
    order = f" ORDER BY {', '.join(columns.values())}" if columns else ""
    sql = (
        f"WITH u AS ({STEPS if measure.unit == 'step' else CASES}) "
        f"SELECT {keys}count(DISTINCT (u.run, u.case_id)) AS cases, count(*) AS units, "
        f"{FIGURES[measure.name]} FROM u{tokens}{filters}{group}{order}"
    )
    return sql, values


def suppressed(groups: Sequence[Group], least: int = LEAST) -> tuple[tuple[Group, ...], int]:
    """B159.26: the groups of at least `least` cases, and how many groups were left out."""
    kept = tuple(g for g in groups if g.cases >= least)
    return kept, len(groups) - len(kept)


def answer(measure: Measure, groups: Sequence[Group], least: int = LEAST) -> dict[str, Any]:
    """What `metrics.measure` returns: the kept groups' figures and the count left out."""
    kept, left_out = suppressed(groups, least)
    return {
        "measure": measure.name,
        "partition": measure.partition,
        "unit": measure.unit,
        "by": list(measure.by),
        "groups": [{**g.key, "cases": g.cases, **g.figures} for g in kept],
        "left_out": left_out,
        "note": f"{left_out} group(s) of fewer than {least} cases left out",
    }


DIFFERENCED = (
    f"the difference from an earlier measure is fewer than {LEAST} cases: a differenced query "
    "is refused"
)


def differenced(
    asked: Mapping[str, object],
    total: int,
    earlier: Sequence[tuple[Mapping[str, object], int]],
    least: int = LEAST,
) -> str | None:
    """Design note 172 (B172.14): why a held-out measure is refused because it narrows an
    earlier answered one by a single clause to fewer than `least` cases fewer; none when it
    may be answered. `earlier` holds each answered measure's filters and its count of cases."""
    clauses = set(asked.items())
    for filters, count in earlier:
        before = set(filters.items())
        if before < clauses and len(clauses - before) == 1 and count - total < least:
            return DIFFERENCED
    return None
