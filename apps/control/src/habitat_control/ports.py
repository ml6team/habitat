"""The ports of the experiment record (design note 150 §7), as protocols.

Each has a file adapter (`shell/store.py`, `shell/artefacts.py`, `shell/files.py`: today's
code, writing what it wrote), an in-memory one (`shell/memory.py`, which a replay of an
export is served from) and a Postgres one (`shell/pg/`). One contract suite
(`tests/port_steps.py`) runs against every adapter.

Every address names the run: nothing here is keyed on an episode id, a journey id or a
session id alone (note 150 §1).
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from habitat_core.episodes import EpisodeArchive
from habitat_core.events import Actor, Envelope, Log, Payload
from habitat_core.record import ExperimentRun
from habitat_core.trace_record import Call, Span

from habitat_control.shell.artefacts import StoredArtefact

# What a fold of the log says to append next (`habitat_core.people.due_requests`, note 085).
Due = Callable[[Log], Sequence[Payload]]
ReportKind = Literal["lab", "chain", "verification-map"]
ReportFormat = Literal["json", "md"]


class RecordUnavailable(Exception):  # noqa: N818
    """The store cannot be reached now (B150.25): an endpoint answers that the record is
    unavailable, and nothing is written elsewhere in its place."""


class EventStore(Protocol):
    """One run's log. An append is chained to the head and refused when it is not; a problem
    raises `habitat_control.shell.store.StoreError`."""

    def read(self, after: int | None = None) -> Log:
        """The log, or only the envelopes whose `seq` is greater than `after` (B150.29)."""
        ...

    def head(self) -> tuple[int, str]:
        """The last envelope's `seq` and hash; (-1, the genesis hash) for an empty log."""
        ...

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope: ...

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        """Append what `due` makes of the log as read under the store's lock, so two writers
        folding the same log take turns (note 085)."""
        ...

    def verify(self) -> None:
        """Recompute every hash and the chain against the head; raises `StoreError` naming the
        break (B150.9)."""
        ...


class Runs(Protocol):
    """Every run of the store."""

    def names(self) -> tuple[str, ...]:
        """Every run, the one that changed last first."""
        ...

    def log(self, run: str) -> EventStore | None:
        """The run's log, or None for a name that is no run."""
        ...

    def create(self, run: str) -> EventStore:
        """The run's log, whether or not it holds an event yet: its first append makes it."""
        ...

    def followed(self) -> str | None:
        """The run control follows for the map (`habitat_core.record.followed`)."""
        ...

    def running(self, run: str) -> bool: ...

    def experiments(self) -> tuple[ExperimentRun, ...]:
        """The `experiment_runs` rows (`habitat_core.record.experiment_runs`)."""
        ...


class ArchiveStore(Protocol):
    """Episode archives by digest (today's `TrajectoryStore`). A read recomputes the digest
    and refuses content that does not match (B150.28)."""

    def write(self, archive: EpisodeArchive) -> str: ...
    def read(self, digest: str) -> EpisodeArchive | None: ...


class ArtefactStore(Protocol):
    def put(self, kind: str, level: int, content: str) -> str: ...
    def get(self, artefact: str) -> StoredArtefact | None: ...


class TraceRecord(Protocol):
    """Open spans. No sealed span is ever written (note 150 §4, the walls). An adapter that
    cannot reach its store raises `RecordUnavailable`."""

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:
        """Write the spans, each one row whatever number of times it is seen. Returns how many
        were accepted (new or seen before) and the spans refused, which are the sealed ones."""
        ...

    def calls(
        self, run: str, episode: str, after: int | None = None, payloads: bool = False
    ) -> tuple[Call, ...]:
        """The episode's model and tool calls in order of start; with `after`, only those that
        started later than that time in nanoseconds; payloads only when asked."""
        ...

    def call(self, run: str, episode: str, span: str) -> Call | None:
        """One call of the episode with its payload, or None."""
        ...

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:
        """Per episode that has any, its counts of model calls and tool calls."""
        ...

    def export(self, run: str) -> Iterator[str]:
        """The run's spans as OTLP JSON, a line per batch, the root spans included."""
        ...


class Leases(Protocol):
    """Who may write what now (note 150 §3): `run:<run>`, `baseline:<condition>`, `measure`."""

    def take(self, name: str, holder: str, seconds: float) -> bool: ...
    def renew(self, name: str, holder: str) -> bool: ...
    def release(self, name: str, holder: str) -> None: ...
    def held(self, name: str) -> bool: ...


class Reports(Protocol):
    """Written-once outputs: a lab report, a chain's report, a verification map. `scope` is a
    run, or `chain:<experiment>`."""

    def put(self, scope: str, kind: ReportKind, format: ReportFormat, body: str) -> None: ...
    def get(self, scope: str, kind: ReportKind, format: ReportFormat) -> str | None: ...


@dataclass(frozen=True)
class Stores:
    """The record's stores, whatever holds them: what `cli.build_stores` makes from
    `HABITAT_STORE`, and what `shell.export.load_export` makes from an export."""

    runs: Runs
    archives: ArchiveStore
    artefacts: ArtefactStore
    traces: TraceRecord
    reports: Reports
    leases: Leases | None = None
    # Whether the trace record holds anything to read: False for an export made without its
    # spans and for the file store, where spans are files only the grader reads.
    recorded: bool = True
