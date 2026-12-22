"""Archives, artefacts, reports and leases on Postgres (design note 150 §3 and §7).

An archive's row is its canonical JSON as text, since its digest is taken over that text; an
artefact's row is its kind, level and content, which its id is taken over. Both are immutable
by grant: a second write of the same content is the same row. A read recomputes the digest and
refuses content that does not match its key (B150.28).
"""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import sha256_hex
from habitat_core.episodes import EpisodeArchive, archive_digest, archive_json
from pydantic import ValidationError

from habitat_control.ports import ReportFormat, ReportKind
from habitat_control.shell.artefacts import StoredArtefact
from habitat_control.shell.pg.database import Database
from habitat_control.shell.store import StoreError


class PgArchives:
    def __init__(self, database: Database) -> None:
        self._database = database

    def write(self, archive: EpisodeArchive) -> str:
        body = archive_json(archive)
        digest = "sha256:" + sha256_hex(body)
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO record.archives (digest, body, bytes) VALUES (%s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (digest, body, len(body.encode("utf-8"))),
            )
        return digest

    def body(self, digest: str) -> str | None:
        """The stored canonical JSON, byte for byte, checked against its digest."""
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT body FROM record.archives WHERE digest = %s", (digest,)
            ).fetchone()
        if row is None:
            return None
        body = str(row[0])
        if "sha256:" + sha256_hex(body) != digest:
            raise StoreError(f"{digest}: content does not match its digest")
        return body

    def read(self, digest: str) -> EpisodeArchive | None:
        body = self.body(digest)
        if body is None:
            return None
        try:
            archive = EpisodeArchive.model_validate_json(body)
        except ValidationError as error:
            raise StoreError(f"{digest}: not an archive") from error
        if archive_digest(archive) != digest:
            raise StoreError(f"{digest}: content does not match its digest")
        return archive


class PgArtefacts:
    def __init__(self, database: Database) -> None:
        self._database = database

    def put(self, kind: str, level: int, content: str) -> str:
        found = artifact_id(kind, level, content)
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO record.artefacts (artefact, kind, level, content) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (found, kind, level, content),
            )
        return found

    def get(self, artefact: str) -> StoredArtefact | None:
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT kind, level, content FROM record.artefacts WHERE artefact = %s",
                (artefact,),
            ).fetchone()
        if row is None:
            return None
        stored = StoredArtefact(kind=str(row[0]), level=int(row[1]), content=str(row[2]))
        if artifact_id(stored.kind, stored.level, stored.content) != artefact:
            raise StoreError(f"{artefact}: content does not match its id")
        return stored


class PgReports:
    """Written-once outputs. The first write of a scope, kind and format is the report; the
    same body again changes nothing, and another body is refused."""

    def __init__(self, database: Database, clock: Callable[[], datetime] | None = None) -> None:
        self._database = database
        self._clock = clock or (lambda: datetime.now(UTC))

    def put(self, scope: str, kind: ReportKind, format: ReportFormat, body: str) -> None:
        with self._database.transaction() as connection:
            connection.execute(
                "INSERT INTO record.reports (scope, kind, format, body, made_at) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (scope, kind, format, body, self._clock()),
            )
            row = connection.execute(
                "SELECT body FROM record.reports WHERE scope = %s AND kind = %s AND format = %s",
                (scope, kind, format),
            ).fetchone()
        if row is None or str(row[0]) != body:
            raise StoreError(f"{scope}: its {kind} report ({format}) is already written")

    def get(self, scope: str, kind: ReportKind, format: ReportFormat) -> str | None:
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT body FROM record.reports WHERE scope = %s AND kind = %s AND format = %s",
                (scope, kind, format),
            ).fetchone()
        return str(row[0]) if row else None


class PgLeases:
    """Who may write what now. The clock is the caller's, so a lease lapses by the time its
    holders agree on, and a test can move it."""

    def __init__(self, database: Database, clock: Callable[[], datetime] | None = None) -> None:
        self._database = database
        self._clock = clock or (lambda: datetime.now(UTC))
        # What each lease this process took was taken for, which a renewal extends by.
        self._seconds: dict[tuple[str, str], float] = {}

    def take(self, name: str, holder: str, seconds: float) -> bool:
        now = self._clock()
        with self._database.transaction() as connection:
            row = connection.execute(
                "INSERT INTO record.leases AS held (name, holder, until) VALUES (%s, %s, %s) "
                "ON CONFLICT (name) DO UPDATE SET holder = EXCLUDED.holder, "
                "until = EXCLUDED.until WHERE held.holder = EXCLUDED.holder OR held.until <= %s "
                "RETURNING holder",
                (name, holder, now + timedelta(seconds=seconds), now),
            ).fetchone()
        if row is None:
            return False
        self._seconds[(name, holder)] = seconds
        return True

    def renew(self, name: str, holder: str) -> bool:
        now = self._clock()
        seconds = self._seconds.get((name, holder), 30.0)
        with self._database.transaction() as connection:
            row = connection.execute(
                "UPDATE record.leases SET until = %s WHERE name = %s AND holder = %s "
                "AND until > %s RETURNING holder",
                (now + timedelta(seconds=seconds), name, holder, now),
            ).fetchone()
        return row is not None

    def release(self, name: str, holder: str) -> None:
        with self._database.transaction() as connection:
            connection.execute(
                "DELETE FROM record.leases WHERE name = %s AND holder = %s", (name, holder)
            )
        self._seconds.pop((name, holder), None)

    def held(self, name: str) -> bool:
        with self._database.transaction() as connection:
            row = connection.execute(
                "SELECT 1 FROM record.leases WHERE name = %s AND until > %s",
                (name, self._clock()),
            ).fetchone()
        return row is not None


class PgLedgers:
    """What a run's directory holds beside its log and has no port until the scheduler's step
    (note 150 §8): the meter's records of runs older than the trace record, and a round's
    ledger. Imported line by line, written once."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def put_usage(self, run: str, lines: Sequence[str]) -> int:
        with self._database.transaction() as connection:
            for n, line in enumerate(lines):
                connection.execute(
                    "INSERT INTO record.usage_records (run, n, line) VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING",
                    (run, n, line),
                )
        return len(lines)

    def usage(self, run: str) -> tuple[str, ...]:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT line FROM record.usage_records WHERE run = %s ORDER BY n", (run,)
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def put_round(self, run: str, round_id: str, lines: Sequence[str]) -> int:
        with self._database.transaction() as connection:
            for n, line in enumerate(lines):
                connection.execute(
                    "INSERT INTO record.round_records (run, round, n, line) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (run, round_id, n, line),
                )
        return len(lines)

    def round(self, run: str, round_id: str) -> tuple[str, ...]:
        with self._database.transaction() as connection:
            rows = connection.execute(
                "SELECT line FROM record.round_records WHERE run = %s AND round = %s ORDER BY n",
                (run, round_id),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)
