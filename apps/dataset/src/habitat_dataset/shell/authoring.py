"""What an authoring agent works with (design note 163 §7): the operations of the `adapters`
server and of the CLI, over one environment's intake.

- `sources`, `profile_of`, `sample`: the staged sources, read and never written. A sample is
  logged with its caller and its count.
- `save`: an adapter's files stored as a version. The same files are the same version, and
  changed files under a saved name and version are refused (B163.10).
- `try_adapter`: the adapter saved, then run on the first n groups of a staged source, or on
  its fixture. It answers with the first items, the report and the derived shape, and writes
  no other row (B163.28). A source that breaks the import or size rule is reported and never
  run (B163.1).
- `propose`: a saved version screened against its source (B163.7), its fixture checked
  (B163.6), then played over the whole source without writing. A passing report is stored in
  `intake.reports`, which is how a proposal reaches a person: control records it and a
  person decides (note 163 §8).

`Intake` is the port: `PgIntake` over the environment's database under the `intake` role, or a
test's own.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol, cast

from psycopg.types.json import Jsonb

from habitat_dataset.core.derive import Settings, shape
from habitat_dataset.core.interchange import Problem
from habitat_dataset.core.loads import LoadSpec, SourceRef
from habitat_dataset.core.profile import profile
from habitat_dataset.core.report import digest
from habitat_dataset.core.screen import case_values, screen
from habitat_dataset.shell.adapters import (
    Adapter,
    Runner,
    adapter_of,
    fixture_check,
    records,
    shipped,
)
from habitat_dataset.shell.db import Database, Refusal
from habitat_dataset.shell.load import adapted
from habitat_dataset.shell.stage import staged

log = logging.getLogger(__name__)

TRY_GROUPS = 200
FIRST_ITEMS = 20
SAMPLE_MOST = 50
FIXTURE = "fixture"

Files = dict[str, list[Mapping[str, Any]]]


class Intake(Protocol):
    """One environment's intake as the authoring operations read and write it."""

    def sources(self) -> list[dict[str, Any]]: ...

    def staged(self, source: str) -> tuple[str, Files]:
        """A staged source's digest and its records per file; `Refusal` when none."""
        ...

    def save(self, adapter: Adapter, by: str, now: datetime) -> bool:
        """Store a version: whether it was added; `Refusal` when changed files reuse one."""
        ...

    def saved(self, adapter_id: str) -> Adapter:
        """A saved version by `name@version`; `Refusal` when none."""
        ...

    def propose(
        self,
        adapter: Adapter,
        source: str,
        report: Mapping[str, Any],
        by: str,
        now: datetime,
    ) -> str:
        """Store a proposal's report; its digest."""
        ...


def profile_of(intake: Intake, source: str, file: str | None = None) -> list[dict[str, Any]]:
    _, files = intake.staged(source)
    if file is not None and file not in files:
        raise Refusal(f"{source} has no file {file!r}: its files are {', '.join(sorted(files))}")
    return [
        {"file": name, "records": len(found), "fields": profile(found)}
        for name, found in sorted(files.items())
        if file is None or name == file
    ]


def sample(
    intake: Intake, source: str, file: str, n: int, where: str | None, caller: str
) -> list[dict[str, Any]]:
    """At most n records of one file, with their pointers; `where` keeps the records whose
    text holds it. Logged with its caller and count (§9)."""
    _, files = intake.staged(source)
    if file not in files:
        raise Refusal(f"{source} has no file {file!r}: its files are {', '.join(sorted(files))}")
    count = max(1, min(int(n), SAMPLE_MOST))
    found = [
        {"pointer": f"{file}#{ordinal}", "record": record}
        for ordinal, record in enumerate(files[file])
        if where is None or where in str(record)
    ][:count]
    log.info("sample: %s read %d records of %s/%s", caller, len(found), source, file)
    return found


@dataclass(frozen=True)
class Saved:
    adapter: str
    version: int
    digest: str
    added: bool

    @property
    def id(self) -> str:
        return f"{self.adapter}@{self.version}"


def save(intake: Intake, files: Mapping[str, bytes], by: str, now: datetime) -> Saved:
    adapter = adapter_of(files)
    added = intake.save(adapter, by, now)
    return Saved(adapter.manifest.adapter, adapter.manifest.version, adapter.digest, added)


def _spec(adapter: Adapter, source: str, settings: Settings) -> LoadSpec:
    return LoadSpec(
        load="try",
        sources=(SourceRef(source, adapter.manifest.adapter, adapter.manifest.version),),
        settings=settings,
        held_out=0.0,
        seed=0,
        raw={},
    )


def fixture_files(adapter: Adapter) -> Files:
    """The fixture's files, read as staging reads files."""
    return {name: list(records(name, data)) for name, data in adapter.fixture.items()}


def _as_shipped(adapter: Adapter) -> Adapter:
    """A shipped adapter's own files are that adapter, reviewed (§8): it runs in process."""
    try:
        found = shipped(adapter.manifest.adapter)
    except Refusal:
        return adapter
    return found if found.digest == adapter.digest else adapter


def try_adapter(
    intake: Intake,
    files: Mapping[str, bytes],
    source: str | None,
    n: int,
    runner: Runner,
    by: str,
    now: datetime,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """The adapter saved, then run on the first n groups of the source, or on its fixture:
    the first items, the report and the derived shape (none when the sandbox ended it)."""
    saved = save(intake, files, by, now)
    adapter = _as_shipped(adapter_of(files))
    name = source or FIXTURE
    staged = intake.staged(source) if source else (FIXTURE, fixture_files(adapter))
    result = adapted(
        _spec(adapter, name, settings or Settings()),
        {name: staged},
        {adapter.id: adapter},
        runner,
        most=max(1, int(n)),
    )
    ended = result.report.failed("source") or result.report.failed("sandbox")
    report = result.report
    if source is None and not ended:
        # A try on the fixture checks it against its expected items, as a proposal will.
        report = replace(
            report,
            checks={**report.checks, "fixture": fixture_check(adapter, runner)},
            checked=[*report.checked, "fixture"],
        )
    shown = [] if ended else list(result.items[:FIRST_ITEMS])
    return {
        "saved": saved.id,
        "digest": saved.digest,
        "items": shown,
        "items_shown": len(shown),
        "items_total": 0 if ended else len(result.items),
        "report": report.as_json(),
        "shape": None if ended else shape(result.loaded),
    }


def propose(
    intake: Intake,
    adapter_id: str,
    source: str,
    runner: Runner,
    by: str,
    now: datetime,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """A saved version put to a person, or refused with what stops it: case data in its
    fixture or code (B163.7), a fixture that does not give its expected items (B163.6), or a
    report over the whole source that fails a blocking check."""
    adapter = intake.saved(adapter_id)
    _, files = intake.staged(source)
    values = case_values(r for found in files.values() for r in found)
    found: list[Problem] = screen(values, fixture_files(adapter), adapter.source)
    if found:
        return _refused(adapter, found)
    found = fixture_check(adapter, runner)
    if found:
        return _refused(adapter, found)
    result = adapted(
        _spec(adapter, source, settings or Settings()),
        {source: intake.staged(source)},
        {adapter.id: adapter},
        runner,
    )
    # The fixture was checked above: the person reads that it passed.
    report = replace(
        result.report,
        checks={**result.report.checks, "fixture": []},
        checked=[*result.report.checked, "fixture"],
    )
    report_json = report.as_json()
    if not report.passed:
        failed = [
            Problem(name, str(problem["message"]))
            for name, check in cast(dict[str, Any], report_json["checks"]).items()
            if check
            for problem in cast(list[Mapping[str, Any]], check["problems"])
        ]
        return {**_refused(adapter, failed), "report": report_json}
    proposal = {**report_json, "adapter": adapter.id, "digest": adapter.digest, "source": source}
    report_digest = intake.propose(adapter, source, proposal, by, now)
    return {
        "proposed": True,
        "adapter": adapter.id,
        "digest": adapter.digest,
        "report": report_json,
        "report_digest": report_digest,
        "problems": [],
        "next": "a person decides at their desk; a load may name it once approved",
    }


def _refused(adapter: Adapter, problems: Sequence[Problem]) -> dict[str, Any]:
    return {
        "proposed": False,
        "adapter": adapter.id,
        "digest": adapter.digest,
        "problems": [p.as_json() for p in problems],
    }


class PgIntake:
    """The intake on the environment's database, under the `intake` role: it reads sources
    and records and writes adapters and reports, and nothing else (note 163 §7)."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def sources(self) -> list[dict[str, Any]]:
        with self._database.connect() as connection, connection.transaction():
            rows = connection.execute(
                "SELECT source, digest, files, staged_at, staged_by FROM intake.sources "
                "ORDER BY source"
            ).fetchall()
        return [
            {"source": r[0], "digest": r[1], "files": r[2], "staged_at": r[3], "staged_by": r[4]}
            for r in rows
        ]

    def staged(self, source: str) -> tuple[str, Files]:
        with self._database.connect() as connection, connection.transaction():
            found_digest, files = staged(connection, source)
        if not files:
            raise Refusal(f"no source {source!r} is staged in this environment")
        return found_digest, files

    def save(self, adapter: Adapter, by: str, now: datetime) -> bool:
        name, version = adapter.manifest.adapter, adapter.manifest.version
        text = {path: data.decode("utf-8") for path, data in sorted(adapter.files.items())}
        with self._database.connect() as connection, connection.transaction():
            row = connection.execute(
                "SELECT digest FROM intake.adapters WHERE adapter = %s AND version = %s",
                (name, version),
            ).fetchone()
            if row is not None and str(row[0]) != adapter.digest:
                raise Refusal(
                    f"{name}@{version} is saved with other files: a changed adapter is a new "
                    "version (raise `version` in adapter.yaml)"
                )
            if row is None:
                connection.execute(
                    "INSERT INTO intake.adapters (digest, adapter, version, files, saved_at, "
                    "saved_by) VALUES (%s, %s, %s, %s, %s, %s)",
                    (adapter.digest, name, version, Jsonb(text), now, by),
                )
        return row is None

    def saved(self, adapter_id: str) -> Adapter:
        return saved_adapter(self._database, adapter_id)

    def propose(
        self, adapter: Adapter, source: str, report: Mapping[str, Any], by: str, now: datetime
    ) -> str:
        found = digest(report)
        with self._database.connect() as connection, connection.transaction():
            connection.execute(
                "INSERT INTO intake.reports (digest, adapter, source, report, made_at, made_by) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (digest) DO NOTHING",
                (found, adapter.digest, source, Jsonb(dict(report)), now, by),
            )
        return found


def saved_adapter(database: Database, adapter_id: str) -> Adapter:
    """A saved version by `name@version`, read with any role that selects `intake.adapters`
    (the intake's, or control's for a load)."""
    name, _, version = adapter_id.partition("@")
    if not version.isdigit():
        raise Refusal(f"{adapter_id!r} names no version: name@version")
    with database.connect() as connection, connection.transaction():
        row = connection.execute(
            "SELECT files FROM intake.adapters WHERE adapter = %s AND version = %s",
            (name, int(version)),
        ).fetchone()
    if row is None:
        raise Refusal(f"{adapter_id} is not saved in this environment")
    files = cast(dict[str, str], row[0])
    return adapter_of({path: text.encode("utf-8") for path, text in files.items()})
