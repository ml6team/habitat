"""The tools' answers (design note 159 §4): each reads the contract's views through the
server's one address and returns JSON. `interactions` and `traces` read the learning
partition only (B159.24); `metrics` returns aggregates (B159.26).
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from habitat_dataset.core.filters import STEPS, Where, clause, where_of
from habitat_dataset.core.measure import SCHEMAS, Group, Measure, answer, measure_of, measure_sql
from habitat_dataset.core.query import Refused, one_select
from habitat_dataset.core.tools import SERVERS, TABLES
from habitat_dataset.shell.db import Database, Refusal, Rows

Arguments = Mapping[str, Any]
Handler = Callable[[Database, Arguments], dict[str, Any]]
SPAN_KINDS = ("model", "tool", "handover", "other", "all")
PLACE = ("experiment", "experiment_run", "loop", "department", "process", "agent", "step", "turn")
INTERACTION = (
    "i.id, i.trace_id, i.span_id, i.run, i.case_id, i.episode, i.kind, i.speaker, i.tool, "
    "i.failed, i.at, i.experiment, i.experiment_run, i.loop, i.department, i.process, i.agent, "
    "i.step, i.turn, i.ordinal"
)


def _where(arguments: Arguments) -> Where:
    found = where_of(arguments.get("where"))
    if isinstance(found, Refused):
        raise Refusal(found.reason)
    return found


def _known(server: str, tool: str, arguments: Arguments) -> None:
    """No argument but the tool's own: a workspace or an environment is none (B159.25)."""
    spec = next(t for t in SERVERS[server] if t.name == tool)
    allowed = tuple(spec.arguments["properties"])
    for name in arguments:
        if name not in allowed:
            raise Refusal(
                f"{server}.{tool} takes no argument {name!r}: its arguments are "
                f"{', '.join(allowed) or 'none'}"
            )
    for name in spec.arguments["required"]:
        if arguments.get(name) in (None, ""):
            raise Refusal(f"{server}.{tool} needs {name!r}")


def _cut(found: Rows, limit: int) -> dict[str, Any]:
    note = f"cut at the row limit of {limit}: narrow the request" if found.cut else "complete"
    return {"kept": len(found.rows), "cut": found.cut, "note": note}


def _placed(row: dict[str, Any]) -> dict[str, Any]:
    """An interaction with its place gathered under one key."""
    place = {name: row.pop(name) for name in PLACE}
    return {**row, "place": place}


def search(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.32: interactions by words and filters, each with its trace id, span id, case,
    place, kind and the passage found."""
    _known("interactions", "search", arguments)
    by = arguments.get("by") or "words"
    if by == "meaning":
        raise Refusal("search by meaning is not built; search by words")
    if by != "words":
        raise Refusal("`by` is words or meaning")
    filters, values = clause(_where(arguments), "u", "i.words @@ q.query")
    found = database.read(
        f"WITH u AS ({STEPS}) SELECT {INTERACTION}, "
        "ts_headline('simple', i.content, q.query, "
        "'MaxWords=40, MinWords=12, StartSel=[[, StopSel=]]') AS passage "
        "FROM interactions i JOIN u ON u.run = i.run AND u.episode = i.episode "
        "CROSS JOIN (SELECT websearch_to_tsquery('simple', %s) AS query) q"
        f"{filters} ORDER BY ts_rank(i.words, q.query) DESC, i.id",
        (str(arguments["text"]), *values),
    )
    return {"matches": [_placed(r) for r in found.dicts()], **_cut(found, database.limits.rows)}


def case_interactions(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.32: one case's interactions in order, each with its trace id and span id."""
    _known("interactions", "get", arguments)
    run = arguments.get("run")
    found = database.read(
        f"SELECT {INTERACTION}, i.content FROM interactions i WHERE i.case_id = %s"
        + (" AND i.run = %s" if run else "")
        + " ORDER BY i.run, i.step NULLS FIRST, i.episode, i.ordinal",
        (str(arguments["case"]), *((str(run),) if run else ())),
    )
    return {
        "case": str(arguments["case"]),
        "interactions": [_placed(r) for r in found.dicts()],
        **_cut(found, database.limits.rows),
    }


def traces(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.33: the traces that match, with their size and outcome."""
    _known("traces", "list", arguments)
    filters, values = clause(_where(arguments))
    found = database.read(
        f"WITH u AS ({STEPS}) SELECT u.trace_id, u.run, u.case_id, u.episode, u.step, "
        "u.department, u.agent, u.process, u.experiment, u.loop, u.verdict AS outcome, "
        "u.seconds, u.to_person, z.spans, z.model_calls, z.tool_calls, z.tokens "
        "FROM u LEFT JOIN LATERAL (SELECT count(*) AS spans, "
        "count(*) FILTER (WHERE x.kind = 'model') AS model_calls, "
        "count(*) FILTER (WHERE x.kind = 'tool') AS tool_calls, "
        "(coalesce(sum(x.input_tokens), 0) + coalesce(sum(x.output_tokens), 0))::bigint AS tokens "
        "FROM spans x WHERE x.run = u.run AND x.episode = u.episode) z ON true"
        f"{filters} ORDER BY u.started_at, u.run, u.episode",
        values,
    )
    return {"traces": found.dicts(), **_cut(found, database.limits.rows)}


def trace(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.33: full traces, every call in order with its content, by trace id or narrowed
    by the filters, a turn, a kind of call or a tool."""
    _known("traces", "get", arguments)
    where = _where(arguments)
    more: list[str] = []
    extra: list[Any] = []
    if arguments.get("trace"):
        more.append("x.trace_id = %s")
        extra.append(str(arguments["trace"]))
    elif not where.names():
        raise Refusal("traces.get needs a trace id or a filter")
    kind = arguments.get("kind")
    if kind not in (None, *SPAN_KINDS):
        raise Refusal(f"`kind` is one of {', '.join(SPAN_KINDS)}")
    if kind is None:
        more.append("x.kind IN ('model', 'tool', 'handover')")
    elif kind != "all":
        more.append("x.kind = %s")
        extra.append(kind)
    if arguments.get("tool"):
        more.append("x.tool = %s")
        extra.append(str(arguments["tool"]))
    if arguments.get("turn") is not None:
        more.append(
            "(x.trace_id, x.span_id) IN "
            "(SELECT i.trace_id, i.span_id FROM interactions i WHERE i.turn = %s)"
        )
        extra.append(int(arguments["turn"]))
    filters, values = clause(where, "u", *more)
    found = database.read(
        f"WITH u AS ({STEPS}) SELECT x.trace_id, x.span_id, x.parent_span_id, x.run, x.case_id, "
        "x.episode, x.step, x.department, x.agent, x.role, x.kind, x.inferred, x.name, x.model, "
        "x.tool, x.failed, x.started_at, x.seconds, x.input_tokens, x.cached_input_tokens, "
        "x.output_tokens, x.input, x.output, "
        "CASE WHEN x.kind IN ('handover', 'other') THEN x.attributes END AS attributes "
        "FROM spans x LEFT JOIN u ON u.run = x.run AND u.episode = x.episode"
        f"{filters} ORDER BY x.trace_id, x.started_at, x.span_id",
        (*values, *extra),
    )
    return {"spans": found.dicts(), **_cut(found, database.limits.rows)}


def schema(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.33: the contract's tables and their columns, read from the database itself."""
    _known("traces", "schema", arguments)
    found = database.read(
        "SELECT table_name::text, column_name::text, data_type::text "
        "FROM information_schema.columns WHERE table_schema = 'analysis' "
        "ORDER BY table_name, ordinal_position",
        rows=2000,
    )
    tables: dict[str, list[dict[str, str]]] = {}
    for table, column, kind in found.rows:
        tables.setdefault(table, []).append({"name": column, "type": kind})
    return {
        "tables": [
            {"name": name, "is": TABLES.get(name, ""), "columns": columns}
            for name, columns in tables.items()
        ],
        "note": "Name the tables without a schema. One row of a table is what `is` says.",
    }


def query(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.25: rows of one SELECT, read-only, with a time limit and a row limit."""
    _known("traces", "query", arguments)
    checked = one_select(str(arguments["sql"]))
    if isinstance(checked, Refused):
        raise Refusal(checked.reason)
    found = database.read(checked)
    return {
        "columns": list(found.columns),
        "rows": [list(row) for row in found.rows],
        **_cut(found, database.limits.rows),
    }


def _groups(measure: Measure, found: Rows) -> Sequence[Group]:
    width = len(measure.by)
    return [
        Group(
            dict(zip(found.columns[:width], row[:width], strict=True)),
            int(row[width]),
            dict(zip(found.columns[width + 1 :], row[width + 1 :], strict=True)),
        )
        for row in found.rows
    ]


def measure(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.26, B159.34: a figure per group with its count; small groups left out; for
    held-out cases figures and never a case."""
    _known("metrics", "measure", arguments)
    by = arguments.get("by") or ()
    if isinstance(by, str):
        by = (by,)
    asked = measure_of(
        str(arguments["name"]),
        [str(b) for b in by],
        _where(arguments),
        str(arguments.get("partition") or "learning"),
    )
    if isinstance(asked, Refused):
        raise Refusal(asked.reason)
    return measured(database, asked)


def measured(database: Database, asked: Measure) -> dict[str, Any]:
    """A measure's answer, read in its partition's schema. `metrics.measure` and the
    `memory` server's report both take their figures here."""
    statement, values = measure_sql(asked)
    found = database.read(statement, values, schema=SCHEMAS[asked.partition], rows=10_000)
    return answer(asked, _groups(asked, found))


def budget(database: Database, arguments: Arguments) -> dict[str, Any]:
    """B159.34: what the record knows of the time, tokens, loops and uses of held-out cases,
    and what is not set. Held-out cases are counted, never named."""
    _known("metrics", "budget", arguments)
    uses = database.read(
        "SELECT uses, count(*)::integer AS subjects FROM harness.partitions "
        "WHERE part = 'held_out' GROUP BY uses ORDER BY uses",
        schema="harness",
    )
    record = database.read(
        "SELECT (SELECT min(started_at) FROM record.runs) AS started_at, "
        "(SELECT max(last_at) FROM record.runs) AS last_at, "
        "(SELECT (coalesce(sum(input_tokens), 0) + coalesce(sum(output_tokens), 0))::bigint "
        "FROM record.spans) AS tokens",
        schema="harness",
    ).dicts()[0]
    latest = database.read(
        "SELECT experiment, experiment_run, loops, tokens, hours, started_at, ended_at "
        "FROM harness.experiment_runs ORDER BY started_at DESC LIMIT 1",
        schema="harness",
    ).dicts()
    return {
        "time": {"record_started_at": record["started_at"], "record_last_at": record["last_at"]},
        "tokens": {"used": record["tokens"]},
        "experiment_run": latest[0] if latest else None,
        "held_out": {
            "subjects": sum(int(r["subjects"]) for r in uses.dicts()),
            "by_uses": uses.dicts(),
        },
        "not_set": ["deadline", "token budget", "max_loops", "max_experiment_runs"],
        "note": (
            "The record holds no deadline, token budget or ceiling: they are the "
            "experiment's spec's. No experiment run is recorded yet."
            if not latest
            else "The record holds no deadline, token budget or ceiling: they are the "
            "experiment's spec's."
        ),
    }


HANDLERS: Mapping[str, Mapping[str, Handler]] = {
    "interactions": {"search": search, "get": case_interactions},
    "traces": {"list": traces, "get": trace, "schema": schema, "query": query},
    "metrics": {"measure": measure, "budget": budget},
}
