"""The control API: read-only replay of an event log and its episodes (design notes 005, 016),
over a recorded or a growing log; on a live floor, the visit routes too (notes 034, 035)."""

import asyncio
import os
import stat
import threading
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from habitat_core.baseline import BaselinesView
from habitat_core.calibration import CalibrationReport, calibration, played
from habitat_core.environment_view import EnvironmentsView, environments
from habitat_core.episodes import CounterpartKind, EpisodeArchive
from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    CandidateProposed,
    Envelope,
    Log,
    envelope_json,
)
from habitat_core.floor_types import UsageTotals
from habitat_core.floor_view import FloorView, floor_view
from habitat_core.history import TimelineView, history
from habitat_core.jobs import JobsState
from habitat_core.lab_report import LabView, lab_view
from habitat_core.model_view import ModelsView
from habitat_core.organisation import Organisation
from habitat_core.overview import OverviewView, overview
from habitat_core.plugins import PluginRegistry, plugin_registry
from habitat_core.races import FrontierView, LayerRaceView, frontier, layer_race
from habitat_core.record import sealed_episodes
from habitat_core.recursion import RecursionView, recursion_view
from habitat_core.registry import Registry, registry
from habitat_core.requests import request_rows
from habitat_core.runs import RunsView
from habitat_core.scorecard import ScorecardView, scorecard
from habitat_core.state import RunMeta, RunState, fold
from habitat_core.verification_types import VerificationMap, VerificationPolicy
from habitat_core.workspace import (
    AgentManifest,
    EnvironmentDecl,
    OrgManifest,
    Team,
    TelemetryLinks,
    Workspace,
)
from pydantic import BaseModel, ConfigDict, Field

from habitat_control import __version__
from habitat_control.api_workbench import (
    Served,
    StoredTrajectories,
    log_stores,
    workbench_routes,
)
from habitat_control.core.episodes import EpisodeRow, episodes
from habitat_control.core.replay import MAX_SPEED, page, schedule, since
from habitat_control.core.run_detail import RunDetail
from habitat_control.core.trajectories import (
    TrajectoriesPage,
    TrajectoryRow,
    summed,
    trajectory_rows,
)
from habitat_control.core.visits import (
    VISIT_HEADER,
    VisitCards,
    VisitOpened,
    VisitRequest,
    VisitSay,
    VisitStatus,
    VisitTurns,
)
from habitat_control.core.watch import EpisodeTurns, recorded_turns, watched
from habitat_control.core.workbench.declared import Declared, asks_of
from habitat_control.core.workbench.types import Asks
from habitat_control.ports import ArchiveStore, Stores
from habitat_control.shell.adapter_desk import (
    ADAPTERS_PREFIX,
    AdapterAnswer,
    AdapterAnswered,
    AdapterDesk,
    AdaptersView,
)
from habitat_control.shell.adoptions import (
    ADOPT_SUFFIX,
    BASELINES_PREFIX,
    Adopted,
    AdoptRequest,
    BaselineDesk,
)
from habitat_control.shell.approvals import (
    DECISIONS_PREFIX,
    PERSON_HEADER,
    DecisionAnswer,
    DecisionAnswered,
    DecisionDesk,
    WaitingDecisions,
)
from habitat_control.shell.artefacts import ArtefactError, ArtefactStore
from habitat_control.shell.ingest import INGEST_PATH
from habitat_control.shell.lab import ExperimentArms
from habitat_control.shell.people import (
    REQUESTS_PREFIX,
    REVIEWS_PATH,
    Answered,
    RequestAnswer,
    RequestDesk,
    RequestsView,
    ReviewRequest,
)
from habitat_control.shell.runs import served_detail, served_runs
from habitat_control.shell.store import StoreError
from habitat_control.shell.visits import Refused, VisitDesk
from habitat_control.shell.watch import EpisodeWatch

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
RunQuery = Annotated[
    str | None, Query(description="The run, by its name; the followed run without one.")
]
VISIT_PREFIX = "/api/visits"
Sleep = Callable[[float], Awaitable[None] | None]
LogSource = Log | Callable[[], Log]


class Health(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    mode: Literal["replay", "live"]


class LiveInfo(BaseModel):
    """How a live floor runs, for the status line's honesty label (note 035)."""

    model_config = ConfigDict(frozen=True)

    regime: str
    profile: str
    transport: Literal["gateway", "direct"]
    guardrails: bool
    speed: float
    concurrency: int


class RunInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    run: RunMeta | None
    events: int
    head: str
    mode: Literal["replay", "live"] = "replay"
    live: LiveInfo | None = None
    # Design note 128 §2: the run's writer is alive, so the page follows it as it grows.
    running: bool = False


class EventsPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    events: tuple[Envelope, ...]
    next_after: int


class EpisodesPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    episodes: tuple[EpisodeRow, ...]


class DepartmentInfo(BaseModel):
    """A department as the Workplace map names it (design note 143, B143.22)."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    title: str | None = None
    icon: str | None = None
    # Design note 145 §2f: its business function, whether its cases have a requester, and its
    # organisation; the town draws them (B145.34, B145.38, B145.40).
    function: str | None = None
    requester: bool = True
    organisation: str | None = None


class ScenarioVisit(BaseModel):
    """One visit of a scenario's journey: its store, the store's title, its τ task and the
    processes its gold exercises (design note 143 §2a)."""

    model_config = ConfigDict(frozen=True)

    store: str
    title: str
    task: str
    processes: tuple[str, ...] = ()


class ScenarioLatest(BaseModel):
    """A scenario's latest journey on record: the run, its outcome, its visits passed, and the
    store it failed at first (none when it passed)."""

    model_config = ConfigDict(frozen=True)

    run: str
    outcome: str
    passed_visits: int
    visits: int
    failed_at: str | None = None
    at: str


class ScenarioView(BaseModel):
    """One of the environment's processes as the page draws it (design note 143 §7): the
    scenario (its template), its title, the laid-out journey and its visits in order, and its
    latest outcome."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    journey: str
    visits: tuple[ScenarioVisit, ...]
    latest: ScenarioLatest | None = None


class ProcessStep(BaseModel):
    """One step of a process: an agent's, or a person's (design note 145 §2f)."""

    model_config = ConfigDict(frozen=True)

    agent: str | None = None
    person: str | None = None


class ProcessView(BaseModel):
    """One of the environment's processes as a route of hand-overs (design note 145 §2f): its
    title, the type its cases carry on the tray, and its steps in order."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str | None = None
    type: str | None = None
    steps: tuple[ProcessStep, ...] = ()


class OrganisationView(BaseModel):
    """The organisation's environments for the page (design note 126 §4): which departments
    work together, which one holds their processes, and the name the page shows; none in a
    bare replay, where each department is an environment of its own. Design note 143
    (B143.22): the departments, each store's team as `org.yaml` declares it and the
    environment's scenarios, so the Workplace map reads its desks from the constitution."""

    model_config = ConfigDict(frozen=True)

    environments: tuple[EnvironmentDecl, ...] = ()
    teams: dict[str, Team] = Field(default_factory=dict[str, Team])
    departments: tuple[DepartmentInfo, ...] = ()
    scenarios: tuple[ScenarioView, ...] = ()
    # Design note 145 §2f: the look an agent's manifest assigns it; an agent not named here is
    # the neutral figure.
    looks: dict[str, str] = Field(default_factory=dict[str, str])
    # Design note 145 §2f: the processes `processes.yaml` declares beside `org.yaml`, if any.
    processes: tuple[ProcessView, ...] = ()
    # Design note 150 §6 and §9: per agent, whom its role asks above which limit, from the
    # controls the workspace's organisation document declares; none where it declares none.
    asks: dict[str, tuple[Asks, ...]] = Field(default_factory=dict[str, tuple[Asks, ...]])


def organisation_view(
    workspace: Workspace,
    scenarios: tuple[ScenarioView, ...] = (),
    processes: tuple[ProcessView, ...] = (),
) -> OrganisationView:
    """The workspace's organisation for the page: its environments, teams and departments
    (B143.22), and the scenarios the caller read from the environment's layout."""
    return declared_organisation(workspace.org, workspace.agents, scenarios, processes)


def declared_organisation(
    org: OrgManifest,
    agents: tuple[AgentManifest, ...],
    scenarios: tuple[ScenarioView, ...] = (),
    processes: tuple[ProcessView, ...] = (),
) -> OrganisationView:
    """An organisation for the page from its declarations alone (design note 145 §2d: a replay
    draws the same town as the live page)."""
    return OrganisationView(
        environments=org.environments,
        teams=dict(org.teams),
        departments=tuple(
            DepartmentInfo(
                id=d.id,
                name=d.name,
                title=d.title,
                icon=d.icon,
                function=d.function,
                requester=d.requester,
                organisation=d.organisation,
            )
            for d in org.departments
        ),
        scenarios=scenarios,
        looks={a.id: a.look for a in agents if a.look},
        processes=processes,
    )


class TelemetryInfo(BaseModel):
    """Links the workspace names for the UI (design note 039); none in a bare replay."""

    model_config = ConfigDict(frozen=True)

    links: TelemetryLinks | None = None


async def _pause(sleep: Sleep, seconds: float) -> None:
    if seconds <= 0:
        return
    result = sleep(seconds)
    if result is not None:
        await result


class _Projections:
    """The log's projections, recomputed only when a growing log has grown."""

    def __init__(self, source: LogSource, trajectories: ArchiveStore | None) -> None:
        self._source = source
        self._store = trajectories
        # What a served log is known by: its length and its last envelope's hash, so a
        # followed run that gives way to another of the same length is read again.
        self._stamp: tuple[int, str] | None = None
        # FastAPI runs these sync routes in a thread pool: one thread recomputes while the
        # others wait, so no request reads a half-updated set of projections.
        self._lock = threading.Lock()
        # Archives are named by their content's digest, so one read per digest is enough.
        self._archives: dict[str, EpisodeArchive | None] = {}
        self.log: Log = ()
        self.head = fold(())
        self.graded: tuple[EpisodeRow, ...] = ()
        # Design note 150 §6 (B150.5): the episodes on the sealed split, which no list holds.
        self.sealed: frozenset[str] = frozenset()
        self.registry: Registry = registry(())
        self.environments: EnvironmentsView = environments(())
        self.recursion: RecursionView = recursion_view(self.registry)
        self.floor: FloorView = floor_view(())
        self.plugins: PluginRegistry = plugin_registry(())
        self.registered: frozenset[str] = frozenset()
        self.trajectories: tuple[TrajectoryRow, ...] = ()
        self.timeline: TimelineView = history(())
        self.frontier: FrontierView = frontier((), {})
        self.layers: LayerRaceView = layer_race(())
        self.calibration: CalibrationReport = calibration((), ())
        self.scorecard: ScorecardView = scorecard(())
        self.lab: LabView = lab_view(())

    def _archive(self, digest: str) -> EpisodeArchive | None:
        if digest not in self._archives:
            try:
                found = self._store.read(digest) if self._store is not None else None
            except StoreError:
                found = None
            if found is None:
                return None  # not cached: a live run may write it later
            self._archives[digest] = found
        return self._archives[digest]

    def current(self) -> "_Projections":
        with self._lock:
            return self._refresh()

    def _refresh(self) -> "_Projections":
        log = self._source() if callable(self._source) else self._source
        stamp = (len(log), log[-1].hash if log else "")
        if stamp != self._stamp:
            self._stamp = stamp
            self.log = log
            self.head = fold(log)
            self.graded = episodes(log)
            self.sealed = sealed_episodes(log)
            self.registry = registry(log)
            self.environments = environments(log)
            self.recursion = recursion_view(self.registry)
            self.floor = floor_view(log)
            self.plugins = plugin_registry(log)
            self.registered = frozenset(
                e.payload.artefact_id for e in log if isinstance(e.payload, ArtefactRegistered)
            )
            archives = {row.trajectory: self._archive(row.trajectory) for row in self.graded}
            self.trajectories = trajectory_rows(log, archives)
            self.timeline = history(log)
            usage: dict[str, UsageTotals] = {}
            counterparts: dict[str, CounterpartKind] = {}
            for row in self.graded:
                archive = archives.get(row.trajectory)
                totals = summed(archive)
                if totals is not None:
                    usage[row.episode_id] = totals
                if archive is not None:
                    counterparts[row.episode_id] = archive.record.counterpart
            self.frontier = frontier(log, usage)
            self.layers = layer_race(log)
            departments = tuple(d.id for d in self.head.departments)
            self.calibration = calibration(played(log, counterparts), departments)
            self.scorecard = scorecard(log)
            self.lab = lab_view(log)
        return self


class ServedArtefact(BaseModel):
    """`/api/artefacts/{artefact}`: an artefact's kind, level and content, and its parents in
    the run that registered it (design note 136 §5)."""

    model_config = ConfigDict(frozen=True)

    kind: str
    level: int
    content: str
    parents: tuple[str, ...] = ()


class _ExportedPages(StaticFiles):
    """The static export with its pages at their own addresses: the export writes a page as
    `<name>.html` beside a directory of the same name that holds the page's data but no
    `index.html`, so `/stage` is served from `stage.html` (design note 145 §2e). Any other path
    is served as `StaticFiles` serves it."""

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        found = super().lookup_path(path)
        _, held = found
        if (held is not None and stat.S_ISREG(held.st_mode)) or not path.strip("/"):
            return found
        if path.endswith(("/", ".html")):
            return found
        if held is not None and super().lookup_path(os.path.join(path, "index.html"))[1]:
            return found
        page = super().lookup_path(f"{path}.html")
        return page if page[1] is not None and stat.S_ISREG(page[1].st_mode) else found


def _answer[T](result: T | Refused) -> T:
    if isinstance(result, Refused):
        raise HTTPException(status_code=result.status, detail=result.detail)
    return result


def declared_of(
    organisation: OrganisationView | None,
    policy: VerificationPolicy | None = None,
    controls: Organisation | None = None,
) -> Declared:
    """What the workspace declares for the read contracts (design note 150 §6): its process
    and role titles from the organisation the page draws, its verification policy and the
    controls of its organisation document."""
    view = organisation or OrganisationView()
    processes = {s.id: s.title for s in view.scenarios}
    processes.update({p.id: p.title for p in view.processes if p.title})
    return Declared(
        policy=policy,
        asks={**view.asks, **asks_of(controls)},
        processes=processes,
        roles={role.agent: role.title for team in view.teams.values() for role in team.roles},
    )


def create_app(
    log: LogSource | None = None,
    *,
    web_dir: Path | None,
    stores: Stores | None = None,
    policy: VerificationPolicy | None = None,
    controls: Organisation | None = None,
    sleep: Sleep = asyncio.sleep,
    trajectories: ArchiveStore | None = None,
    artefacts: ArtefactStore | None = None,
    visits: VisitDesk | None = None,
    live: LiveInfo | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
    jobs: Callable[[], JobsState] | None = None,
    telemetry: TelemetryLinks | None = None,
    decisions: DecisionDesk | None = None,
    requests: RequestDesk | None = None,
    runs: Callable[[], RunsView] | None = None,
    baselines: Callable[[], BaselinesView] | None = None,
    run_detail: Callable[[str], RunDetail | None] | None = None,
    adoptions: BaselineDesk | None = None,
    organisation: OrganisationView | Callable[[], OrganisationView] | None = None,
    running: Callable[[], bool] | None = None,
    watch: EpisodeWatch | None = None,
    models: ModelsView | None = None,
    run_log: Callable[[str], Log | None] | None = None,
    arms: Callable[[str], ExperimentArms | None] | None = None,
    verification: Callable[[str], VerificationMap | None] | None = None,
    adapters: AdapterDesk | None = None,
) -> FastAPI:
    """Serve a log read-only. With `visits`, the one write path: the visit routes (note 034).
    `runs` and `baselines` list the data volume's runs and the workspace's baselines for the
    Overview (note 055); without them, the one log served and no baseline. `organisation` is
    the workspace's environments (note 126); without it, none. `running` says whether the
    log's writer is alive, and `watch` reads an episode's turns while it plays (note 128);
    without them, the log is a recording and turns come from archives only. `models` is the
    workspace's model routes and options (note 129); without it, none. `run_log` reads any
    run's log in the data volume by name, for the registry and the environments of a run other
    than the followed one (note 135); without it, only the served log's. `verification` reads a
    run's verification map by name (note 145 §3); without it, none.

    Design note 150 §6 and §7: with `stores` the app reads the record through the ports (the
    file store, an export loaded into memory, Postgres) and `log` may be left out: the log
    served is then the followed run's, and `trajectories`, `artefacts`, `run_log` and
    `verification` are the stores'. Without `stores`, the one log is wrapped as stores, so
    the same routes answer. `policy` is the workspace's verification policy (a tool's title
    and kind) and `controls` its organisation document (whom an agent asks)."""
    if stores is None:
        source: LogSource = log if log is not None else ()
        stores = log_stores(
            source,
            archives=trajectories,
            artefacts=artefacts,
            running=running,
            runs=runs,
            run_log=run_log,
            verification=verification,
        )
        archives: ArchiveStore | None = trajectories
    else:
        archives = stores.archives
        artefacts = artefacts if artefacts is not None else stores.artefacts
    held = stores

    def declared() -> Declared:
        view = organisation() if callable(organisation) else organisation
        return declared_of(view, policy, controls)

    served = Served(held, declared, live=live is not None)
    if log is None:

        def followed_log() -> Log:
            return served.followed_log()

        def followed_running() -> bool:
            followed = served.followed()
            return followed is not None and served.running(followed)

        log = followed_log
        running = running or followed_running
    projections = _Projections(log, archives)
    is_running = running or (lambda: False)
    watching = watch or EpisodeWatch(
        lambda: projections.current().log,
        StoredTrajectories(archives) if archives is not None else None,
        is_running,
        None,
    )
    mode: Literal["replay", "live"] = "live" if live is not None else "replay"
    app = FastAPI(
        title="Habitat control API",
        version=__version__,
        description="Read-only replay of a recorded event log and its graded episodes.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def read_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method in READ_METHODS:
            return await call_next(request)
        if visits is not None and request.url.path.startswith(VISIT_PREFIX):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "visit requests are JSON"}, status_code=415)
            return await call_next(request)
        if decisions is not None and request.url.path.startswith(DECISIONS_PREFIX):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "decision answers are JSON"}, status_code=415)
            return await call_next(request)
        adopting = request.url.path.startswith(BASELINES_PREFIX) and request.url.path.endswith(
            ADOPT_SUFFIX
        )
        if adoptions is not None and adopting:
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "adoptions are JSON"}, status_code=415)
            return await call_next(request)
        # Design note 163 §8: a person's decision on an adapter version.
        if adapters is not None and request.url.path.startswith(ADAPTERS_PREFIX):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "adapter decisions are JSON"}, status_code=415)
            return await call_next(request)
        if requests is not None and request.url.path.startswith((REQUESTS_PREFIX, REVIEWS_PATH)):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "answers are JSON"}, status_code=415)
            return await call_next(request)
        # Design note 150 §7: the collector's delivery of open spans, where the ingest is
        # mounted (`shell.ingest.mount_ingest`); it checks its own token.
        if request.url.path == INGEST_PATH and getattr(app.state, "ingest", None) is not None:
            return await call_next(request)
        return JSONResponse({"detail": f"{mode} is read-only"}, status_code=405)

    @app.get("/healthz")
    def healthz() -> Health:
        return Health(name="habitat-control", version=__version__, mode=mode)

    def sealed_or_absent(run_log_: Log, episode_id: str) -> None:
        """B150.5, B150.11: an episode the run does not hold, or one on the sealed split, is
        unknown: 404, decided from the log, before any store is asked."""
        if watched(run_log_, episode_id) is None:
            raise HTTPException(status_code=404, detail=f"no episode {episode_id} in this run")

    @app.get("/api/run")
    def run(run: RunQuery = None) -> RunInfo:
        """The followed run, or the run named by `run` (design note 150 §6); 404 for a name
        that is no run."""
        if run is not None:
            name, named, _ = served.named_log(run)
            state = fold(named)
            return RunInfo(
                run=state.run,
                events=len(named),
                head=state.head,
                mode=mode,
                running=served.running(name),
            )
        now = projections.current()
        return RunInfo(
            run=now.head.run,
            events=len(now.log),
            head=now.head.head,
            mode=mode,
            live=live,
            running=is_running(),
        )

    @app.get("/api/events")
    def events(
        after: int = -1,
        limit: int = Query(default=500, ge=1, le=5000),
        run: RunQuery = None,
    ) -> EventsPage:
        """The followed run's events after `after`, or those of the run named by `run`."""
        source = projections.current().log if run is None else served.named_log(run)[1]
        selected = page(source, after, limit)
        return EventsPage(events=selected, next_after=selected[-1].seq if selected else after)

    @app.get("/api/state")
    def state(at: int | None = None) -> RunState:
        now = projections.current()
        return now.head if at is None else fold(e for e in now.log if e.seq <= at)

    if jobs is not None:

        @app.get("/api/jobs")
        def list_jobs() -> JobsState:
            """The scheduler's jobs and their states (note 037)."""
            return jobs()

    @app.get("/api/floor")
    def floor(at: int | None = None) -> FloorView:
        """The inspector's and the Agent view's projection, up to `at` (note 035)."""
        now = projections.current()
        return now.floor if at is None else floor_view(e for e in now.log if e.seq <= at)

    @app.get("/api/episodes")
    def list_episodes(run: RunQuery = None) -> EpisodesPage:
        """The followed run's graded episodes, or those of the run named by `run`."""
        if run is not None:
            _, named, reading = served.named_log(run)
            return EpisodesPage(
                episodes=tuple(r for r in episodes(named) if r.episode_id not in reading.sealed)
            )
        now = projections.current()
        return EpisodesPage(episodes=tuple(r for r in now.graded if r.episode_id not in now.sealed))

    @app.get("/api/models")
    def model_routes() -> ModelsView:
        """Each agent's model routes per profile, their prices and the profiles' model
        options (design note 129); none in a replay of one log."""
        return models or ModelsView()

    def named_turns(run: str, episode_id: str, after: int) -> EpisodeTurns:
        """A named run's episode: its archive's turns once graded; a named run that is not
        the followed one is read as a recording, so an open episode has none to show."""
        named = served.named_log(run)[1]
        sealed_or_absent(named, episode_id)
        found = watched(named, episode_id)
        if found is None or found.graded is None:
            return EpisodeTurns(turns=(), after=after, ended=found is None or found.completed)
        archive = served.archive(found.graded.trajectory)
        transcript = archive.record.transcript if archive is not None else ()
        return recorded_turns(transcript, after, found.graded)

    @app.get("/api/episodes/{episode_id}/turns")
    async def episode_turns(
        episode_id: str, after: int = Query(default=0, ge=0), run: RunQuery = None
    ) -> EpisodeTurns:
        """An episode's conversation after `after`: the env session's while it plays, its
        archive's once graded (design note 128 §3); of the run named by `run`, else of the
        followed one. 404 for an episode the run does not hold or one on the sealed split."""
        if run is not None and run != served.followed():
            return named_turns(run, episode_id, after)
        if run is not None:
            served.named(run)
        return _answer(await watching.turns(episode_id, after))

    @app.get("/api/trajectories/{digest}")
    def trajectory(digest: str) -> EpisodeArchive:
        """An episode's archive by its digest, whichever run graded it (design note 150 §6: a
        digest is its own key); 404 for a digest no run's grade names, or one a sealed
        episode's grade names, decided from the logs before the archive is read."""
        graded_by = next(served.graded_by(digest), None)
        if archives is None or graded_by is None:
            raise HTTPException(status_code=404, detail="no such trajectory in this record")
        reading = served.reading(graded_by[0])
        if reading is None or graded_by[1] in reading.sealed:
            raise HTTPException(status_code=404, detail="no such trajectory in this record")
        try:
            archive = archives.read(digest)
        except StoreError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if archive is None:
            raise HTTPException(status_code=404, detail="trajectory archive missing")
        return archive

    def other_log(run: str) -> Log:
        """B135.4: a named run's log; 404 for a name that is not a run in the data volume."""
        return served.named_log(run)[1]

    # Design note 150 §6: the workbench's read contracts.
    workbench_routes(app, served)

    @app.get("/api/experiments/{name}/arms")
    def experiment_models(name: str) -> ExperimentArms:
        """Design note 135: the models a layer experiment tries, the baseline first; 404 for a
        name that is not one of the workspace's layer experiments."""
        found = arms(name) if arms is not None else None
        if found is None:
            raise HTTPException(status_code=404, detail=f"no layer experiment {name!r}")
        return found

    @app.get("/api/registry")
    def run_registry(run: str | None = None) -> Registry:
        """Contexts, candidates, evaluations, gate decisions and promotions (note 024); of the
        run named by `run`, else of the followed one (note 135)."""
        return projections.current().registry if run is None else registry(other_log(run))

    @app.get("/api/plugins")
    def run_plugins() -> PluginRegistry:
        """Plugin artefacts with their lineage, tests and approvals (design note 053)."""
        return projections.current().plugins

    @app.get("/api/environments")
    def run_environments(run: str | None = None) -> EnvironmentsView:
        """Search rounds, scored variants, touches and curricula (note 029); of the run named
        by `run`, else of the followed one (note 135)."""
        return projections.current().environments if run is None else environments(other_log(run))

    @app.get("/api/trajectories")
    def list_trajectories() -> TrajectoriesPage:
        """Graded episodes with configuration, timing, usage and counterpart (note 039)."""
        return TrajectoriesPage(trajectories=projections.current().trajectories)

    @app.get("/api/telemetry")
    def telemetry_links() -> TelemetryInfo:
        """The links the workspace names for its traces (note 039). Design note 150 §10:
        Langfuse is no part of the stack, so there is none unless the workspace names one."""
        return TelemetryInfo(links=telemetry)

    @app.get("/api/overview")
    def run_overview(at: int | None = None) -> OverviewView:
        """Rings per agent with versions, waiting candidates and the sealed rate (note 055)."""
        return overview(projections.current().log, at)

    @app.get("/api/scorecard")
    def run_scorecard(at: int | None = None) -> ScorecardView:
        """Success, cost and the people's share per agent, department and for the environment,
        people's measures counted with and without simulated answers (notes 059 and 062)."""
        now = projections.current()
        return now.scorecard if at is None else scorecard(now.log, at)

    @app.get("/api/requests", tags=["requests"])
    def run_requests(run: RunQuery = None) -> RequestsView:
        """Every request to a person and what became of it (note 061); answering is on only on
        a live control with a decisions token. With `run`, that run's requests, which are
        history and answered nowhere here (note 153 §5)."""
        if run is not None:
            return RequestsView(
                enabled=False, run=None, requests=request_rows(served.named_log(run)[1])
            )
        if requests is not None:
            return requests.requests()
        return RequestsView(
            enabled=False, run=None, requests=request_rows(projections.current().log)
        )

    @app.get("/api/timeline")
    def run_timeline() -> TimelineView:
        """Versions and decisions per owner and layer over time (note 055)."""
        return projections.current().timeline

    @app.get("/api/frontier")
    def run_frontier() -> FrontierView:
        """Tokens per task against verified success, per agent and epoch (note 056)."""
        return projections.current().frontier

    @app.get("/api/layers")
    def run_layers() -> LayerRaceView:
        """Rounds, episodes, hours and accepted gain per layer (note 056)."""
        return projections.current().layers

    @app.get("/api/lab")
    def run_lab() -> LabView:
        """The run's layer experiment scorecard, folded from its log (note 098)."""
        return projections.current().lab

    @app.get("/api/runs")
    def list_runs() -> RunsView:
        """Every run in the data volume as a card, the one changed last first (note 055)."""
        if runs is not None:
            return runs()
        now = projections.current()
        return served_runs(now.head.run.run_id if now.head.run else "replay", now.log)

    @app.get("/api/runs/{run}")
    def one_run(run: str) -> RunDetail:
        """A run's drill-down: its card, episodes, report or claims (note 055); 404 for any
        name that is not a run in the data volume (B055.20)."""
        if run_detail is not None:
            found = run_detail(run)
        else:
            now = projections.current()
            found = served_detail(now.head.run.run_id if now.head.run else "replay", now.log, run)
        if found is None:
            raise HTTPException(status_code=404, detail="no such run in the data volume")
        return found

    @app.get("/api/runs/{run}/verification-map")
    def run_verification_map(run: str) -> VerificationMap:
        """A run's verification map from the record's reports (design note 150 §6), as
        `habitat verification map` or a loop's end wrote it (note 145 §3); 404 for a run
        without one, or a name that is not a run."""
        found = served.verification_map(run)
        if found is None:
            raise HTTPException(status_code=404, detail="no verification map for this run")
        return found

    @app.get("/api/baselines")
    def list_baselines() -> BaselinesView:
        """The workspace's baseline lineages and their conditions, read only (notes 055, 119)."""
        return baselines() if baselines is not None else BaselinesView()

    @app.get("/api/organisation")
    def run_organisation() -> OrganisationView:
        """The workspace's environments, so the page groups by them (note 126 §4); its teams,
        departments and scenarios, so the Workplace draws the constitution (note 143). A
        callable is read on every request, so a scenario's latest outcome stays current."""
        view = organisation() if callable(organisation) else organisation
        found = view if view is not None else OrganisationView()
        asks = asks_of(controls)
        return found.model_copy(update={"asks": {**found.asks, **asks}}) if asks else found

    @app.get("/api/calibration")
    def run_calibration() -> CalibrationReport:
        """Simulated against human-played success per department (note 058)."""
        return projections.current().calibration

    @app.get("/api/recursion")
    def run_recursion() -> RecursionView:
        """Improver configs, what each produced, track records, meta rounds (note 050)."""
        return projections.current().recursion

    @app.get("/api/artefacts/{artefact}")
    def artefact(artefact: str, run: str | None = None) -> ServedArtefact:
        """An artefact's content and parents, only if the run named by `run`, else the followed
        one, registered it (B024.2, B136.1): 404 for a run not in the data volume or an
        artefact that run never registered."""
        registered = projections.current().log if run is None else other_log(run)
        found = next(
            (
                e.payload
                for e in registered
                if isinstance(e.payload, ArtefactRegistered) and e.payload.artefact_id == artefact
            ),
            None,
        )
        if artefacts is None or found is None:
            raise HTTPException(status_code=404, detail="no such artefact in this run")
        try:
            stored = artefacts.get(artefact)
        except ArtefactError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if stored is None:
            raise HTTPException(status_code=404, detail="artefact missing from the store")
        # A registration names its parents; a proposal names the one it was proposed from.
        proposed = tuple(
            e.payload.parent
            for e in registered
            if isinstance(e.payload, CandidateProposed) and e.payload.candidate == artefact
        )
        return ServedArtefact(
            kind=stored.kind,
            level=stored.level,
            content=stored.content,
            parents=tuple(dict.fromkeys((*found.parents, *proposed))),
        )

    if visits is not None:
        _visit_routes(app, visits)

    @app.get("/api/decisions", tags=["decisions"])
    def waiting_decisions() -> WaitingDecisions:
        """Decisions a person may answer here; answering is on only on a live control with a
        decisions token (note 054)."""
        if decisions is None:
            return WaitingDecisions(enabled=False, run=None, waiting=())
        return decisions.waiting()

    if decisions is not None:
        _decision_routes(app, decisions)
    if adoptions is not None:
        _adoption_routes(app, adoptions)
    if adapters is not None:
        _adapter_routes(app, adapters)
    if requests is not None:
        _request_routes(app, requests)

    @app.websocket("/api/stream")
    async def stream(websocket: WebSocket, speed: float = 8.0, from_seq: int = 0) -> None:
        await websocket.accept()
        streamed = projections.current().log
        try:
            for item in schedule(since(streamed, from_seq), speed=min(max(speed, 0.01), MAX_SPEED)):
                await _pause(sleep, item.delay)
                await websocket.send_text(envelope_json(item.envelope))
            await websocket.close()
        except WebSocketDisconnect:
            return

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            from fastapi.openapi.utils import get_openapi

            schema = get_openapi(
                title=app.title, version=app.version, description=app.description, routes=app.routes
            )
            schema["paths"]["/api/stream"] = {
                "get": {
                    "summary": "Stream envelopes over a WebSocket, paced by simulated time / speed",
                    "operationId": "stream",
                    "x-websocket": True,
                    "parameters": [
                        {
                            "name": "speed",
                            "in": "query",
                            "schema": {"type": "number", "default": 8},
                        },
                        {
                            "name": "from_seq",
                            "in": "query",
                            "schema": {"type": "integer", "default": 0},
                        },
                    ],
                    "responses": {
                        "101": {
                            "description": "One Envelope per message",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Envelope"}
                                }
                            },
                        }
                    },
                }
            }
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]

    if web_dir is not None:
        app.mount("/", _ExportedPages(directory=web_dir, html=True), name="web")
    return app


def _visit_routes(app: FastAPI, desk: VisitDesk) -> None:
    """The visit API (note 034): every route but cards and status needs the visit's token."""
    token_header = Header(default=None, alias=VISIT_HEADER)

    @app.get("/api/visits/cards", tags=["visits"])
    async def visit_cards(department: str) -> VisitCards:
        return _answer(await desk.cards(department))

    @app.post("/api/visits", status_code=201, tags=["visits"])
    async def open_visit(request: VisitRequest) -> VisitOpened:
        return _answer(await desk.open(request))

    @app.get("/api/visits/{visit}", tags=["visits"])
    async def visit_status(visit: str) -> VisitStatus:
        return _answer(await desk.status(visit))

    @app.get("/api/visits/{visit}/turns", tags=["visits"])
    async def visit_turns(
        visit: str, after: int = Query(default=0, ge=0), token: str | None = token_header
    ) -> VisitTurns:
        return _answer(await desk.turns(visit, token, after))

    @app.post("/api/visits/{visit}/say", tags=["visits"])
    async def visit_say(visit: str, body: VisitSay, token: str | None = token_header) -> VisitTurns:
        return _answer(await desk.say(visit, token, body.content))

    @app.post("/api/visits/{visit}/end", tags=["visits"])
    async def visit_end(visit: str, token: str | None = token_header) -> VisitStatus:
        return _answer(await desk.end(visit, token))


def _decision_routes(app: FastAPI, desk: DecisionDesk) -> None:
    """The Gate view's approve and decline (note 054): the person's token in a header."""
    token_header = Header(default=None, alias=PERSON_HEADER)

    def refused_or(result: DecisionAnswered | object) -> DecisionAnswered:
        from habitat_control.shell.approvals import Refused as DecisionRefused

        if isinstance(result, DecisionRefused):
            raise HTTPException(status_code=result.status, detail=result.detail)
        assert isinstance(result, DecisionAnswered)
        return result

    @app.post("/api/decisions/{seq}/approve", tags=["decisions"])
    def approve_decision(
        seq: int, body: DecisionAnswer, token: str | None = token_header
    ) -> DecisionAnswered:
        return refused_or(desk.answer(seq, body, token, approve=True))

    @app.post("/api/decisions/{seq}/decline", tags=["decisions"])
    def decline_decision(
        seq: int, body: DecisionAnswer, token: str | None = token_header
    ) -> DecisionAnswered:
        return refused_or(desk.answer(seq, body, token, approve=False))


def _adapter_routes(app: FastAPI, desk: AdapterDesk) -> None:
    """Adapter versions at the person's desk (note 163 §8): listed for the page, approved,
    refused or retired by the decisions token's holder."""
    token_header = Header(default=None, alias=PERSON_HEADER)

    def decided(found: AdapterAnswered | object) -> AdapterAnswered:
        from habitat_control.shell.approvals import Refused as AdapterRefusedAnswer

        if isinstance(found, AdapterRefusedAnswer):
            raise HTTPException(status_code=found.status, detail=found.detail)
        assert isinstance(found, AdapterAnswered)
        return found

    @app.get("/api/adapters", tags=["adapters"])
    def adapters_view() -> AdaptersView:  # pyright: ignore[reportUnusedFunction]
        return desk.view()

    @app.post("/api/adapters/{digest}/approve", tags=["adapters"])
    def approve_adapter(  # pyright: ignore[reportUnusedFunction]
        digest: str, body: AdapterAnswer, token: str | None = token_header
    ) -> AdapterAnswered:
        return decided(desk.answer(digest, body, token, "approved"))

    @app.post("/api/adapters/{digest}/refuse", tags=["adapters"])
    def refuse_adapter(  # pyright: ignore[reportUnusedFunction]
        digest: str, body: AdapterAnswer, token: str | None = token_header
    ) -> AdapterAnswered:
        return decided(desk.answer(digest, body, token, "refused"))

    @app.post("/api/adapters/{digest}/retire", tags=["adapters"])
    def retire_adapter(  # pyright: ignore[reportUnusedFunction]
        digest: str, body: AdapterAnswer, token: str | None = token_header
    ) -> AdapterAnswered:
        return decided(desk.answer(digest, body, token, "retired"))


def _adoption_routes(app: FastAPI, desk: BaselineDesk) -> None:
    """Adopting a baseline version from the page (note 119 and 055 amendments of 21 Oct 2026):
    the person's token in a header, as the Gate's approvals (note 054)."""
    token_header = Header(default=None, alias=PERSON_HEADER)

    @app.post("/api/baselines/{name}/adopt", tags=["baselines"])
    def adopt_baseline(name: str, body: AdoptRequest, token: str | None = token_header) -> Adopted:
        found = desk.adopt(name, body, token)
        if isinstance(found, Adopted):
            return found
        raise HTTPException(status_code=found.status, detail=found.detail)


def _request_routes(app: FastAPI, desk: RequestDesk) -> None:
    """The desk's review control and answers to requests (note 061): the person's token."""
    token_header = Header(default=None, alias=PERSON_HEADER)

    def refused_or(result: object) -> Answered:
        from habitat_control.shell.people import Refused as AnswerRefused

        if isinstance(result, AnswerRefused):
            raise HTTPException(status_code=result.status, detail=result.detail)
        assert isinstance(result, Answered)
        return result

    @app.post("/api/requests/{seq}/answer", tags=["requests"])
    def answer_request(seq: int, body: RequestAnswer, token: str | None = token_header) -> Answered:
        return refused_or(desk.answer(seq, body, token))

    @app.post("/api/reviews", tags=["requests"])
    def review_episode(body: ReviewRequest, token: str | None = token_header) -> Answered:
        return refused_or(desk.review(body, token))


class _ContractDesk:
    """Refuses everything: the visit routes exist in the contract document only."""

    async def cards(self, department: str) -> VisitCards | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)

    async def open(self, request: VisitRequest) -> VisitOpened | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)

    async def status(self, visit: str) -> VisitStatus | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)

    async def turns(self, visit: str, token: str | None, after: int) -> VisitTurns | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)

    async def say(self, visit: str, token: str | None, content: str) -> VisitTurns | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)

    async def end(self, visit: str, token: str | None) -> VisitStatus | Refused:  # noqa: ARG002
        return Refused(detail="not a live floor", status=404)


def _no_adoption(*_: object) -> tuple[Literal["unknown"], str]:
    """The contract document's adoption: the document needs the route, not a workspace."""
    return "unknown", "the contract document adopts nothing"


def contract_document() -> dict[str, Any]:
    """The OpenAPI document the frontend's types are generated from: replay and live routes."""
    from habitat_control.shell.memory import MemoryRuns

    return create_app(
        (),
        web_dir=None,
        visits=_ContractDesk(),
        jobs=lambda: JobsState(jobs=()),
        decisions=DecisionDesk(lambda: None, token="contract", person=Actor(kind="human", id="-")),
        requests=RequestDesk(lambda: None, token="contract", person=Actor(kind="human", id="-")),
        adoptions=BaselineDesk(_no_adoption, token="contract", person=Actor(kind="human", id="-")),
        adapters=AdapterDesk(
            _NoIntake(), MemoryRuns(), token="contract", person=Actor(kind="human", id="-")
        ),
    ).openapi()


class _NoIntake:
    """The contract's intake: no rows, so the adapters' routes are documented."""

    def environment(self) -> str:
        return "-"

    def adapters(self) -> tuple[dict[str, Any], ...]:
        return ()

    def reports(self) -> tuple[dict[str, Any], ...]:
        return ()
