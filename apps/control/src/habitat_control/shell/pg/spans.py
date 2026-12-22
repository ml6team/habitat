"""The trace record on Postgres (design note 150 §3, §4 and §7): `record.spans`.

A row is an OpenTelemetry span with nothing renamed, and the columns Habitat asks by, derived
once when the row is written (`habitat_core.trace_record.derive`). A span seen twice is one
row. A span that carries the sealed mark is refused here, the second wall, and by the
table's constraint `no_sealed_span`, the third (B150.3).
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, LiteralString, cast

import psycopg
from habitat_core.canonical import canonical_json
from habitat_core.trace_record import (
    Call,
    Derived,
    SessionKey,
    Span,
    call_of,
    derive,
    otlp_export,
)
from psycopg.types.json import Jsonb
from pydantic import JsonValue

from habitat_control.core.evidence_report import ModelCall
from habitat_control.shell.pg.database import Connection, Database

# How many spans an export's line holds, as the in-memory record writes them.
EXPORT_BATCH = 64
_SPAN_COLUMNS = (
    "trace_id, span_id, parent_span_id, trace_state, flags, name, kind, start_time_unix_nano, "
    "end_time_unix_nano, status_code, status_message, attributes, events, links, resource, scope"
)
_DERIVED_COLUMNS = (
    "run, work, episode, case_id, role, call, model, tool, http_status, failed, input_tokens, "
    "cached_input_tokens, output_tokens, reasoning_tokens"
)
_INSERT = cast(
    LiteralString,
    f"INSERT INTO record.spans ({_SPAN_COLUMNS}, started_at, {_DERIVED_COLUMNS}) VALUES ("
    + ", ".join(["%s"] * 31)
    + ") ON CONFLICT DO NOTHING",
)
# Without payloads a call needs one attribute of its span, a tool call's target: the rest,
# the conversation included, stays in the table.
_SLIM_COLUMNS = _SPAN_COLUMNS.replace(
    "attributes,",
    "(SELECT coalesce(jsonb_agg(item), '[]'::jsonb) FROM jsonb_array_elements(attributes) item "
    "WHERE item->>'key' = 'mcp.target') AS attributes,",
)


def _started_at(span: Span) -> datetime:
    seconds, nanos = divmod(span.start_time_unix_nano, 1_000_000_000)
    return datetime.fromtimestamp(seconds, UTC).replace(microsecond=nanos // 1000)


def _row(span: Span, found: Derived) -> tuple[object, ...]:
    return (
        span.trace_id, span.span_id, span.parent_span_id, span.trace_state, span.flags,
        span.name, span.kind, span.start_time_unix_nano, span.end_time_unix_nano,
        span.status_code, span.status_message, Jsonb(list(span.attributes)),
        Jsonb(list(span.events)), Jsonb(list(span.links)), Jsonb(span.resource),
        Jsonb(span.scope), _started_at(span), found.run, found.work, found.episode,
        found.case_id, found.role, found.call, found.model, found.tool, found.http_status,
        found.failed, found.input_tokens, found.cached_input_tokens, found.output_tokens,
        found.reasoning_tokens,
    )  # fmt: skip


def _span(row: Sequence[Any]) -> Span:
    return Span(
        trace_id=row[0],
        span_id=row[1],
        parent_span_id=row[2],
        trace_state=row[3],
        flags=row[4],
        name=row[5],
        kind=row[6],
        start_time_unix_nano=row[7],
        end_time_unix_nano=row[8],
        status_code=row[9],
        status_message=row[10],
        attributes=tuple(cast(list[JsonValue], row[11])),
        events=tuple(cast(list[JsonValue], row[12])),
        links=tuple(cast(list[JsonValue], row[13])),
        resource=cast(dict[str, JsonValue], row[14]),
        scope=cast(dict[str, JsonValue], row[15]),
    )


def _derived(row: Sequence[Any]) -> Derived:
    return Derived(
        run=row[0],
        work=row[1],
        episode=row[2],
        case_id=row[3],
        role=row[4],
        call=row[5],
        model=row[6],
        tool=row[7],
        http_status=row[8],
        failed=row[9],
        input_tokens=row[10],
        cached_input_tokens=row[11],
        output_tokens=row[12],
        reasoning_tokens=row[13],
    )


class PgTraceRecord:
    """Open spans. `sessions` answers whose env session a recorded tool span names, for spans
    older than the run, case and episode attributes (B150.23)."""

    def __init__(
        self, database: Database, sessions: Callable[[str], SessionKey | None] | None = None
    ) -> None:
        self._database = database
        self._sessions = sessions

    def _case(self, connection: Connection, found: Derived) -> Derived:
        """The episode's case, for a span that names its episode and no case (§4's rule)."""
        if found.case_id is not None or found.run is None or found.episode is None:
            return found
        row = connection.execute(
            "SELECT case_id FROM record.episodes WHERE run = %s AND episode = %s",
            (found.run, found.episode),
        ).fetchone()
        return found.model_copy(update={"case_id": str(row[0])}) if row else found

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:
        """One transaction for the batch: the answer is given once its rows are committed
        (B150.22). A sealed span is refused before the table sees it; a span the table itself
        refuses (it cannot be stored as JSONB) is refused alone, the rest are written."""
        written, refused = 0, list[Span]()
        with self._database.transaction() as connection:
            for span in spans:
                found = derive(span, self._sessions)
                if found.sealed:
                    refused.append(span)
                    continue
                try:
                    with connection.transaction():
                        connection.execute(_INSERT, _row(span, self._case(connection, found)))
                except (psycopg.DataError, psycopg.IntegrityError):
                    refused.append(span)
                    continue
                written += 1
        return written, tuple(refused)

    def _select(
        self, where: LiteralString, parameters: Sequence[object], slim: bool = False
    ) -> list[tuple[Span, Derived]]:
        columns = _SLIM_COLUMNS if slim else _SPAN_COLUMNS
        query = (
            f"SELECT {columns}, {_DERIVED_COLUMNS} FROM record.spans WHERE {where} "
            "ORDER BY start_time_unix_nano, span_id"
        )
        with self._database.transaction() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [(_span(row[:16]), _derived(row[16:])) for row in rows]

    def calls(
        self, run: str, episode: str, after: int | None = None, payloads: bool = False
    ) -> tuple[Call, ...]:
        found = self._select(
            "run = %s AND episode = %s AND call IN ('model', 'tool') AND start_time_unix_nano > %s",
            (run, episode, -1 if after is None else after),
            slim=not payloads,
        )
        calls = (call_of(span, derived, payloads) for span, derived in found)
        return tuple(call for call in calls if call is not None)

    def call(self, run: str, episode: str, span: str) -> Call | None:
        found = self._select("run = %s AND episode = %s AND span_id = %s", (run, episode, span))
        return call_of(*found[0], payloads=True) if found else None

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT episode, count(*) FILTER (WHERE call = 'model'), "
                "count(*) FILTER (WHERE call = 'tool') FROM record.spans "
                "WHERE run = %s AND episode = ANY(%s) AND call IN ('model', 'tool') "
                "GROUP BY episode",
                (run, list(episodes)),
            ).fetchall()
        return {str(episode): (int(models), int(tools)) for episode, models, tools in rows}

    def retain(self, cutoff: datetime) -> tuple[str, ...]:
        """Drop every whole month of spans that ended at or before `cutoff`; returns the
        partitions dropped (B150.26). The one way a span leaves the record."""
        with self._database.transaction() as connection:
            row = connection.execute("SELECT record.drop_span_months(%s)", (cutoff,)).fetchone()
        return tuple(str(name) for name in cast(list[str], row[0])) if row else ()

    def model_calls(self, runs: Sequence[str]) -> tuple[ModelCall, ...]:
        """Design note 169, part 5 (B169.23): the runs' model calls as the meter reads them
        (`record.model_calls`), without payloads, in order of start. Reads only."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT run, work, coalesce(role, ''), coalesce(input_tokens, 0), "
                "coalesce(output_tokens, 0), end_time_unix_nano FROM record.model_calls "
                "WHERE run = ANY(%s) ORDER BY start_time_unix_nano, span_id",
                (list(runs),),
            ).fetchall()
        return tuple(
            ModelCall(
                run=str(run), work=str(work or ""), role=str(role), input_tokens=int(i),
                output_tokens=int(o), ended_ns=int(ended) if ended is not None else None,
            )
            for run, work, role, i, o, ended in rows
        )  # fmt: skip

    def spans(self, run: str) -> tuple[Span, ...]:
        """Every span of the run, the root spans included, in order of start."""
        return tuple(span for span, _ in self._select("run = %s", (run,)))

    def export(self, run: str) -> Iterator[str]:
        spans = self.spans(run)
        for start in range(0, len(spans), EXPORT_BATCH):
            yield canonical_json(otlp_export(spans[start : start + EXPORT_BATCH]))
