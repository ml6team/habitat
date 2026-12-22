"""The routes of the workbench's read contracts (design note 150 §6), and what they read the
record through.

Every route is read-only and names the run in its query where it reads one run's things. The
shapes are `core/workbench/types.py`'s; the projections behind them are `core/workbench/`'s,
pure functions over what `Served` reads from the stores (`habitat_control.ports.Stores`): the
same routes serve a live control on the file store, a replay of an export and a Postgres
record. A caller that serves one log, as every caller did before the ports, gets that log
wrapped as stores (`log_stores`).

Nothing here asks a store for anything of a sealed episode: what is sealed is decided from the
run's log (`core/workbench/reading.py`) before an archive or a call is read (B150.5).
"""

import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Annotated, NoReturn

from fastapi import FastAPI, HTTPException, Query
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import GENESIS, Actor, Envelope, Log, Payload
from habitat_core.record import ExperimentRun, experiment_runs
from habitat_core.runs import RunsView
from habitat_core.trace_record import Call as RecordedCall
from habitat_core.verification_types import VerificationMap
from pydantic import ValidationError

from habitat_control.core.workbench.agents import (
    LAST_CASES,
    agent_cases,
    agent_detail,
    agents_view,
    context_versions,
)
from habitat_control.core.workbench.cases import (
    case_detail,
    cases_page,
    other_case,
    played_of,
)
from habitat_control.core.workbench.declared import Declared, tools_view
from habitat_control.core.workbench.experiments import (
    Record,
    default_experiment,
    experiment_view,
    experiments_view,
)
from habitat_control.core.workbench.reading import CaseFact, RunReading, StepFact, read_run
from habitat_control.core.workbench.traces import call_view
from habitat_control.core.workbench.traces import case_trace as case_trace_of
from habitat_control.core.workbench.traces import session_trace as session_trace_of
from habitat_control.core.workbench.types import (
    AgentDetail,
    AgentsView,
    Call,
    CaseDetail,
    CaseFilter,
    CasesPage,
    CaseTrace,
    ExperimentsView,
    ExperimentView,
    SessionTrace,
    ToolsView,
    VerificationChange,
)
from habitat_control.core.workbench.verification import verification_change as change_of
from habitat_control.ports import (
    ArchiveStore,
    ArtefactStore,
    Due,
    EventStore,
    RecordUnavailable,
    ReportFormat,
    ReportKind,
    Stores,
)
from habitat_control.shell.memory import MemoryArtefacts, NoTraceRecord, verify_log
from habitat_control.shell.store import StoreError, TrajectoryStore

LogSource = Log | Callable[[], Log]
# How long a listing of the runs is kept: a request reads it several times, and on the file
# store each reading loads every log.
LISTING_SECONDS = 2.0
REPLAY_RUN = "replay"


def _read(source: LogSource) -> Log:
    return source() if callable(source) else source


class ServedLog:
    """A served log as an `EventStore` that only reads."""

    def __init__(self, run: str, source: LogSource) -> None:
        self.run = run
        self._source = source

    def read(self, after: int | None = None) -> Log:
        log = _read(self._source)
        return log if after is None else tuple(e for e in log if e.seq > after)

    def head(self) -> tuple[int, str]:
        log = _read(self._source)
        return (log[-1].seq, log[-1].hash) if log else (-1, GENESIS)

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:  # noqa: ARG002
        raise StoreError(f"{self.run}: a served log is read-only")

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:  # noqa: ARG002
        raise StoreError(f"{self.run}: a served log is read-only")

    def verify(self) -> None:
        verify_log(_read(self._source), self.run)


class ServedRuns:
    """One served log as the store's runs, with the other runs a caller can name (`others`
    lists them and `other_log` reads one), as the live control names its data volume's."""

    def __init__(
        self,
        source: LogSource,
        *,
        running: Callable[[], bool] | None = None,
        others: Callable[[], Sequence[str]] | None = None,
        other_log: Callable[[str], Log | None] | None = None,
    ) -> None:
        self._source = source
        self._running = running
        self._others = others
        self._other_log = other_log

    def _served(self) -> str:
        log = _read(self._source)
        return log[0].run if log else REPLAY_RUN

    def names(self) -> tuple[str, ...]:
        served = self._served()
        others = self._others() if self._others is not None else ()
        return (served, *(name for name in others if name != served))

    def log(self, run: str) -> EventStore | None:
        if run == self._served():
            return ServedLog(run, self._source)
        if self._other_log is None or self._other_log(run) is None:
            return None
        read = self._other_log
        return ServedLog(run, lambda: read(run) or ())

    def create(self, run: str) -> EventStore:
        """A served log is read, never started: only a run it serves can be named."""
        found = self.log(run)
        if found is None:
            raise StoreError(f"{run}: a served log starts no run")
        return found

    def followed(self) -> str | None:
        return self._served()

    def running(self, run: str) -> bool:
        return self._running is not None and run == self._served() and self._running()

    def experiments(self) -> tuple[ExperimentRun, ...]:
        logs: dict[str, Log] = {}
        for run in self.names():
            store = self.log(run)
            if store is not None:
                logs[run] = store.read()
        return experiment_runs(logs)


class _NoArchives:
    def write(self, archive: EpisodeArchive) -> str:  # noqa: ARG002
        raise StoreError("this control holds no archive store")

    def read(self, digest: str) -> EpisodeArchive | None:  # noqa: ARG002
        return None


class _MapReports:
    """The verification maps a caller reads by run, as the `Reports` port."""

    def __init__(self, verification: Callable[[str], VerificationMap | None] | None) -> None:
        self._verification = verification

    def put(self, scope: str, kind: ReportKind, format: ReportFormat, body: str) -> None:  # noqa: ARG002
        raise StoreError("a served log's reports are read-only")

    def get(self, scope: str, kind: ReportKind, format: ReportFormat) -> str | None:
        if self._verification is None or (kind, format) != ("verification-map", "json"):
            return None
        found = self._verification(scope)
        return found.model_dump_json() if found is not None else None


def log_stores(
    source: LogSource,
    *,
    archives: ArchiveStore | None = None,
    artefacts: ArtefactStore | None = None,
    running: Callable[[], bool] | None = None,
    runs: Callable[[], RunsView] | None = None,
    run_log: Callable[[str], Log | None] | None = None,
    verification: Callable[[str], VerificationMap | None] | None = None,
) -> Stores:
    """One served log as the record's stores: what a caller of `create_app` that passes a log
    is served from. Its trace record is none, so a trace answers `recorded: false`."""
    return Stores(
        runs=ServedRuns(
            source,
            running=running,
            others=(lambda: tuple(card.run for card in runs().runs)) if runs is not None else None,
            other_log=run_log,
        ),
        archives=archives if archives is not None else _NoArchives(),
        artefacts=artefacts if artefacts is not None else MemoryArtefacts(),
        traces=NoTraceRecord(),
        reports=_MapReports(verification),
        recorded=False,
    )


class StoredTrajectories(TrajectoryStore):
    """An `ArchiveStore` where a `TrajectoryStore` is asked for (the episode watch)."""

    def __init__(self, archives: ArchiveStore) -> None:
        self._archives = archives
        super().__init__(Path("."))

    def write(self, archive: EpisodeArchive) -> str:
        return self._archives.write(archive)

    def read(self, digest: str) -> EpisodeArchive | None:
        return self._archives.read(digest)


def _stamp(store: EventStore) -> object:
    """What changes when the log does, read cheaply: a file's size and time, else the head."""
    path = getattr(store, "path", None)
    if isinstance(path, Path):
        try:
            status = path.stat()
        except OSError:
            return None
        return (status.st_size, status.st_mtime_ns)
    return store.head()


class Served:
    """The record as the routes read it. `live` says whether this control plays (the honesty
    label's mode); `declared` is what the workspace declares, read on every request when it
    is a callable."""

    def __init__(
        self,
        stores: Stores,
        declared: Declared | Callable[[], Declared] | None = None,
        *,
        live: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.stores = stores
        self.live = live
        self._declared = declared
        self._clock = clock
        self._lock = threading.Lock()
        self._logs: dict[str, tuple[object, Log, RunReading]] = {}
        self._listed: tuple[float, tuple[str, ...], tuple[ExperimentRun, ...], str | None] | None
        self._listed = None
        self._read: tuple[float, Declared] | None = None

    @property
    def declared(self) -> Declared:
        """What the workspace declares. A callable is asked again only after the listing's
        time: on a live control it reads the environment's layout."""
        if not callable(self._declared):
            return self._declared if self._declared is not None else Declared()
        with self._lock:
            now = self._clock()
            if self._read is None or now - self._read[0] > LISTING_SECONDS:
                self._read = (now, self._declared() or Declared())
            return self._read[1]

    def _listing(self) -> tuple[float, tuple[str, ...], tuple[ExperimentRun, ...], str | None]:
        with self._lock:
            now = self._clock()
            if self._listed is None or now - self._listed[0] > LISTING_SECONDS:
                runs = self.stores.runs
                self._listed = (now, runs.names(), runs.experiments(), runs.followed())
            return self._listed

    def names(self) -> tuple[str, ...]:
        return self._listing()[1]

    def experiments(self) -> tuple[ExperimentRun, ...]:
        return self._listing()[2]

    def followed(self) -> str | None:
        return self._listing()[3]

    def running(self, run: str) -> bool:
        return self.stores.runs.running(run)

    def _loaded(self, run: str) -> tuple[Log, RunReading] | None:
        store = self.stores.runs.log(run)
        if store is None:
            return None
        stamp = _stamp(store)
        with self._lock:
            held = self._logs.get(run)
            if held is not None and stamp is not None and held[0] == stamp:
                return held[1], held[2]
        try:
            log = store.read()
        except StoreError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        reading = read_run(run, log)
        with self._lock:
            self._logs[run] = (stamp, log, reading)
        return log, reading

    def log(self, run: str) -> Log | None:
        found = self._loaded(run)
        return found[0] if found is not None else None

    def reading(self, run: str) -> RunReading | None:
        found = self._loaded(run)
        return found[1] if found is not None else None

    def followed_log(self) -> Log:
        run = self.followed()
        return (self.log(run) or ()) if run is not None else ()

    def named(self, run: str | None) -> str:
        """The run a request names, else the followed one; 404 for a name that is no run
        (B150.11)."""
        name = run if run is not None else self.followed()
        if name is None or self.stores.runs.log(name) is None:
            raise HTTPException(status_code=404, detail=f"no run {run or 'on record'!r}")
        return name

    def named_log(self, run: str | None) -> tuple[str, Log, RunReading]:
        name = self.named(run)
        found = self._loaded(name)
        if found is None:
            raise HTTPException(status_code=404, detail=f"no run {name!r}")
        return name, found[0], found[1]

    def readings(self, runs: Iterable[str]) -> dict[str, RunReading]:
        found: dict[str, RunReading] = {}
        for run in runs:
            reading = self.reading(run)
            if reading is not None:
                found[run] = reading
        return found

    def archive(self, digest: str | None) -> EpisodeArchive | None:
        """An archive by its digest; none when it is absent or does not read."""
        if digest is None:
            return None
        try:
            return self.stores.archives.read(digest)
        except StoreError:
            return None

    def archives(self, digests: Iterable[str | None]) -> dict[str, EpisodeArchive]:
        found: dict[str, EpisodeArchive] = {}
        for digest in digests:
            archive = self.archive(digest)
            if digest is not None and archive is not None:
                found[digest] = archive
        return found

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:
        """Each episode's counts of recorded model and tool calls; none where the store keeps
        no trace record or cannot be reached."""
        if not self.stores.recorded or not episodes:
            return {}
        try:
            return self.stores.traces.counts(run, episodes)
        except RecordUnavailable:
            return {}

    def verification_map(self, run: str) -> VerificationMap | None:
        """The run's stored map; none for a name that is no run (looked up among the runs,
        never joined to a path) or a run without one."""
        if self.stores.runs.log(run) is None:
            return None
        body = self.stores.reports.get(run, "verification-map", "json")
        if body is None:
            return None
        try:
            return VerificationMap.model_validate_json(body)
        except ValidationError:
            return None

    def graded_by(self, digest: str) -> Iterator[tuple[str, str]]:
        """The runs and episodes whose grade names the archive, the followed run first."""
        followed = self.followed()
        names = self.names()
        for run in dict.fromkeys((*((followed,) if followed else ()), *names)):
            log = self.log(run)
            for envelope in log or ():
                payload = envelope.payload
                if payload.type == "EpisodeGraded" and payload.trajectory == digest:
                    yield run, payload.episode_id


RunQuery = Annotated[str | None, Query(description="The run; the followed run without one.")]
ExperimentQuery = Annotated[
    str | None, Query(description="The experiment; the default one without one.")
]


def _missing(what: str) -> NoReturn:
    raise HTTPException(status_code=404, detail=what)


def workbench_routes(app: FastAPI, served: Served) -> None:
    """Register the read contracts' routes on the control API."""

    def record() -> Record:
        """Every experiment's runs, read: what the projections fold."""
        rows = served.experiments()
        runs = tuple(dict.fromkeys(row.run for row in rows))
        return Record(
            rows=rows,
            readings=served.readings(runs),
            running=frozenset(run for run in runs if served.running(run)),
        )

    def shown(held: Record, experiment: str | None) -> str | None:
        """The experiment a request names, else the default one (B150.37); 404 for a name
        that is no experiment."""
        if experiment is None:
            return default_experiment(served.names(), held)
        if experiment not in held.names():
            _missing(f"no experiment {experiment!r}")
        return experiment

    def maps(held: Record, experiment: str) -> dict[str, VerificationMap]:
        found: dict[str, VerificationMap] = {}
        for row in held.of(experiment):
            stored = served.verification_map(row.run)
            if stored is not None:
                found[row.run] = stored
        return found

    def session(run: str | None, episode: str) -> tuple[str, RunReading, CaseFact, StepFact]:
        """An episode of the named run with its case and step. 404 for a name that is no run,
        an episode that is not in the run, or one on the sealed split (B150.5, B150.11):
        decided from the log, before the archive store or the trace record is asked."""
        name, _, reading = served.named_log(run)
        found = reading.step_of(episode)
        if found is None:
            _missing(f"no episode {episode!r} in this run")
        return name, reading, found[0], found[1]

    def recorded_calls(run: str, episode: str, payloads: bool = False) -> tuple[RecordedCall, ...]:
        """The episode's recorded calls; none where the store keeps no trace record; 503
        when the record cannot be reached (B150.25)."""
        if not served.stores.recorded:
            return ()
        try:
            return served.stores.traces.calls(run, episode, payloads=payloads)
        except RecordUnavailable as error:
            raise HTTPException(
                status_code=503, detail=f"the trace record is unavailable: {error}"
            ) from error

    @app.get("/api/experiments", tags=["workbench"])
    def list_experiments() -> ExperimentsView:
        """Every experiment, and the one shown when none is named."""
        return experiments_view(record(), served.names(), served.declared)

    @app.get("/api/experiments/{experiment}", tags=["workbench"])
    def one_experiment(experiment: str) -> ExperimentView:
        """Everything the Experiment page shows; 404 for a name that is no experiment."""
        held = record()
        found = experiment_view(
            experiment, held, served.declared, live=served.live, maps=maps(held, experiment)
        )
        if found is None:
            _missing(f"no experiment {experiment!r}")
        return found

    @app.get("/api/experiments/{experiment}/verification", tags=["workbench"])
    def verification_change(experiment: str) -> VerificationChange:
        """Who checks each kind of step at the baseline condition and now; 404 with no
        verification map at all."""
        held = record()
        if experiment not in held.names():
            _missing(f"no experiment {experiment!r}")
        stored = maps(held, experiment)
        baseline = held.baseline(experiment)
        latest = next(
            (row.run for row in reversed(held.loops(experiment)) if row.run in stored), None
        )
        found = change_of(
            stored.get(baseline) if baseline is not None else None,
            stored.get(latest) if latest is not None else None,
        )
        if found is None:
            _missing("no verification map for this experiment")
        return found

    @app.get("/api/cases", tags=["workbench"])
    def list_cases(
        experiment: ExperimentQuery = None,
        run: RunQuery = None,
        agent: str | None = None,
        filter: CaseFilter = "all",
        after: str | None = None,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> CasesPage:
        """Finished cases and cases handed to a person, newest first: of the run named, else
        of the experiment named, else of the default experiment, else of the followed run."""
        held = record()
        if run is not None:
            readings = [served.named_log(run)[2]]
        else:
            chosen = shown(held, experiment)
            if chosen is not None:
                readings = [
                    held.readings[row.run] for row in held.of(chosen) if row.run in held.readings
                ]
            else:
                followed = served.followed()
                reading = served.reading(followed) if followed is not None else None
                readings = [reading] if reading is not None else []
        return cases_page(
            readings,
            played_of(held),
            served.declared,
            agent=agent,
            chosen=filter,
            after=after,
            limit=limit,
        )

    def case_of(run: str | None, case: str) -> tuple[str, RunReading, CaseFact]:
        name, _, reading = served.named_log(run)
        found = reading.case(case)
        if found is None:
            _missing(f"no case {case!r} in this run")
        return name, reading, found

    @app.get("/api/cases/{case:path}/trace", tags=["workbench"])
    def case_trace(case: str, run: RunQuery = None) -> CaseTrace:
        """A case's sessions, one per step an agent did, with their counts of calls."""
        name, _, found = case_of(run, case)
        calls = {
            step.episode: recorded_calls(name, step.episode)
            for step in found.steps
            if step.episode is not None
        }
        archives = served.archives(
            step.archive for step in found.steps if calls.get(step.episode or "")
        )
        return case_trace_of(found, calls=calls, archives=archives, running=served.running(name))

    @app.get("/api/cases/{case:path}", tags=["workbench"])
    def one_case(case: str, run: RunQuery = None) -> CaseDetail:
        """A case's path, what was done at the step that decided it, and its other way; 404
        for a case that is not in the run, or one still open."""
        name, reading, found = case_of(run, case)
        if found.outcome is None:
            _missing(f"the case {case!r} is still open")
        held = record()
        if name not in held.readings:
            held = Record(
                rows=held.rows, readings={**held.readings, name: reading}, running=held.running
            )
        played = played_of(held)
        other = other_case(found, played, held)
        steps = [*found.steps, *(other[0].steps if other is not None else ())]
        return case_detail(
            found,
            reading,
            played,
            served.declared,
            archives=served.archives(step.archive for step in steps),
            recorded=served.counts(name, [s.episode for s in found.steps if s.episode]),
            other=other,
        )

    @app.get("/api/episodes/{episode}/trace", tags=["workbench"])
    def session_trace(
        episode: str,
        run: RunQuery = None,
        payload: int = Query(default=0, ge=0, le=1),
        after: str | None = None,
    ) -> SessionTrace:
        """A session's turns from the trace record; 404 for an episode that is not in the run
        or is on the sealed split; 503 when the record cannot be reached. With `after`, the
        calls that started later than that time in nanoseconds."""
        name, _, _, step = session(run, episode)
        if after is not None and not after.isdigit():
            raise HTTPException(status_code=422, detail="after is a time in nanoseconds")
        # The lines read the payloads whatever was asked (note 151); the turns carry them only
        # when asked.
        calls = recorded_calls(name, episode, payloads=True)
        return session_trace_of(
            name,
            episode,
            step.department,
            calls,
            served.declared,
            archive=served.archive(step.archive),
            playing=served.running(name) and not step.ended,
            after=int(after) if after is not None else None,
            payloads=bool(payload),
        )

    @app.get("/api/episodes/{episode}/trace/{span}", tags=["workbench"])
    def one_call(episode: str, span: str, run: RunQuery = None) -> Call:
        """One call of a session with its payload."""
        name, _, _, step = session(run, episode)
        found = None
        if served.stores.recorded:
            try:
                found = served.stores.traces.call(name, episode, span)
            except RecordUnavailable as error:
                raise HTTPException(
                    status_code=503, detail=f"the trace record is unavailable: {error}"
                ) from error
        if found is None:
            _missing(f"no call {span!r} in this session")
        return call_view(found, step.department, served.declared)

    @app.get("/api/agents", tags=["workbench"])
    def list_agents(experiment: ExperimentQuery = None) -> AgentsView:
        """Every agent of an experiment with its version now (note 153 §3); 404 with no
        experiment on record."""
        held = record()
        chosen = shown(held, experiment)
        found = agents_view(chosen, held, served.declared) if chosen is not None else None
        if found is None:
            _missing("no experiment on record" if chosen is None else f"no experiment {chosen!r}")
        return found

    @app.get("/api/agents/{agent}", tags=["workbench"])
    def one_agent(agent: str, experiment: ExperimentQuery = None) -> AgentDetail:
        """An agent across an experiment's learning loops; 404 for an agent it does not name."""
        held = record()
        chosen = shown(held, experiment)
        if chosen is None:
            _missing("no experiment on record")
        last = agent_cases(chosen, held, agent)[:LAST_CASES]
        archives = served.archives(
            step.archive for case, _ in last for step in case.steps if step.agent == agent
        )
        contents: dict[str, str] = {}
        for _, artefact in context_versions(chosen, held, agent):
            stored = served.stores.artefacts.get(artefact)
            if stored is not None:
                contents[artefact] = stored.content
        found = agent_detail(
            agent,
            chosen,
            held,
            played_of(held),
            served.declared,
            archives=archives,
            contents=contents,
        )
        if found is None:
            _missing(f"no agent {agent!r} in this experiment")
        return found

    @app.get("/api/tools", tags=["workbench"])
    def list_tools() -> ToolsView:
        """Per department, each tool's title and kind from the workspace's verification
        policy; empty without one."""
        return tools_view(served.declared)
