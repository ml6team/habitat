"""The in-memory adapters of the record's ports (design note 150 §7): what a replay of an
export is served from (§8), and what the projections' tests run on."""

import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.episodes import EpisodeArchive, archive_digest
from habitat_core.events import GENESIS, Actor, Envelope, Log, Payload, append, computed_hash
from habitat_core.record import (
    ExperimentRun,
    episode_keys,
    experiment_runs,
    followed,
    run_facts,
)
from habitat_core.trace_record import (
    Call,
    Derived,
    SessionKey,
    Span,
    call_of,
    derive,
    ordered,
    otlp_export,
)

from habitat_control.ports import Due, RecordUnavailable, ReportFormat, ReportKind, Stores
from habitat_control.shell.artefacts import StoredArtefact
from habitat_control.shell.store import StoreError


def verify_log(log: Log, run: str) -> None:
    """Recompute every hash and the chain; raises `StoreError` naming the first break."""
    prev = GENESIS
    for index, envelope in enumerate(log):
        if envelope.seq != index:
            raise StoreError(f"{run}: seq {envelope.seq} where {index} was expected")
        if envelope.prev != prev:
            raise StoreError(f"{run}: seq {envelope.seq} is not chained to the one before it")
        if computed_hash(envelope) != envelope.hash:
            raise StoreError(f"{run}: seq {envelope.seq} does not hash to its recorded hash")
        prev = envelope.hash


class MemoryEventStore:
    def __init__(self, run: str, log: Log = ()) -> None:
        self.run = run
        self._log = log
        self._lock = threading.Lock()

    def read(self, after: int | None = None) -> Log:
        log = self._log
        return log if after is None else tuple(e for e in log if e.seq > after)

    def head(self) -> tuple[int, str]:
        log = self._log
        return (log[-1].seq, log[-1].hash) if log else (-1, GENESIS)

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        return self.append_due(lambda _: (payload,), actor, at)[0]

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        with self._lock:
            log = self._log
            extended = log
            for payload in due(log):
                extended = append(extended, run=self.run, at=at, actor=actor, payload=payload)
            self._log = extended
            return extended[len(log) :]

    def extend(self, envelopes: Sequence[Envelope]) -> None:
        """Add envelopes made elsewhere (an import): each must be chained to the head, or
        nothing is added (B150.8)."""
        with self._lock:
            seq, prev = self.head()
            for envelope in envelopes:
                if envelope.seq != seq + 1 or envelope.prev != prev:
                    raise StoreError(f"{self.run}: seq {envelope.seq} is not chained to the head")
                if computed_hash(envelope) != envelope.hash:
                    raise StoreError(f"{self.run}: seq {envelope.seq} does not hash")
                seq, prev = envelope.seq, envelope.hash
            self._log = (*self._log, *envelopes)

    def verify(self) -> None:
        verify_log(self._log, self.run)


def _never(_: str) -> bool:
    return False


class MemoryRuns:
    """Runs held in memory. `running` names the runs a writer holds; a replay has none."""

    def __init__(
        self,
        logs: Mapping[str, Log] | None = None,
        running: Callable[[str], bool] | None = None,
    ) -> None:
        self._stores = {run: MemoryEventStore(run, log) for run, log in (logs or {}).items()}
        self._running: Callable[[str], bool] = running or _never

    def create(self, run: str) -> MemoryEventStore:
        return self._stores.setdefault(run, MemoryEventStore(run))

    def names(self) -> tuple[str, ...]:
        def changed(run: str) -> tuple[bool, datetime | None, str]:
            log = self._stores[run].read()
            return (bool(log), log[-1].at if log else None, run)

        held = [changed(run) for run in self._stores]
        dated = sorted((h for h in held if h[1] is not None), key=lambda h: (h[1], h[2]))
        return (*[h[2] for h in reversed(dated)], *sorted(h[2] for h in held if h[1] is None))

    def log(self, run: str) -> MemoryEventStore | None:
        return self._stores.get(run)

    def followed(self) -> str | None:
        return followed(
            [run_facts(run, self._stores[run].read(), self.running(run)) for run in self.names()]
        )

    def running(self, run: str) -> bool:
        return run in self._stores and self._running(run)

    def experiments(self) -> tuple[ExperimentRun, ...]:
        return experiment_runs({run: store.read() for run, store in self._stores.items()})

    def session(self, session: str) -> SessionKey | None:
        """Whose env session this is, for a recorded tool span (B150.23)."""
        for run, store in self._stores.items():
            for key in episode_keys(store.read()):
                if key.session == session:
                    return SessionKey(run=run, episode=key.episode, case=key.case)
        return None


class MemoryArchives:
    def __init__(self) -> None:
        self._held: dict[str, EpisodeArchive] = {}

    def write(self, archive: EpisodeArchive) -> str:
        digest = archive_digest(archive)
        self._held[digest] = archive
        return digest

    def read(self, digest: str) -> EpisodeArchive | None:
        found = self._held.get(digest)
        if found is not None and archive_digest(found) != digest:
            raise StoreError(f"{digest}: content does not match its digest")
        return found


class MemoryArtefacts:
    def __init__(self) -> None:
        self._held: dict[str, StoredArtefact] = {}

    def put(self, kind: str, level: int, content: str) -> str:
        found = artifact_id(kind, level, content)
        self._held.setdefault(found, StoredArtefact(kind=kind, level=level, content=content))
        return found

    def get(self, artefact: str) -> StoredArtefact | None:
        return self._held.get(artefact)


class MemoryTraceRecord:
    """Open spans in memory. `sessions` answers whose env session a recorded tool span names."""

    def __init__(self, sessions: Callable[[str], SessionKey | None] | None = None) -> None:
        self._sessions = sessions
        self._held: dict[tuple[str, str], tuple[Span, Derived]] = {}
        self._lock = threading.Lock()

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:
        written, refused = 0, list[Span]()
        with self._lock:
            for span in spans:
                derived = derive(span, self._sessions)
                if derived.sealed:
                    refused.append(span)
                    continue
                self._held.setdefault((span.trace_id, span.span_id), (span, derived))
                written += 1
        return written, tuple(refused)

    def _of(self, run: str, episode: str) -> list[tuple[Span, Derived]]:
        return [
            (span, derived)
            for span, derived in tuple(self._held.values())
            if derived.run == run and derived.episode == episode
        ]

    def calls(
        self, run: str, episode: str, after: int | None = None, payloads: bool = False
    ) -> tuple[Call, ...]:
        found = [
            call
            for span, derived in self._of(run, episode)
            if (after is None or span.start_time_unix_nano > after)
            and (call := call_of(span, derived, payloads)) is not None
        ]
        return ordered(found)

    def call(self, run: str, episode: str, span: str) -> Call | None:
        for held, derived in self._of(run, episode):
            if held.span_id == span:
                return call_of(held, derived, payloads=True)
        return None

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:
        wanted = set(episodes)
        found: dict[str, tuple[int, int]] = {}
        for _, derived in tuple(self._held.values()):
            if derived.run != run or derived.episode not in wanted:
                continue
            if derived.call not in ("model", "tool"):
                continue
            models, tools = found.get(derived.episode, (0, 0))
            found[derived.episode] = (
                models + (derived.call == "model"),
                tools + (derived.call == "tool"),
            )
        return found

    def export(self, run: str) -> Iterator[str]:
        spans = sorted(
            (span for span, derived in tuple(self._held.values()) if derived.run == run),
            key=lambda s: (s.start_time_unix_nano, s.span_id),
        )
        for start in range(0, len(spans), 64):
            yield canonical_json(otlp_export(spans[start : start + 64]))


class NoTraceRecord:
    """The trace record of a store that has none (the file store, where the gateway's spans
    are files only the grader reads): nothing is written, and a read says the record is
    unavailable (B150.25)."""

    def __init__(self, reason: str = "this store keeps no trace record") -> None:
        self._reason = reason

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:  # noqa: ARG002
        raise RecordUnavailable(self._reason)

    def calls(
        self,
        run: str,  # noqa: ARG002
        episode: str,  # noqa: ARG002
        after: int | None = None,  # noqa: ARG002
        payloads: bool = False,  # noqa: ARG002
    ) -> tuple[Call, ...]:
        raise RecordUnavailable(self._reason)

    def call(self, run: str, episode: str, span: str) -> Call | None:  # noqa: ARG002
        raise RecordUnavailable(self._reason)

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:  # noqa: ARG002
        raise RecordUnavailable(self._reason)

    def export(self, run: str) -> Iterator[str]:  # noqa: ARG002
        raise RecordUnavailable(self._reason)


class MemoryLeases:
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._held: dict[str, tuple[str, datetime, float]] = {}
        self._lock = threading.Lock()

    def take(self, name: str, holder: str, seconds: float) -> bool:
        with self._lock:
            now = self._clock()
            held = self._held.get(name)
            if held is not None and held[0] != holder and held[1] > now:
                return False
            self._held[name] = (holder, now + timedelta(seconds=seconds), seconds)
            return True

    def renew(self, name: str, holder: str) -> bool:
        with self._lock:
            now = self._clock()
            held = self._held.get(name)
            if held is None or held[0] != holder or held[1] <= now:
                return False
            self._held[name] = (holder, now + timedelta(seconds=held[2]), held[2])
            return True

    def release(self, name: str, holder: str) -> None:
        with self._lock:
            held = self._held.get(name)
            if held is not None and held[0] == holder:
                del self._held[name]

    def held(self, name: str) -> bool:
        held = self._held.get(name)
        return held is not None and held[1] > self._clock()


class MemoryReports:
    def __init__(self) -> None:
        self._held: dict[tuple[str, str, str], str] = {}

    def put(self, scope: str, kind: ReportKind, format: ReportFormat, body: str) -> None:
        self._held[(scope, kind, format)] = body

    def get(self, scope: str, kind: ReportKind, format: ReportFormat) -> str | None:
        return self._held.get((scope, kind, format))


def memory_stores(
    logs: Mapping[str, Log] | None = None, clock: Callable[[], datetime] | None = None
) -> Stores:
    """Empty in-memory stores, or ones holding the given logs. A run is running while its
    lease `run:<run>` has not lapsed (note 150 §3); `clock` is the leases' (a test moves it)."""
    leases = MemoryLeases(clock or (lambda: datetime.now(UTC)))
    runs = MemoryRuns(logs, running=lambda run: leases.held(f"run:{run}"))
    return Stores(
        runs=runs,
        archives=MemoryArchives(),
        artefacts=MemoryArtefacts(),
        traces=MemoryTraceRecord(runs.session),
        reports=MemoryReports(),
        leases=leases,
    )
