"""The event log and the runs on Postgres (design note 150 §3 and §7).

A log's row is its canonical line as text: the hash of an envelope is taken over its canonical
JSON, and JSONB keeps neither a negative zero nor a NUL escape, so the line is the record and
`payload` is an index derived from it. An append locks the run's row, checks the new
envelope against the head, inserts it with its derived rows and moves the head, in one
transaction: two appends at once are put in one order and neither is lost (B150.8). The log's
own checks (`habitat_core.state.check`) hold as they do for the file store, so a run played
on either store exports the same lines (B150.27).
"""

import json
import threading
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from typing import Any, cast

from habitat_core.events import (
    GENESIS,
    Actor,
    Envelope,
    Log,
    Payload,
    append,
    computed_hash,
    envelope_json,
)
from habitat_core.record import ExperimentRun, followed, run_facts
from habitat_core.state import check
from habitat_core.trace_record import SessionKey
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from habitat_control.ports import Due
from habitat_control.shell.pg import derived
from habitat_control.shell.pg.database import Connection, Database
from habitat_control.shell.store import StoreError

RUN_LEASE = "run:"


def _without_nul(value: object) -> object:
    """The value with NUL characters taken out of its strings: JSONB refuses them. Only the
    index loses them; the line keeps the envelope byte for byte."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_without_nul(item) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {
            str(_without_nul(key)): _without_nul(item)
            for key, item in cast(dict[object, object], value).items()
        }
    return value


def _head_of(log: Log) -> tuple[int, str]:
    return (log[-1].seq, log[-1].hash) if log else (-1, GENESIS)


def parse_line(run: str, line: str) -> Envelope:
    try:
        return Envelope.model_validate_json(line)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise StoreError(f"{run}: a stored line does not read: {where}: {first['msg']}") from error


def insert(connection: Connection, envelopes: Sequence[Envelope]) -> bool:
    """Insert the envelopes, each with its derived rows, in order. Returns whether any of
    them can change `experiment_runs`."""
    touched = False
    for envelope in envelopes:
        line = envelope_json(envelope)
        payload = cast(dict[str, Any], json.loads(line))["payload"]
        connection.execute(
            "INSERT INTO record.events (run, seq, at, actor_kind, actor_id, type, prev, hash, "
            "line, payload) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                envelope.run, envelope.seq, envelope.at, envelope.actor.kind, envelope.actor.id,
                envelope.payload.type, envelope.prev, envelope.hash, line,
                Jsonb(_without_nul(payload)),
            ),
        )  # fmt: skip
        derived.apply(connection, envelope)
        touched = touched or derived.touches_experiments(envelope)
    return touched


class PgEventStore:
    """One run's log. An instance keeps the envelopes it has read and reads only the ones
    after them (B150.29); `verify` reads every line again."""

    def __init__(self, database: Database, run: str) -> None:
        self.run = run
        self._database = database
        self._log: Log = ()
        self._lock = threading.Lock()

    def _lines(self, connection: Connection, after: int) -> Iterator[str]:
        rows = connection.execute(
            "SELECT line FROM record.events WHERE run = %s AND seq > %s ORDER BY seq",
            (self.run, after),
        ).fetchall()
        return (str(row[0]) for row in rows)

    def _caught_up(self, connection: Connection) -> Log:
        """The whole log: what this instance read before and the rows after it."""
        after = self._log[-1].seq if self._log else -1
        added = tuple(parse_line(self.run, line) for line in self._lines(connection, after))
        if added:
            self._log = (*self._log, *added)
        return self._log

    def _locked_head(self, connection: Connection) -> tuple[int, str]:
        """The run's head, with its row locked for the rest of the transaction."""
        connection.execute(
            "INSERT INTO record.runs (run) VALUES (%s) ON CONFLICT DO NOTHING", (self.run,)
        )
        row = connection.execute(
            "SELECT head_seq, head_hash FROM record.runs WHERE run = %s FOR UPDATE", (self.run,)
        ).fetchone()
        assert row is not None
        return int(row[0]), str(row[1])

    def _store(self, connection: Connection, envelopes: Sequence[Envelope]) -> None:
        if insert(connection, envelopes):
            derived.refresh_experiments(connection)
        last = envelopes[-1]
        connection.execute(
            "UPDATE record.runs SET head_seq = %s, head_hash = %s, "
            "started_at = coalesce(started_at, %s), last_at = %s WHERE run = %s",
            (last.seq, last.hash, envelopes[0].at, last.at, self.run),
        )

    def lines(self) -> tuple[str, ...]:
        """The stored canonical lines, byte for byte: what an export writes."""
        with self._database.transaction() as connection:
            return tuple(self._lines(connection, -1))

    def read(self, after: int | None = None) -> Log:
        with self._lock, self._database.transaction() as connection:
            if after is None:
                return self._caught_up(connection)
            held = self._log[-1].seq if self._log else -1
            if held >= after:
                return tuple(e for e in self._caught_up(connection) if e.seq > after)
            return tuple(parse_line(self.run, line) for line in self._lines(connection, after))

    def head(self) -> tuple[int, str]:
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT head_seq, head_hash FROM record.runs WHERE run = %s", (self.run,)
            ).fetchone()
        return (int(row[0]), str(row[1])) if row else (-1, GENESIS)

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        return self.append_due(lambda _: (payload,), actor, at)[0]

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        with self._lock:
            with self._database.transaction() as connection:
                head = self._locked_head(connection)
                log = self._caught_up(connection)
                if _head_of(log) != head:
                    raise StoreError(f"{self.run}: the head does not match the log's last row")
                payloads = tuple(due(log))
                if not payloads:
                    return ()
                extended = log
                for payload in payloads:
                    extended = append(extended, run=self.run, at=at, actor=actor, payload=payload)
                problems = check(extended)
                if problems:
                    raise StoreError(problems[0].render())
                added = extended[len(log) :]
                self._store(connection, added)
            self._log = extended
            return added

    def extend(self, envelopes: Sequence[Envelope]) -> None:
        """Add envelopes made elsewhere (an import, or the file store's while both are
        written): each must be chained to the head and hash to its own hash, or nothing is
        added (B150.8)."""
        if not envelopes:
            return
        with self._lock, self._database.transaction() as connection:
            seq, prev = self._locked_head(connection)
            for envelope in envelopes:
                if envelope.run != self.run:
                    raise StoreError(f"{self.run}: an envelope of run {envelope.run!r}")
                if envelope.seq != seq + 1 or envelope.prev != prev:
                    raise StoreError(f"{self.run}: seq {envelope.seq} is not chained to the head")
                if computed_hash(envelope) != envelope.hash:
                    raise StoreError(f"{self.run}: seq {envelope.seq} does not hash")
                seq, prev = envelope.seq, envelope.hash
            self._store(connection, envelopes)

    def verify(self) -> None:
        """Every stored row against its line, every line's hash, the chain, and the last
        against the head; raises `StoreError` naming the first break (B150.9)."""
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT seq, prev, hash, line FROM record.events WHERE run = %s ORDER BY seq",
                (self.run,),
            ).fetchall()
            head = connection.execute(
                "SELECT head_seq, head_hash FROM record.runs WHERE run = %s", (self.run,)
            ).fetchone()
        prev = GENESIS
        for index, (seq, row_prev, row_hash, line) in enumerate(rows):
            envelope = parse_line(self.run, str(line))
            if seq != index or envelope.seq != index:
                raise StoreError(f"{self.run}: seq {seq} where {index} was expected")
            if envelope.run != self.run:
                raise StoreError(f"{self.run}: seq {seq} is an envelope of run {envelope.run!r}")
            if envelope.prev != prev or row_prev != prev:
                raise StoreError(f"{self.run}: seq {seq} is not chained to the one before it")
            if computed_hash(envelope) != envelope.hash or row_hash != envelope.hash:
                raise StoreError(f"{self.run}: seq {seq} does not hash to its recorded hash")
            if envelope_json(envelope) != line:
                raise StoreError(f"{self.run}: seq {seq} is not stored as its canonical line")
            prev = envelope.hash
        found = (int(head[0]), str(head[1])) if head else (-1, GENESIS)
        if found != (len(rows) - 1, prev):
            raise StoreError(f"{self.run}: the head is not the log's last row")

    def rebuild(self) -> None:
        """Derive the run's `episodes` and `cases` again from its log (B150.30)."""
        with self._lock, self._database.transaction() as connection:
            self._locked_head(connection)
            log = tuple(parse_line(self.run, line) for line in self._lines(connection, -1))
            derived.rebuild(connection, self.run, log)
            derived.refresh_experiments(connection)


def _never(_: str) -> bool:
    return False


class PgRuns:
    """Every run of the record. `held` says whether a lease is held: a run is running while
    its lease `run:<run>` has not lapsed (note 150 §3)."""

    def __init__(self, database: Database, held: Callable[[str], bool] | None = None) -> None:
        self._database = database
        self._held: Callable[[str], bool] = held or _never

    def create(self, run: str) -> PgEventStore:
        """The run's log, whether or not it holds an event yet; its row is made by its first
        append."""
        return PgEventStore(self._database, run)

    def names(self) -> tuple[str, ...]:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT run FROM record.runs ORDER BY last_at DESC NULLS LAST, "
                "CASE WHEN last_at IS NULL THEN run END, run DESC"
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def log(self, run: str) -> PgEventStore | None:
        with self._database.transaction() as connection:
            found = connection.execute(
                "SELECT 1 FROM record.runs WHERE run = %s", (run,)
            ).fetchone()
        return PgEventStore(self._database, run) if found else None

    def running(self, run: str) -> bool:
        return self._held(f"{RUN_LEASE}{run}")

    def followed(self) -> str | None:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT r.run, "
                "EXISTS (SELECT FROM record.events e WHERE e.type = 'ExperimentStarted' "
                "AND e.run = r.run), "
                "EXISTS (SELECT FROM record.events e WHERE e.type = 'EpisodeStarted' "
                "AND e.run = r.run) "
                "FROM record.runs r ORDER BY r.last_at DESC NULLS LAST, "
                "CASE WHEN r.last_at IS NULL THEN r.run END, r.run DESC"
            ).fetchall()
        facts = [
            run_facts(str(run), (), self.running(str(run))).model_copy(
                update={"experiment": bool(experiment), "episodes": bool(episodes)}
            )
            for run, experiment, episodes in rows
        ]
        return followed(facts)

    def experiments(self) -> tuple[ExperimentRun, ...]:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT experiment, run, part, position FROM record.experiment_runs"
            ).fetchall()
        found = [
            ExperimentRun(experiment=str(e), run=str(r), part=p, position=int(n))
            for e, r, p, n in rows
        ]
        return tuple(sorted(found, key=derived.experiment_order))

    def session(self, session: str) -> SessionKey | None:
        """Whose env session this is, for a recorded tool span (B150.23)."""
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT run, episode, case_id FROM record.episodes WHERE session_id = %s",
                (session,),
            ).fetchone()
        return SessionKey(run=str(row[0]), episode=str(row[1]), case=str(row[2])) if row else None

    def rebuild(self) -> tuple[str, ...]:
        """Derive every run's rows again; returns the runs."""
        names = self.names()
        for run in names:
            PgEventStore(self._database, run).rebuild()
        return names
