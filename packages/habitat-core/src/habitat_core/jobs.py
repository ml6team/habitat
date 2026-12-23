"""The scheduler: jobs as values, its own hash-chained log, the fold and what runs next
(design note 037, ADR jobs). Pure.

A job is one `habitat` subprocess. The queue is an event log the CLI appends commands to and
the orchestrator appends what happened to; the jobs' state is a fold over it, and choosing
what runs next is a function of that state, the time and each backend's capacity.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, field_validator, model_validator

from .baseline import BASELINE_NAME, condition_account
from .canonical import canonical_json, sha256_hex
from .domain import Value
from .events import GENESIS, Actor
from .experiments import run_name
from .floor_types import ExecutorKind, Regime
from .problems import Problem, Problems
from .workspace import Workspace

INTERRUPTED_PAUSE = timedelta(seconds=10)
# Design note 102: a job that stopped for a person (a layers run interrupted for a defect)
# exits with this code; the orchestrator pauses it instead of retrying, and a person resumes it.
EX_HELD = 76
HELD_REASON = "interrupted for a person: read the run's log, then habitat jobs resume"
BACKOFF_BASE = timedelta(seconds=30)
# Design note 161: a job whose models stayed away exits with this code; the orchestrator
# records it waiting, without a failed attempt, and probes until its models answer.
EX_WAITING = 77
PROBE_FIRST = timedelta(seconds=30)
PROBE_CAP = timedelta(minutes=10)
EXPIRED_REASON = "its models never came back before its deadline"
LIVE_PORTS = range(8090, 8095)

Planner = Literal["rule", "model"]


class TownJob(Value):
    kind: Literal["town"] = "town"
    regime: Regime
    executor: ExecutorKind = "synthetic"
    days: int = Field(default=1, ge=1, le=10)
    seed: int = 0
    run: str
    planner: Planner = "rule"
    rate_scale: float = Field(default=1.0, ge=0, le=10)
    matrix: str | None = None
    floor: str | None = None


class MatrixJob(Value):
    kind: Literal["matrix"] = "matrix"
    tasks: int = Field(default=3, ge=1, le=20)
    k: int = Field(default=2, ge=1, le=8)
    by: Literal["behaviour", "agent"] = "behaviour"
    seed: int = 0


class ArmJob(Value):
    kind: Literal["experiment_arm"] = "experiment_arm"
    experiment: str
    arm: str
    seed: int
    regime: Regime
    planner: Planner = "model"


class LabJob(Value):
    """One seed of a layer experiment (design note 098), optionally inside a campaign whose
    cap it must fit when it starts. Design notes 105 and 106: a comparison's or a model
    frontier's seed too, whose run is named by its `arm`; omitted for a layer experiment, so
    recorded jobs keep their ids."""

    kind: Literal["lab"] = "lab"
    experiment: str
    seed: int = Field(ge=0)
    campaign: str | None = None
    # Design note 123: a configuration frontier's seed too (`cfrontier`).
    arm: Literal["layers", "frontier", "comparison", "cfrontier"] = Field(
        default="layers", exclude_if=lambda value: value == "layers"
    )
    # Design note 144 §6 (B144.18): the experiment's deadline, an ISO 8601 UTC time; omitted
    # when unset, so recorded jobs keep their ids.
    until: str | None = Field(default=None, exclude_if=lambda value: value is None)


def _unset(value: object) -> bool:
    return value is None


class PersonJob(Value):
    """The simulated person answering requests in runs (note 083): a job beside the autopilot,
    so it survives a restart of the stack. It answers from a scripted person's fixture, or as
    the workspace's personas (every one when none is named, note 084); it claims no model slot,
    and holds `person:<runs>` so one person serves a set of runs."""

    kind: Literal["person"] = "person"
    runs: tuple[str, ...] = Field(min_length=1)
    script: str | None = None
    personas: tuple[str, ...] = ()
    interval: float = Field(default=15.0, ge=1, le=3600)

    @model_validator(mode="after")
    def _one_mode(self) -> Self:
        if self.script is not None and self.personas:
            raise ValueError("a person job answers from a script or as personas, not both")
        return self


class MeasureJob(Value):
    """Measuring a baseline condition (design note 119): the items one version of a baseline
    lacks on the job's profile, played under the condition's own budget in the run
    `baseline-<name>-v<n>`. `condition` is the condition's id, which a second request for the
    same condition joins on while this job is queued, running or paused."""

    kind: Literal["measure"] = "measure"
    baseline: str = Field(pattern=BASELINE_NAME)
    version: int = Field(ge=1)
    condition: str
    budget_eur: float = Field(gt=0)


class ServeJob(Value):
    kind: Literal["serve"] = "serve"
    regime: Regime = "fixed"
    run: str
    port: int = Field(default=8090, ge=1024, le=65535)
    host: str = "127.0.0.1"
    speed: float = Field(default=10.0, gt=0)
    rate_scale: float = Field(default=0.25, ge=0, le=10)
    planner: Planner = "model"


# --- Kinds removed by design note 121: read-only -------------------------------------------
# Rounds run only inside experiments. These kinds stay so a scheduler log recorded before
# loads and lists them; nothing can submit them, and the orchestrator cancels a queued one.

REMOVED_REASON = "removed kind (note 121)"


class ImproveJob(Value):
    """A learning round outside an experiment (notes 054 and 072); removed by note 121."""

    kind: Literal[
        "improve_context",
        "improve_lessons",
        "improve_environment",
        "improve_harness",
        "improve_model",
    ]
    agent: str | None = None
    department: str | None = None
    budget: int | None = Field(default=None, ge=1)
    validation_limit: int | None = Field(default=None, ge=1, exclude_if=_unset)


class GateJob(Value):
    """A gate run the autopilot submitted (note 054); removed by note 121."""

    kind: Literal["gate"] = "gate"
    agent: str
    layer: Literal["context", "harness", "model"]
    candidate: str


class AutopilotJob(Value):
    """The autopilot ticking a workspace run (note 073); removed by note 121."""

    kind: Literal["autopilot"] = "autopilot"
    run: str
    signals: tuple[str, ...] = ()
    cadence: str | None = None
    interval: float = Field(default=60.0, ge=5, le=3600)


RemovedSpec = ImproveJob | GateJob | AutopilotJob


JobSpec = Annotated[
    TownJob
    | MatrixJob
    | ArmJob
    | ImproveJob
    | GateJob
    | ServeJob
    | AutopilotJob
    | PersonJob
    | LabJob
    | MeasureJob,
    Field(discriminator="kind"),
]
# What a person can submit: every kind but those note 121 removed.
AnySpec = TownJob | MatrixJob | ArmJob | ServeJob | PersonJob | LabJob | MeasureJob


def removed(spec: object) -> bool:
    """Whether a recorded job is of a kind note 121 removed."""
    return isinstance(spec, ImproveJob | GateJob | AutopilotJob)


TriggerKind = Literal["lessons", "context", "harness", "model", "environment", "gate"]


class JobTrigger(Value):
    """Why the autopilot submitted a job (note 054), on jobs recorded before note 121."""

    kind: TriggerKind
    owner: str
    text: str
    key: str


class Job(Value):
    """A submitted job: what to run, where, with which models, after what."""

    id: str
    spec: JobSpec
    workspace: str
    profile: str
    direct: bool = False
    needs: tuple[str, ...] = ()
    priority: int = 0
    max_attempts: int = Field(default=3, ge=1, le=10)
    claims: tuple[str, ...] = ()
    run: str
    # Added in Phase 9 (note 054): set by the autopilot until note 121 removed it; omitted
    # when unset, so jobs a person submitted keep their hashes in the scheduler's log.
    trigger: JobTrigger | None = Field(default=None, exclude_if=_unset)


# --- Building jobs --------------------------------------------------------------------------


def job_id(spec: object, salt: str) -> str:
    return "job-" + sha256_hex(canonical_json([str(spec), salt]))[:10]


def model_backends(workspace: Workspace, profile: str) -> tuple[str, ...]:
    routes = workspace.models.profiles.get(profile, {})
    return tuple(sorted({route.backend for route in routes.values()}))


def calls_models(spec: AnySpec) -> bool:
    match spec:
        case TownJob(executor=executor, planner=planner, regime=regime):
            return executor == "live" or (planner == "model" and regime == "self_organised")
        case ArmJob(planner=planner, regime=regime):
            return planner == "model" and regime == "self_organised"
        case MatrixJob() | ServeJob() | LabJob() | MeasureJob():
            return True
        case PersonJob():
            # Note 083: a watcher holds no slot; a model person's calls run one at a time.
            return False


def run_of(spec: AnySpec, workspace: Workspace) -> str:
    """The run a job writes, which only one job at a time may hold (B037.3)."""
    match spec:
        case TownJob(run=run) | ServeJob(run=run):
            return run
        case MatrixJob():
            return f"matrix:{workspace.habitat.name}"
        case ArmJob(experiment=experiment, arm=arm, seed=seed):
            return run_name(experiment, arm, seed)
        case PersonJob(runs=runs):
            # Note 083: one simulated person per set of runs; answers append under the log's lock.
            return "person:" + "+".join(sorted(runs))
        case LabJob(experiment=experiment, seed=seed, arm=arm):
            # Design note 098: one quarantined run per seed of a layer experiment; notes 105
            # and 106: a comparison's and a frontier's, named by their arm.
            return f"exp-{experiment}-{arm}-s{seed}"
        case MeasureJob(baseline=baseline, version=version):
            # Design note 119: a condition's episodes are recorded in its version's own run.
            return condition_account(baseline, version)


def make_job(
    spec: AnySpec,
    *,
    workspace: Workspace,
    workspace_path: str,
    profile: str,
    direct: bool,
    salt: str,
    needs: tuple[str, ...] = (),
    priority: int = 0,
    max_attempts: int = 3,
) -> Job:
    return Job(
        id=job_id(spec, salt),
        spec=spec,
        workspace=workspace_path,
        profile=profile,
        direct=direct,
        needs=needs,
        priority=priority,
        max_attempts=max_attempts,
        claims=model_backends(workspace, profile) if calls_models(spec) else (),
        run=run_of(spec, workspace),
    )


def expand_allocation(
    name: str,
    arms: Mapping[str, Regime],
    seeds: tuple[int, ...],
    matrix: MatrixJob,
    *,
    workspace: Workspace,
    workspace_path: str,
    profile: str,
    direct: bool,
    planner: Planner,
    salt: str,
) -> tuple[Job, ...]:
    """One matrix job, then one arm job per arm and seed that needs it (B037.8)."""

    def job(spec: MatrixJob | ArmJob, needs: tuple[str, ...] = (), priority: int = 0) -> Job:
        return make_job(
            spec,
            workspace=workspace,
            workspace_path=workspace_path,
            profile=profile,
            direct=direct,
            salt=salt,
            needs=needs,
            priority=priority,
        )

    first = job(matrix, priority=1)
    return (
        first,
        *(
            job(
                ArmJob(experiment=name, arm=arm, seed=seed, regime=regime, planner=planner),
                needs=(first.id,),
            )
            for arm, regime in arms.items()
            for seed in seeds
        ),
    )


def argv(job: Job) -> tuple[str, ...]:
    """The `habitat` command line that runs a job; a removed kind has none (note 121)."""
    base = (
        "--workspace",
        job.workspace,
        "--profile",
        job.profile,
        *(("--direct",) if job.direct else ()),
    )
    match job.spec:
        case TownJob() as s:
            extra = (
                *(("--matrix", s.matrix) if s.matrix else ()),
                *(("--floor", s.floor) if s.floor else ()),
            )
            return ("town", "run", *base, "--regime", s.regime, "--executor", s.executor,
                    "--days", str(s.days), "--seed", str(s.seed), "--run", s.run,
                    "--planner", s.planner, "--rate-scale", str(s.rate_scale), *extra)  # fmt: skip
        case MatrixJob() as s:
            return ("town", "matrix", *base, "--tasks", str(s.tasks), "--k", str(s.k),
                    "--by", s.by, "--seed", str(s.seed))  # fmt: skip
        case ArmJob() as s:
            return ("experiment", s.experiment, *base, "--arm", s.arm, "--seed", str(s.seed),
                    "--planner", s.planner)  # fmt: skip
        case ServeJob() as s:
            return ("town", "serve", *base, "--regime", s.regime, "--run", s.run,
                    "--port", str(s.port), "--host", s.host, "--speed", str(s.speed),
                    "--rate-scale", str(s.rate_scale), "--planner", s.planner)  # fmt: skip
        case LabJob() as s:
            return ("experiment", s.experiment, *base, "--seed", str(s.seed),
                    *(("--campaign", s.campaign) if s.campaign else ()),
                    *(("--until", s.until) if s.until else ()))  # fmt: skip
        case MeasureJob() as s:
            # Note 119: the job's process measures in the foreground what it was asked to.
            return ("baseline", "measure", s.baseline, *base, "--version", str(s.version),
                    "--budget", f"{s.budget_eur:g}", "--terminal")  # fmt: skip
        case PersonJob() as s:
            return ("person", "serve", *base,
                    *(part for run in s.runs for part in ("--run", run)),
                    *(("--scripted", s.script) if s.script else ()),
                    *(part for name in s.personas for part in ("--persona", name)),
                    "--interval", f"{s.interval:g}")  # fmt: skip
        case ImproveJob() | GateJob() | AutopilotJob():
            raise ValueError(f"{job.id}: {REMOVED_REASON}")


def capacity_of(workspace: Workspace) -> dict[str, int]:
    return {name: backend.slots for name, backend in workspace.models.backends.items()}


# --- The scheduler's log -------------------------------------------------------------------


class _Frozen(Value):
    pass


class JobSubmitted(_Frozen):
    type: Literal["JobSubmitted"] = "JobSubmitted"
    job: Job


class JobStarted(_Frozen):
    type: Literal["JobStarted"] = "JobStarted"
    job: str
    attempt: int = Field(ge=1)
    pid: int
    orchestrator: str


class JobCheckpointed(_Frozen):
    type: Literal["JobCheckpointed"] = "JobCheckpointed"
    job: str
    run: str
    seq: int
    head: str


JobOutcome = Literal["succeeded", "failed", "paused", "interrupted", "cancelled"]


class JobFinished(_Frozen):
    type: Literal["JobFinished"] = "JobFinished"
    job: str
    attempt: int = Field(ge=1)
    outcome: JobOutcome
    exit_code: int | None = None
    reason: str = ""


class JobWaiting(_Frozen):
    """Design note 161: an attempt ended because the job's models stayed away. `reason` is
    what the job said; `seq` the head of its run's log then, when the store could read it."""

    type: Literal["JobWaiting"] = "JobWaiting"
    job: str
    attempt: int = Field(ge=1)
    reason: str
    exit_code: int | None = None
    seq: int | None = None


class ModelsProbed(_Frozen):
    """Design note 161: the orchestrator's probe for a waiting job, and what it found."""

    type: Literal["ModelsProbed"] = "ModelsProbed"
    job: str
    answered: bool
    detail: str = ""


class JobWaitExpired(_Frozen):
    """Design note 161: a waiting job's deadline passed before its models answered."""

    type: Literal["JobWaitExpired"] = "JobWaitExpired"
    job: str
    reason: str


class PauseRequested(_Frozen):
    type: Literal["PauseRequested"] = "PauseRequested"
    job: str


class ResumeRequested(_Frozen):
    type: Literal["ResumeRequested"] = "ResumeRequested"
    job: str


class CancelRequested(_Frozen):
    type: Literal["CancelRequested"] = "CancelRequested"
    job: str


JobPayload = Annotated[
    JobSubmitted
    | JobStarted
    | JobCheckpointed
    | JobFinished
    | JobWaiting
    | ModelsProbed
    | JobWaitExpired
    | PauseRequested
    | ResumeRequested
    | CancelRequested,
    Field(discriminator="type"),
]


class JobEnvelope(_Frozen):
    seq: int = Field(ge=0)
    at: AwareDatetime
    actor: Actor
    payload: JobPayload
    prev: str
    hash: str

    @field_validator("at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


JobLog = tuple[JobEnvelope, ...]


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def job_hash(seq: int, at: datetime, actor: Actor, payload: JobPayload, prev: str) -> str:
    body = {
        "seq": seq,
        "at": _iso(at),
        "actor": actor.model_dump(mode="json"),
        "payload": payload.model_dump(mode="json"),
        "prev": prev,
    }
    return sha256_hex(canonical_json(body))


def append_job(log: JobLog, *, at: datetime, actor: Actor, payload: JobPayload) -> JobLog:
    seq = len(log)
    prev = log[-1].hash if log else GENESIS
    stamp = at.astimezone(UTC)
    envelope = JobEnvelope(
        seq=seq, at=stamp, actor=actor, payload=payload, prev=prev,
        hash=job_hash(seq, stamp, actor, payload, prev),
    )  # fmt: skip
    return (*log, envelope)


def job_envelope_json(envelope: JobEnvelope) -> str:
    data = envelope.model_dump(mode="json")
    data["at"] = _iso(envelope.at)
    return canonical_json(data)


def check_jobs(log: JobLog) -> Problems:
    """Chain breaks, and events about jobs never submitted."""
    problems: list[Problem] = []
    prev = GENESIS
    known: set[str] = set()
    for expected, envelope in enumerate(log):
        if envelope.seq != expected or envelope.prev != prev:
            problems.append(
                Problem(code="chain_broken", message="the chain breaks", seq=envelope.seq)
            )
        if (
            job_hash(envelope.seq, envelope.at, envelope.actor, envelope.payload, envelope.prev)
            != envelope.hash
        ):
            problems.append(
                Problem(
                    code="hash_mismatch",
                    message="content does not match its hash",
                    seq=envelope.seq,
                )
            )
        match envelope.payload:
            case JobSubmitted(job=job):
                if job.id in known:
                    problems.append(
                        Problem(
                            code="duplicate_job",
                            message=f"{job.id} submitted twice",
                            seq=envelope.seq,
                        )
                    )
                known.add(job.id)
            case _:
                job_ref = envelope.payload.job
                if job_ref not in known:
                    problems.append(
                        Problem(
                            code="unknown_job",
                            message=f"{job_ref} was never submitted",
                            seq=envelope.seq,
                        )
                    )
        prev = envelope.hash
    return tuple(problems)


# --- The jobs' state ------------------------------------------------------------------------

JobStatus = Literal[
    "queued", "running", "paused", "succeeded", "failed", "cancelled", "blocked", "waiting"
]


class JobView(Value):
    job: Job
    status: JobStatus
    attempts: int = 0
    interruptions: int = 0
    attempt: int = 0
    pid: int | None = None
    orchestrator: str | None = None
    submitted: AwareDatetime
    started: AwareDatetime | None = None
    finished: AwareDatetime | None = None
    not_before: AwareDatetime | None = None
    exit_code: int | None = None
    reason: str = ""
    checkpoint: int | None = None
    pause_requested: bool = False
    cancel_requested: bool = False
    # Interrupted while it ran: it keeps its claims during its wait and goes first (B037.12).
    resuming: bool = False
    # Design note 161: the attempts that ended waiting for the job's models; the probes that
    # set the interval to the next one, and what the last found; since when it waits.
    waits: int = 0
    probes: int = 0
    probed: str = ""
    waiting_since: AwareDatetime | None = None

    @model_validator(mode="after")
    def _attempts(self) -> Self:
        if self.attempts > self.job.max_attempts:
            raise ValueError("more failed attempts than allowed")
        return self


class JobsState(Value):
    jobs: tuple[JobView, ...]

    def get(self, job: str) -> JobView | None:
        return next((v for v in self.jobs if v.job.id == job), None)


def backoff(attempts: int) -> timedelta:
    """30 seconds after the first failure, then four times longer each time."""
    return BACKOFF_BASE * (4 ** max(0, attempts - 1))


def probe_interval(probes: int) -> timedelta:
    """Design note 161 (B161.5): 30 seconds to the first probe, doubled by every probe since,
    ten minutes at most."""
    return min(PROBE_FIRST * (2 ** min(max(0, probes), 16)), PROBE_CAP)


def job_deadline(job: Job) -> datetime | None:
    """A job's deadline (a layer experiment's `until`, an ISO 8601 time, naive: UTC); none
    for a job without one."""
    until = job.spec.until if isinstance(job.spec, LabJob) else None
    if until is None:
        return None
    found = datetime.fromisoformat(until)
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def expired_reason(view: JobView) -> str:
    """B161.3: what a wait the deadline ended says: the deadline, then the wait's reason."""
    until = view.job.spec.until if isinstance(view.job.spec, LabJob) else None
    return f"{EXPIRED_REASON} {until}: {view.reason}"


def waiting_text(view: JobView) -> str:
    """B161.15: since when a job waits for its models, its probes and the next one; empty
    for a job that is not waiting."""
    if view.status != "waiting" or view.waiting_since is None:
        return ""
    probes = (
        "no probe yet"
        if not view.probes
        else f"{view.probes} probe{'s' if view.probes != 1 else ''}"
        + (f", the last: {view.probed}" if view.probed else "")
    )
    due = "" if view.not_before is None else f"; next probe {view.not_before:%H:%M:%S} UTC"
    return f"waiting for its models since {view.waiting_since:%Y-%m-%d %H:%M} UTC; {probes}{due}"


def _waiting(view: JobView, wait: JobWaiting, at: datetime) -> JobView:
    """Design note 161: an attempt that ended waiting counts no failed attempt and no
    interruption; a cancel or a pause asked while it ran wins (B161.6). The interval to the
    next probe starts again only when the attempt ran for the longest interval or more
    (B161.13): an attempt that only met the same outage is shorter, and what it appends to
    its run's log (the starts of the replays it tried) proves nothing."""
    base = {"finished": at, "exit_code": wait.exit_code, "reason": wait.reason, "pid": None,
            "pause_requested": False, "resuming": False}  # fmt: skip
    if view.cancel_requested:
        return view.model_copy(update={**base, "status": "cancelled"})
    if view.pause_requested:
        return view.model_copy(update={**base, "status": "paused"})
    worked = view.started is not None and at - view.started >= PROBE_CAP
    probes = 0 if worked or not view.waits else view.probes
    return view.model_copy(
        update={
            **base,
            "status": "waiting",
            "waits": view.waits + 1,
            "probes": probes,
            "probed": "",
            "waiting_since": at,
            "not_before": at + probe_interval(probes),
        }
    )


def _probed(view: JobView, probe: ModelsProbed, at: datetime) -> JobView:
    """B161.5, B161.12: a probe that answers queues the job first; one that fails doubles
    the interval. A job that no longer waits is left as it is."""
    if view.status != "waiting":
        return view
    probes = view.probes + 1
    if probe.answered:
        return view.model_copy(
            update={
                "status": "queued",
                "probes": probes,
                "probed": probe.detail or "its models answer",
                "not_before": None,
                "resuming": True,
            }
        )
    return view.model_copy(
        update={
            "probes": probes,
            "probed": probe.detail,
            "not_before": at + probe_interval(probes),
        }
    )


def _finished(view: JobView, done: JobFinished, at: datetime) -> JobView:
    base = {"finished": at, "exit_code": done.exit_code, "reason": done.reason, "pid": None,
            "pause_requested": False, "resuming": False}  # fmt: skip
    match done.outcome:
        case "succeeded":
            return view.model_copy(update={**base, "status": "succeeded"})
        case "cancelled":
            return view.model_copy(
                update={**base, "status": "cancelled", "cancel_requested": False}
            )
        case "paused":
            return view.model_copy(update={**base, "status": "paused"})
        case "interrupted":
            if view.cancel_requested:
                return view.model_copy(update={**base, "status": "cancelled"})
            if view.pause_requested:
                # Note 083 (B083.14): an orchestrator that stopped before it reaped the pause
                # records the job interrupted; the pause still holds.
                return view.model_copy(update={**base, "status": "paused"})
            return view.model_copy(
                update={
                    **base,
                    "status": "queued",
                    "interruptions": view.interruptions + 1,
                    "not_before": at + INTERRUPTED_PAUSE,
                    "resuming": True,
                }
            )
        case "failed":
            attempts = view.attempts + 1
            if attempts >= view.job.max_attempts:
                return view.model_copy(update={**base, "status": "failed", "attempts": attempts})
            return view.model_copy(
                update={
                    **base,
                    "status": "queued",
                    "attempts": attempts,
                    "not_before": at + backoff(attempts),
                }
            )


def _apply(views: dict[str, JobView], envelope: JobEnvelope) -> None:
    at = envelope.at
    match envelope.payload:
        case JobSubmitted(job=job):
            views[job.id] = JobView(job=job, status="queued", submitted=at)
        case JobStarted(job=job, attempt=attempt, pid=pid, orchestrator=orchestrator):
            views[job] = views[job].model_copy(
                update={
                    "status": "running",
                    "attempt": attempt,
                    "pid": pid,
                    "orchestrator": orchestrator,
                    "started": at,
                    "not_before": None,
                    "resuming": False,
                }
            )
        case JobCheckpointed(job=job, seq=seq):
            views[job] = views[job].model_copy(update={"checkpoint": seq})
        case JobFinished() as done:
            views[done.job] = _finished(views[done.job], done, at)
        case JobWaiting() as wait:
            views[wait.job] = _waiting(views[wait.job], wait, at)
        case ModelsProbed() as probe:
            views[probe.job] = _probed(views[probe.job], probe, at)
        case JobWaitExpired(job=job, reason=reason):
            if views[job].status == "waiting":
                views[job] = views[job].model_copy(
                    update={
                        "status": "failed",
                        "reason": reason,
                        "finished": at,
                        "not_before": None,
                    }
                )
        case PauseRequested(job=job):
            view = views[job]
            if view.status in ("queued", "waiting"):
                views[job] = view.model_copy(update={"status": "paused", "resuming": False})
            elif view.status == "running":
                views[job] = view.model_copy(update={"pause_requested": True})
        case ResumeRequested(job=job):
            if views[job].status == "paused":
                views[job] = views[job].model_copy(update={"status": "queued", "not_before": None})
            elif views[job].status == "waiting":
                # B161.14: a person's resume ends the wait at once, without a probe.
                views[job] = views[job].model_copy(
                    update={"status": "queued", "not_before": None, "resuming": True}
                )
        case CancelRequested(job=job):
            view = views[job]
            if view.status in ("queued", "paused", "blocked", "waiting"):
                views[job] = view.model_copy(update={"status": "cancelled"})
            elif view.status == "running":
                views[job] = view.model_copy(update={"cancel_requested": True})


def _blocked(views: dict[str, JobView]) -> None:
    """A queued job whose need failed, was cancelled or is blocked is blocked, transitively."""
    changed = True
    while changed:
        changed = False
        for key, view in views.items():
            if view.status not in ("queued", "paused"):
                continue
            needs = (views.get(n) for n in view.job.needs)
            if any(n is None or n.status in ("failed", "cancelled", "blocked") for n in needs):
                views[key] = view.model_copy(update={"status": "blocked"})
                changed = True


def fold_jobs(log: Iterable[JobEnvelope]) -> JobsState:
    views: dict[str, JobView] = {}
    for envelope in log:
        _apply(views, envelope)
    _blocked(views)
    return JobsState(jobs=tuple(views.values()))


def runnable(state: JobsState, now: datetime, capacity: Mapping[str, int]) -> tuple[str, ...]:
    """The jobs to start now, in order (B037.1 to B037.4, B037.12)."""
    succeeded = {v.job.id for v in state.jobs if v.status == "succeeded"}
    waiting = [
        v
        for v in state.jobs
        if v.status == "queued" and v.resuming and v.not_before is not None and v.not_before > now
    ]
    # Design note 161 (B161.4): a job waiting for its models holds its run and its slots.
    holding = [v for v in state.jobs if v.status in ("running", "waiting")] + waiting
    used: dict[str, int] = {}
    for view in holding:
        for backend in view.job.claims:
            used[backend] = used.get(backend, 0) + 1
    busy = {v.job.run for v in holding}
    order = {v.job.id: i for i, v in enumerate(state.jobs)}
    candidates = sorted(
        (
            v
            for v in state.jobs
            if v.status == "queued"
            and not removed(v.job.spec)
            and (v.not_before is None or v.not_before <= now)
            and all(n in succeeded for n in v.job.needs)
        ),
        key=lambda v: (-v.job.priority, not v.resuming, order[v.job.id]),
    )
    chosen: list[str] = []
    for view in candidates:
        if view.job.run in busy:
            continue
        if any(used.get(b, 0) + 1 > capacity.get(b, 1) for b in view.job.claims):
            continue
        chosen.append(view.job.id)
        busy.add(view.job.run)
        for backend in view.job.claims:
            used[backend] = used.get(backend, 0) + 1
    return tuple(chosen)


def retired(state: JobsState) -> tuple[JobView, ...]:
    """Jobs of a kind note 121 removed that could still start: the orchestrator cancels them
    with `REMOVED_REASON` (B121.2). A finished one keeps its recorded status."""
    return tuple(
        v
        for v in state.jobs
        if removed(v.job.spec) and v.status in ("queued", "paused", "running", "blocked", "waiting")
    )
