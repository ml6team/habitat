"""One episode across the apps, recorded in the run's log (design note 016).

Every check that can fail without a model runs before a session opens: the plan, the
sealed set, and every model endpoint. The opening events are written before the episode
runs and the closing events after, so a crash leaves a visibly open episode.
"""

import contextlib
import json
import sys
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.domain import ModelEndpoint, ToolSpec, Turn
from habitat_core.environment import ENVIRONMENT_KIND, EnvVariant, variant_content
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    Termination,
    Usage,
    budget_record,
    budget_summary,
    transient_record,
    transient_summary,
)
from habitat_core.events import (
    Actor,
    CustomerSurveyed,
    Envelope,
    EpisodeStarted,
    JudgeHost,
    LocatedFailure,
    Payload,
    VerifierTouchAttempted,
)
from habitat_core.gateway import LAB_RUNNER_FAMILIES, target_name, tool_key_name
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.judging import JudgeScore, judge_view, scored_event
from habitat_core.learning import summed_usage
from habitat_core.meter import Admission, role_family
from habitat_core.plugins import Plugin
from habitat_core.prices import (
    TOKENS_PRICED_AS_HOSTED,
    episode_cost,
    equivalent_price,
    priced_as_hosted,
    usage_price,
)
from habitat_core.problems import Problem
from habitat_core.record import SEALED_SPLIT
from habitat_core.registry import Registry as RegistryState
from habitat_core.registry import active_artefact, registry
from habitat_core.reward import RewardPolicy, record_handed_off
from habitat_core.splits import LOCK_FILE, SplitLock, split_of
from habitat_core.survey import Survey, surveyable
from habitat_core.trace_record import root_span
from habitat_core.traces import (
    EpisodeTrace,
    episode_trace,
    headers_of,
    metered_endpoint,
    traced_endpoint,
)
from habitat_core.triage import Process
from habitat_core.workspace import AgentManifest, PricesManifest, Team, Workspace
from pydantic import BaseModel, ConfigDict, Field

from habitat_control.core.endpoints import Transport, endpoint
from habitat_control.core.environment import variant_registration
from habitat_control.core.episode import (
    HUMAN,
    EpisodePlan,
    closing_payloads,
    opening_payloads,
    plan_episode,
    run_started,
)
from habitat_control.core.registry import (
    fit_problems,
    profile_fit_problems,
    profile_registration,
    registration,
    seed_context,
    seed_harness,
    seed_promotion,
    seed_promotion_of,
)
from habitat_control.ports import (
    ArchiveStore,
    ArtefactStore,
    EventStore,
    RecordUnavailable,
    Stores,
)
from habitat_control.shell.artefacts import (
    get_context,
    get_profile,
    put_context,
    put_profile,
)
from habitat_control.shell.meter import RunMeter, episode_tag
from habitat_control.shell.people import load_routing, raise_due
from habitat_control.shell.services import Registry
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import (
    mark_running,
    on_postgres,
    run_archives,
    run_log,
    stores_at,
)
from habitat_control.shell.survey import read_survey, survey_episode

if TYPE_CHECKING:
    # Design note 079: the judges module imports this one.
    from habitat_control.shell.judges import Judges

SYSTEM = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="habitat-grader")
EPISODE_TIMEOUT = httpx.Timeout(connect=10, read=3600, write=60, pool=10)
# Design note 069: episodes run in parallel threads (a gate's pool, the job API's workers).
# Registering an artefact or opening a run reads the log and then appends to it; this lock
# makes each such read-and-append one step, so concurrent first episodes register once.
REGISTERING = threading.RLock()


class EpisodeError(Exception):
    pass


class CandidateRefusedError(EpisodeError):
    """The candidate an episode was asked to run breaks its schema, the envelope or a profile
    check, before any session opens (design note 102): the candidate's own fault."""


class TransientError(EpisodeError):
    """A failure of the infrastructure, not of the agent: retried, never graded (note 036)."""


class ModelsAwayError(TransientError):
    """Design note 161: the transient failure is a model route's: the customer's model stayed
    throttled or unreachable, or the rollout could not reach its models. A job stopped by it
    waits for its models instead of using up an attempt. Never a spent budget (note 103)."""


class MeterRefusedError(EpisodeError):
    """The run's meter did not admit the episode (design note 103): the cap cannot hold its
    estimate, the stream is losing records, or an untagged call was answered. No session was
    opened; it is neither retried nor graded."""

    def __init__(self, admission: Admission) -> None:
        super().__init__(admission.text)
        self.admission = admission


class EpisodeAbortedError(EpisodeError):
    """Design note 138 §2 (B138.6): control closed the episode's session because its panel
    stopped; the episode is never graded, counted or retried."""


class BudgetSpentError(EpisodeError):
    """A model call of the episode met a key past its gateway budget (design note 103 §6):
    neither transient nor graded. `role` names the key's role when it is known."""

    def __init__(self, text: str, role: str | None = None) -> None:
        super().__init__(text)
        self.role = role


TRANSIENT_STATUS = frozenset({502, 503, 504})


class SessionOpened(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    session_id: str
    department: str
    policy: str
    tools: tuple[ToolSpec, ...]
    transcript: tuple[Turn, ...]
    ended: bool
    # Design note 044: the department's processes, passed on to the rollout.
    processes: tuple[Process, ...] = ()
    # Design note 133: in a team session, the agent seated now.
    agent: str | None = None
    termination: Termination | None = None


class HarnessInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str
    modules: dict[str, str]
    # Design note 040 (D2): the harness's default profile, the harness layer's seed. A rollout
    # from before Phase 5 serves none; its behaviour is the settings' defaults.
    profile: HarnessSettings | None = None
    # Design note 107: the optional modules' default instructions (planner, verifier), which a
    # context round fills into a parent that lacks them; a rollout from before L2 serves none.
    optional: dict[str, str] = Field(default_factory=dict[str, str])


class BaselineResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    baseline: str
    outcome: str


@dataclass(frozen=True, slots=True)
class Settings:
    root: Path
    workspace: Workspace
    profile: str
    transport: Transport
    gateway_url: str | None
    keys: Mapping[str, str]
    environ: Mapping[str, str]
    data_dir: Path
    gateway_mcp_url: str | None = None
    # Design note 079: the judge host for train and validation episodes; none judges nothing.
    judges: "Judges | None" = None
    # Design note 071: the clock an episode's wall-clock seconds are read from; tests fix it,
    # because the gate's time rule (note 059) would otherwise compare scheduling noise.
    clock: Callable[[], float] = time.monotonic
    # Design note 103: the meter of the run whose episodes control admits before they start;
    # none admits every episode (every call is still tagged).
    meter: RunMeter | None = None
    # Design note 133: departments whose teams play every episode run under these settings
    # (a layer experiment's `team`); empty: each department's agent plays alone.
    teams: frozenset[str] = frozenset()
    # Design note 142: the lab runner model every learner and the designer call (a layer
    # experiment's `lab_runner`); none: the profile's own `reflect.*` and `design.*` routes.
    lab_runner: str | None = None
    # Design note 145 (B145.1): what the run's meter counts on a profile whose models carry no
    # price (a comparison's `cost_axis`): `tokens_priced_as_hosted` meters each local model's
    # tokens at its hosted equivalent's price. None: the price table as it is. An episode's own
    # cost never changes with it (B071.4).
    cost_axis: str | None = None
    # Design note 150 §8: the record's stores. None: the store `HABITAT_STORE` names at the
    # data directory (`stores_of`); a test passes its own.
    record: Stores | None = None


def meter_prices(settings: Settings) -> PricesManifest | None:
    """The price table the run's meter prices its records with: on the cost axis
    `tokens_priced_as_hosted`, with every local model priced as its hosted equivalent (B145.1)."""
    prices = settings.workspace.prices
    if prices is None or settings.cost_axis != TOKENS_PRICED_AS_HOSTED:
        return prices
    return priced_as_hosted(prices)


def meter_price(settings: Settings, usage: Usage) -> float | None:
    """What the run's meter counts for one role's tokens: their price under the profile, or on
    the cost axis `tokens_priced_as_hosted` a local model's tokens at its hosted equivalent's
    (B145.1); none without either, never zero."""
    if settings.cost_axis == TOKENS_PRICED_AS_HOSTED:
        return equivalent_price(settings.workspace, settings.profile, usage)
    return usage_price(settings.workspace, settings.profile, usage)


@dataclass(frozen=True, slots=True)
class Finished:
    run: str
    episode_id: str
    plan: EpisodePlan
    record: EpisodeRecord
    report: GradeReport
    summary: EpisodeSummary | None
    baselines: tuple[BaselineResult, ...]
    trajectory: str
    governed: bool
    split: str = "free_play"
    context: str | None = None
    harness: str | None = None
    # Design notes 079 and 082: the judges' verdicts (none and no host when judges are off),
    # the policy the session opened with, the episode's wall-clock seconds, and whether gold
    # warranted a handoff, when the grader reports it.
    judged: tuple[JudgeScore, ...] = ()
    judge_host: JudgeHost | None = None
    policy: str = ""
    seconds: float | None = None
    handoff_warranted: bool | None = None
    cost_usd: float | None = None


def stores_of(settings: Settings) -> Stores:
    """The record's stores of the settings (design note 150 §8): their own (a test's), else
    the store `HABITAT_STORE` names at their data directory (`shell.stores`). A database that
    cannot be reached, or whose schema version is not the one expected, refuses the episode
    with the reason (B150.7); nothing is played or written in its place."""
    if settings.record is not None:
        return settings.record
    try:
        return stores_at(settings.data_dir, settings.environ)
    except StoreError as error:
        which = "the Postgres store" if on_postgres(settings.environ) else "the store"
        raise EpisodeError(f"{which} refused: {error}") from error


def _stores_of_dir(settings: Settings, data_dir: Path) -> Stores:
    if settings.record is not None or data_dir == settings.data_dir:
        return stores_of(settings)
    try:
        return stores_at(data_dir, settings.environ)
    except StoreError as error:
        raise EpisodeError(f"the store refused: {error}") from error


def event_store(settings: Settings, run_id: str) -> EventStore:
    """The run's log, in whichever store holds the record."""
    return run_log(stores_of(settings), run_id)


def artefact_store(settings: Settings) -> ArtefactStore:
    """The artefacts, in whichever store holds the record."""
    return stores_of(settings).artefacts


def archive_store(settings: Settings, run_id: str) -> ArchiveStore:
    """Where the run's episodes' archives are written and read (`shell.stores.run_archives`)."""
    return run_archives(stores_of(settings), run_id)


def run_dir_archives(settings: Settings, run_dir: Path) -> ArchiveStore:
    """The archives of the run at `run_dir`, an address `<data>/<run>`."""
    return run_archives(_stores_of_dir(settings, run_dir.parent), run_dir.name)


_warned: set[str] = set()


def _unavailable(what: str, error: Exception) -> None:
    """B150.25: the trace record cannot be reached now; the episode is recorded without it.
    Said once per kind of write, on standard error."""
    if what not in _warned:
        _warned.add(what)
        print(f"the record is unavailable ({what}): {error}", file=sys.stderr)


def record_root_span(
    settings: Settings,
    trace: EpisodeTrace | None,
    plan: EpisodePlan,
    started: datetime | None,
    ended: datetime,
) -> None:
    """Design note 150 §4 (B150.21): when an open episode ends, control writes its root span
    to the trace record: the computed ids, no parent, start and end from the episode's events.
    Nothing is written for an episode without a trace (a sealed one, B150.12), or on a store
    that keeps no trace record (the file store)."""
    if trace is None or started is None:
        return
    stores = stores_of(settings)
    if not stores.recorded:
        return
    span = root_span(
        run=trace.run, case=trace.case, episode=trace.episode, agent=plan.agent,
        department=plan.department, started=started, ended=ended,
    )  # fmt: skip
    try:
        stores.traces.write((span,))
    except RecordUnavailable as error:
        _unavailable("an episode's root span", error)


def department_title(settings: Settings, department: str) -> str | None:
    """The department's title in the workspace: what a case's step is called (note 150 §9)."""
    found = next((d for d in settings.workspace.org.departments if d.id == department), None)
    return (found.title or found.name) if found is not None else None


def ensure_run(settings: Settings, run_id: str, seed: int = 0) -> EventStore:
    """The run's event store, with `RunStarted` recorded if the run is new, and this process
    marked as its writer (note 128 §2): its writer file on the file store, its lease on the
    others (`shell.stores.mark_running`)."""
    store = event_store(settings, run_id)
    with REGISTERING:
        if not store.read():
            store.append(
                run_started(settings.workspace, run_id, settings.profile, seed),
                SYSTEM,
                datetime.now(UTC),
            )
    mark_running(stores_of(settings), run_id)
    return store


def manifest(settings: Settings, agent: str) -> AgentManifest:
    found = next((a for a in settings.workspace.agents if a.id == agent), None)
    if found is None:
        raise EpisodeError(f"no agent {agent!r} in the workspace")
    return found


def harness_info(client: httpx.Client, registry: Registry, harness: str) -> HarnessInfo:
    url = f"{registry.services['rollout'].url}/harness/{harness}"
    return HarnessInfo.model_validate(_check(client.get(url), "describing the harness").json())


def harness_defaults(client: httpx.Client, registry: Registry, harness: str) -> dict[str, str]:
    return harness_info(client, registry, harness).modules


def harness_optional(client: httpx.Client, registry: Registry, harness: str) -> dict[str, str]:
    """The optional modules' default instructions (design note 107 §7)."""
    return harness_info(client, registry, harness).optional


def store_context(
    settings: Settings,
    store: EventStore,
    context: AgentContext,
    parents: tuple[str, ...] = (),
) -> str:
    """Put the context in the artefact store and register it in the run, once (note 020)."""
    found = put_context(artefact_store(settings), context)
    with REGISTERING:
        event = registration(store.read(), context, parents)
        if event is not None:
            store.append(event, SYSTEM, datetime.now(UTC))
    return found


def resolve_context(
    settings: Settings,
    registry: Registry,
    store: EventStore,
    agent: str,
    client: httpx.Client,
    override: AgentContext | None = None,
) -> AgentContext | None:
    """The context the agent runs with: `override`, or its active one; the first time, the
    harness's defaults are registered and promoted as the seed (B020.9). None for a person."""
    if agent == HUMAN:
        return None
    found = manifest(settings, agent)
    if override is not None:
        misfit = fit_problems(override, found)
        if misfit:
            raise CandidateRefusedError("; ".join(misfit))
        store_context(settings, store, override)
        return override
    current = active_artefact(registry_of(store), agent, "context")
    if current is not None:
        return get_context(artefact_store(settings), current)
    seed = seed_context(found, harness_defaults(client, registry, found.harness))
    if isinstance(seed, Problem):
        raise EpisodeError(seed.render())
    with REGISTERING:
        current = active_artefact(registry_of(store), agent, "context")
        if current is not None:  # another episode seeded it meanwhile (note 069)
            return get_context(artefact_store(settings), current)
        store_context(settings, store, seed)
        store.append(seed_promotion(agent, seed), SYSTEM, datetime.now(UTC))
    return seed


def store_profile(
    settings: Settings,
    store: EventStore,
    profile: HarnessProfile,
    parents: tuple[str, ...] = (),
) -> str:
    """Put the profile in the artefact store and register it in the run, once (note 040)."""
    found = put_profile(artefact_store(settings), profile)
    with REGISTERING:
        event = profile_registration(store.read(), profile, parents)
        if event is not None:
            store.append(event, SYSTEM, datetime.now(UTC))
    return found


def resolve_harness(
    settings: Settings,
    registry: Registry,
    store: EventStore,
    agent: str,
    client: httpx.Client,
    override: HarnessProfile | None = None,
) -> HarnessProfile | None:
    """The profile the agent runs with: `override`, or its active one; the first time, the
    harness's default profile is registered and promoted as the seed (B040.6). None for a
    person in the agent's seat."""
    if agent == HUMAN:
        return None
    found = manifest(settings, agent)
    if override is not None:
        misfit = profile_fit_problems(override, found)
        if misfit:
            raise CandidateRefusedError("; ".join(misfit))
        store_profile(settings, store, override)
        return override
    current = active_artefact(registry_of(store), agent, "harness")
    if current is not None:
        return get_profile(artefact_store(settings), current)
    defaults = harness_info(client, registry, found.harness).profile or HarnessSettings()
    seed = seed_harness(found, defaults)
    with REGISTERING:
        current = active_artefact(registry_of(store), agent, "harness")
        if current is not None:  # another episode seeded it meanwhile (note 069)
            return get_profile(artefact_store(settings), current)
        store_profile(settings, store, seed)
        store.append(
            seed_promotion_of(agent, "harness", profile_id(seed)), SYSTEM, datetime.now(UTC)
        )
    return seed


def active_profile(settings: Settings, agent: str) -> HarnessProfile | None:
    """The agent's active profile in the workspace run, without seeding one (town days)."""
    workspace_run = event_store(settings, settings.workspace.habitat.name).read()
    current = active_artefact(registry(workspace_run), agent, "harness")
    return get_profile(artefact_store(settings), current) if current is not None else None


def store_variant(
    settings: Settings, store: EventStore, variant: EnvVariant, parents: tuple[str, ...] = ()
) -> str:
    """Put the variant in the artefact store and register it in the run, once (note 027)."""
    found = artefact_store(settings).put(ENVIRONMENT_KIND, 0, variant_content(variant))
    with REGISTERING:
        event = variant_registration(store.read(), variant, parents)
        if event is not None:
            store.append(event, SYSTEM, datetime.now(UTC))
    return found


def agent_wrote(record: EpisodeRecord) -> bool:
    """Whether the agent changed the state itself (principle 4's write rate, note 028)."""
    return any(e.call.side == "agent" and e.before != e.after for e in record.calls)


def reward_handoffs(settings: Settings) -> RewardPolicy:
    path = settings.root / settings.workspace.habitat.constitution / "reward.yaml"
    if not path.is_file():
        return RewardPolicy(version=0)
    return RewardPolicy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def registry_of(store: EventStore) -> RegistryState:
    return registry(store.read())


def split_lock(settings: Settings) -> SplitLock | None:
    path = settings.root / settings.workspace.habitat.constitution / LOCK_FILE
    if not path.is_file():
        return None
    return SplitLock.model_validate(json.loads(path.read_text(encoding="utf-8")))


def resolve(settings: Settings, role: str, option: str | None = None) -> ModelEndpoint:
    """`role`'s endpoint under the run's profile, on `option` when given (note 099); a learner
    or the designer on the run's lab runner model when it names one (note 142, B142.6)."""
    if option is None and settings.lab_runner is not None and role.startswith(LAB_RUNNER_FAMILIES):
        option = settings.lab_runner
    found = endpoint(
        settings.workspace,
        profile=settings.profile,
        role=role,
        transport=settings.transport,
        gateway_url=settings.gateway_url,
        keys=settings.keys,
        environ=settings.environ,
        option=option,
    )
    if isinstance(found, Problem):
        raise EpisodeError(found.render())
    return found


def prepare(
    settings: Settings, department: str, task_id: str, agent: str | None
) -> tuple[EpisodePlan, str]:
    """The plan and the task's split, or the reason it must not run (B016.1, B016.2)."""
    plan = plan_episode(settings.workspace, department, task_id, agent)
    if isinstance(plan, Problem):
        raise EpisodeError(plan.render())
    lock = split_lock(settings)
    split = split_of(lock, department, task_id) if lock else None
    if split == "test":
        raise EpisodeError(
            f"{department} task {task_id} is sealed: sealed tasks run only through the gate"
        )
    return plan, split or "free_play"


def _check(response: httpx.Response, what: str) -> httpx.Response:
    if response.status_code in TRANSIENT_STATUS:
        raise TransientError(f"{what} failed ({response.status_code}); the service may be down")
    if response.status_code >= 400:
        detail = response.text[:300]
        raise EpisodeError(f"{what} failed ({response.status_code}): {detail}")
    return response


def open_session(
    client: httpx.Client,
    registry: Registry,
    plan: EpisodePlan,
    seed: int,
    counterpart: str,
    customer: ModelEndpoint | None,
    variant: EnvVariant | None = None,
    component_writes: str = "refuse",
    retrieval: str | None = None,
    agent: str | None = None,
    visit_notes: str | None = None,
    team: Team | None = None,
) -> SessionOpened:
    """`agent`: the agent whose tool calls, through the gateway, the session takes (note 076);
    none for a person in the agent's seat or tools called directly. `visit_notes`: a journey's
    visit, with the handover notes of its earlier visits (note 127). `team`: the department's
    team plays it, its front desk first (note 133)."""
    body = {
        "department": plan.department,
        "task_id": plan.task_id,
        "seed": seed,
        "counterpart": counterpart,
        "customer_model": customer.model_dump(mode="json") if customer else None,
        "environment": variant.model_dump(mode="json") if variant else None,
        "component_writes": component_writes,
        # Design note 041: a harness profile's retrieval variant, for packs that offer one.
        **({"retrieval": retrieval} if retrieval else {}),
        **({"agent": agent} if agent else {}),
        **({"visit": {"notes": visit_notes}} if visit_notes is not None else {}),
        **({"team": team.model_dump(mode="json")} if team is not None else {}),
    }
    url = f"{registry.services['env'].url}/sessions"
    return SessionOpened.model_validate(
        _check(client.post(url, json=body), "opening the session").json()
    )


def team_seat(client: httpx.Client, registry: Registry, session_id: str) -> SessionOpened:
    """Design note 133: the seated role's view of a team session."""
    url = f"{registry.services['env'].url}/sessions/{session_id}/seat"
    return SessionOpened.model_validate(_check(client.get(url), "reading the seat").json())


def joined_summaries(first: EpisodeSummary, later: EpisodeSummary) -> EpisodeSummary:
    """Design note 133: a team episode's summary over its seats: the front desk's intent, the
    steps, calls and usage added up, the last seat's ending and error."""
    return first.model_copy(
        update={
            "steps": first.steps + later.steps,
            "tool_calls": first.tool_calls + later.tool_calls,
            "termination": later.termination,
            "error": later.error,
            "usage": summed_usage((*first.usage, *later.usage)),
            "rejected_calls": first.rejected_calls + later.rejected_calls,
            "empty_steps": first.empty_steps + later.empty_steps,
        }
    )


def close_session(
    client: httpx.Client, registry: Registry, session_id: str, reason: Termination
) -> EpisodeRecord:
    url = f"{registry.services['env'].url}/sessions/{session_id}/close"
    response = _check(client.post(url, json={"reason": reason}), "closing the session")
    return EpisodeRecord.model_validate(response.json())


def grade(
    client: httpx.Client, registry: Registry, record: EpisodeRecord, governed: bool = False
) -> GradeReport:
    """`governed`: the episode's tools went through the gateway, whose spans then witness the
    runtime's log (note 077)."""
    url = f"{registry.services['grader'].url}/grade"
    response = _check(
        client.post(
            url,
            content=record.model_dump_json(),
            headers={"content-type": "application/json"},
            params={"governed": "true"} if governed else None,
        ),
        "grading",
    )
    return GradeReport.model_validate(response.json())


def baselines(
    client: httpx.Client, registry: Registry, plan: EpisodePlan
) -> tuple[BaselineResult, ...]:
    url = f"{registry.services['grader'].url}/baselines/task"
    response = client.get(url, params={"department": plan.department, "task_id": plan.task_id})
    if response.status_code != 200:
        return ()
    return tuple(BaselineResult.model_validate(r) for r in response.json()["results"])


def survey_after(
    settings: Settings,
    registry: Registry,
    connect: Callable[[], httpx.Client],
    episode_id: str,
    record: EpisodeRecord,
    tag: str | None,
) -> CustomerSurveyed | None:
    """Design note 175 (A6): the customer's survey of a graded visit, through the survey's own
    role; none when the workspace has no valid survey or the profile cannot reach the role (as
    a judge's role it cannot reach leaves the episode unjudged, note 079)."""
    survey = read_survey(settings.root, settings.workspace)
    if not isinstance(survey, Survey) or not surveyable(record):
        return None
    try:
        endpoint = tagged(resolve(settings, survey.role), tag)
    except EpisodeError as error:
        print(f"no survey of {episode_id}: {error}", file=sys.stderr)
        return None
    with connect() as http:
        return survey_episode(http, registry, survey, endpoint, episode_id, record)


def tagged(found: ModelEndpoint, tag: str | None) -> ModelEndpoint:
    """`found` sending the meter tag `tag` with every call (design note 103 §1)."""
    return metered_endpoint(found, tag) if tag is not None else found


def customer_endpoint(
    settings: Settings, department: str, tag: str | None = None, member: str | None = None
) -> ModelEndpoint | None:
    """The customer simulator's endpoint: on `member`, a simulator pool's member, which the
    profile must declare (note 122 §2); otherwise the profile's own route, if any."""
    if member is not None:
        return tagged(resolve(settings, f"customer.{department}", member), tag)
    try:
        return tagged(resolve(settings, f"customer.{department}"), tag)
    except EpisodeError:
        return None


Agent = Callable[[httpx.Client, SessionOpened], tuple[EpisodeSummary | None, Termination]]


def tool_route(settings: Settings, registry: Registry, plan: EpisodePlan) -> dict[str, str]:
    """Where the agent's tool calls go: the gateway with its tool key, or the runtime."""
    if settings.transport == "direct":
        return {"mcp_url": f"{registry.services['env'].url}/mcp/{plan.department}"}
    if not settings.gateway_mcp_url:
        raise EpisodeError("set HABITAT_GATEWAY_MCP_URL, or pass --direct for development")
    key = settings.keys.get(tool_key_name(plan.agent))
    if key is None:
        raise EpisodeError(f"no gateway tool key for {plan.agent}: run `habitat gateway render`")
    return {
        "mcp_url": settings.gateway_mcp_url,
        "mcp_key": key,
        "tool_prefix": f"{target_name(plan.department)}_",
    }


def agent_models(
    settings: Settings,
    agent: str,
    modules: tuple[str, ...],
    option: str | None = None,
    tag: str | None = None,
    options: Mapping[str, str] | None = None,
) -> dict[str, ModelEndpoint]:
    """The model endpoint of each of the agent's modules: the one place an agent's models are
    resolved (design note 040). A module's role routes through the profile in `models.yaml`,
    on its own option in `options` (note 106), else on the profile's model `option` when given
    (note 099); each sends the meter `tag` (note 103)."""
    chosen = options or {}
    return {
        module: tagged(
            resolve(settings, f"agent.{agent}.{module}", chosen.get(module, option)), tag
        )
        for module in modules
    }


def agent_body(
    plan: EpisodePlan,
    context: AgentContext | None,
    profile: HarnessProfile | None,
    plugins: tuple[Plugin, ...],
) -> dict[str, object]:
    """The agent as the rollout receives it: the plan's agent with its context, harness
    profile and the profile's plugin artefacts (design notes 020, 040, 051)."""
    return {
        "id": plan.agent,
        "name": plan.agent,
        "role_card": plan.role_card,
        "harness": plan.harness,
        "modules": list(plan.modules),
        "context": context.model_dump(mode="json") if context else None,
        "profile": profile.model_dump(mode="json") if profile else None,
        # Design note 051: the plugin artefacts, only when the profile names any.
        **({"plugins": [p.model_dump(mode="json") for p in plugins]} if plugins else {}),
    }


def rollout_agent(
    settings: Settings,
    registry: Registry,
    plan: EpisodePlan,
    context: AgentContext | None = None,
    *,
    profile: HarnessProfile | None = None,
    plugins: tuple[Plugin, ...] | None = None,
    option: str | None = None,
    tag: str | None = None,
    options: Mapping[str, str] | None = None,
    trace: EpisodeTrace | None = None,
) -> Agent:
    """The workspace agent, run by the rollout worker on the session with its context and
    harness profile. Through the gateway, its tool calls use the agent's tool key and
    federated names. `plugins` are the profile's plugin artefacts, cleared by the caller;
    without them an active profile's are loaded from the store (town days, note 051).
    `option` runs every module on that model option of the profile (note 099); every call
    sends the meter `tag` (note 103); `options` puts a module on its own option (note 106).
    `trace`: an open episode's run, case, episode and trace context (note 150 §4): every model
    endpoint sends its four headers, and the rollout's tool client is given them."""
    models = agent_models(settings, plan.agent, plan.modules, option, tag, options)
    if trace is not None:
        sent = headers_of(trace)
        models = {module: traced_endpoint(found, sent) for module, found in models.items()}
    tools = tool_route(settings, registry, plan)
    if plugins is None and profile is not None and profile.settings.plugins:
        from habitat_control.shell.plugins import load_plugins  # it imports this module

        plugins = load_plugins(settings, profile)
    carried = plugins or ()

    def run(
        client: httpx.Client, opened: SessionOpened
    ) -> tuple[EpisodeSummary | None, Termination]:
        env = registry.services["env"].url
        body = {
            "session_id": opened.session_id,
            "env_url": env,
            **tools,
            "agent": agent_body(plan, context, profile, carried),
            "opening": {
                # Design note 107 §3: the department scopes what the context delivers.
                "department": plan.department,
                "policy": opened.policy,
                "tools": [t.model_dump(mode="json") for t in opened.tools],
                "transcript": [t.model_dump(mode="json") for t in opened.transcript],
                "ended": opened.ended,
                "processes": [p.model_dump(mode="json") for p in opened.processes],
            },
            "models": {m: e.model_dump(mode="json") for m, e in models.items()},
            **({"trace": trace.model_dump(mode="json")} if trace is not None else {}),
        }
        url = f"{registry.services['rollout'].url}/episodes"
        try:
            posted = client.post(url, json=body, timeout=EPISODE_TIMEOUT)
        except httpx.TransportError as error:
            # Design note 156, D11: a rollout that restarted under the call is the
            # infrastructure's failure, retried like a 503.
            raise TransientError(f"the rollout dropped the episode: {error}") from error
        response = _check(posted, "the rollout")
        summary = EpisodeSummary.model_validate(response.json())
        return summary, summary.termination or "agent_closed"

    return run


@dataclass(frozen=True, slots=True)
class Executed:
    """One episode's results before anything about it is recorded (design note 031)."""

    episode_id: str
    record: EpisodeRecord
    report: GradeReport
    summary: EpisodeSummary | None
    baselines: tuple[BaselineResult, ...]
    trajectory: str
    governed: bool
    # Design note 079: the policy the session opened with, which the judges read.
    policy: str = ""
    seconds: float | None = None
    cost_usd: float | None = None


def execute_episode(
    settings: Settings,
    registry: Registry,
    http: httpx.Client,
    *,
    plan: EpisodePlan,
    seed: int,
    run_dir: Path,
    act: Agent,
    counterpart: str = "simulator",
    governed: bool,
    variant: EnvVariant | None = None,
    component_writes: str = "refuse",
    on_open: Callable[[SessionOpened], None] | None = None,
    retrieval: str | None = None,
    tools_through_gateway: bool | None = None,
    episode_id: str | None = None,
    with_baselines: bool = True,
    tag: str | None = None,
    customer_member: str | None = None,
    visit_notes: str | None = None,
    team: Team | None = None,
    seat_act: Callable[[str], Agent] | None = None,
    trace: EpisodeTrace | None = None,
) -> Executed:
    """Open a session, let `act` play it, close, grade and archive it. Records no event:
    `run_episode` and the town engine record it, each at their own moments.
    `tools_through_gateway` (default: `governed`): the agent's tools go through the gateway,
    so the session is bound to it and the gateway's spans witness its log (notes 076, 077). A
    rollout that could not reach its models or tools, or a customer whose model stayed
    throttled, is a transient failure: the session is closed and nothing is graded (notes 036
    and 069). A call that met a key past its gateway budget is neither: nothing is graded and
    `BudgetSpentError` names it (note 103). `tag` is the meter tag the customer's calls send;
    `customer_member` the simulator pool's member the customer runs on (note 122 §2);
    `visit_notes` opens a journey's visit with its handover notes (note 127). `team` opens it
    for the department's team and `seat_act` plays each colleague a handover seats (note 133).
    `trace`: an open episode's trace (note 150 §4), whose headers the customer's calls send."""
    found_id = episode_id or uuid.uuid4().hex
    customer = (
        customer_endpoint(settings, plan.department, tag, customer_member)
        if counterpart == "simulator"
        else None
    )
    if customer is not None and trace is not None:
        customer = traced_endpoint(customer, headers_of(trace))
    # Design note 076: through the gateway, the session takes the plan's agent's calls only.
    through = governed if tools_through_gateway is None else tools_through_gateway
    gated = through and settings.transport == "gateway"
    started = settings.clock()
    opened = open_session(
        http, registry, plan, seed, counterpart, customer, variant, component_writes, retrieval,
        agent=plan.agent if gated else None, visit_notes=visit_notes, team=team,
    )  # fmt: skip
    if on_open is not None:
        on_open(opened)
    try:
        summary, reason = act(http, opened)
        # Design note 133: each handover seats a colleague, played by its own agent.
        while seat_act is not None and summary is not None and reason == "handed_over":
            seat = team_seat(http, registry, opened.session_id)
            if seat.ended or seat.agent is None:
                reason = seat.termination or "agent_closed"
                break
            later, reason = seat_act(seat.agent)(http, seat)
            summary = joined_summaries(summary, later) if later is not None else summary
        if reason == "handed_over":
            reason = "agent_closed"
    except EpisodeError:
        with contextlib.suppress(EpisodeError, httpx.HTTPError):
            close_session(http, registry, opened.session_id, "harness_error")
        raise
    if budget_summary(summary):
        close_session(http, registry, opened.session_id, "harness_error")
        assert summary is not None
        raise BudgetSpentError(f"the agent's model call: {summary.error}", _spent_role(summary))
    if transient_summary(summary):
        close_session(http, registry, opened.session_id, "harness_error")
        raise ModelsAwayError(f"the rollout could not reach its models or tools: {summary}")
    episode = close_session(http, registry, opened.session_id, reason)
    seconds = round(settings.clock() - started, 3)
    if episode.termination == "aborted" or reason == "aborted":
        # B138.6: its panel stopped while it played; control closed it. Never graded.
        raise EpisodeAbortedError(f"episode {found_id} was aborted: its panel stopped")
    if budget_record(episode):
        role = f"customer.{plan.department}"
        raise BudgetSpentError(
            f"the customer simulator's model call: {role}'s key is past its gateway budget", role
        )
    if transient_record(episode):
        raise ModelsAwayError("the customer's model stayed throttled (design note 069)")
    report = grade(http, registry, episode, governed=gated)
    # Design note 069: a gate's or a learner's episode needs no baselines; each costs the
    # grader three more replays, which bound how many episodes it grades per second.
    floor = baselines(http, registry, plan) if with_baselines else ()
    cost = episode_cost(settings.workspace, settings.profile, summary.usage) if summary else None
    archive = EpisodeArchive(
        episode_id=found_id,
        agent=plan.agent,
        governed=governed,
        record=episode,
        grade=report,
        summary=summary,
        seconds=seconds,
        cost_usd=cost,
    )
    digest = run_dir_archives(settings, run_dir).write(archive)
    return Executed(
        episode_id=found_id,
        record=episode,
        report=report,
        summary=summary,
        baselines=floor,
        trajectory=digest,
        governed=governed,
        policy=opened.policy,
        seconds=seconds,
        cost_usd=cost,
    )


def _spent_role(summary: EpisodeSummary) -> str | None:
    """The role a rollout's `GatewayBudgetError` names (`<role>'s key is past ...`)."""
    head = summary.error.split(":", 1)[1].strip() if ":" in summary.error else ""
    found = head.split("'s key", 1)[0] if "'s key" in head else ""
    return found or None


def archive_witness(
    settings: Settings, summary: EpisodeSummary | None, record: EpisodeRecord
) -> tuple[float | None, dict[str, int]]:
    """An episode's archive as the meter's witness (note 103 §4): the agent's and the
    customer's usage priced under the profile, or on the settings' cost axis at each local
    model's hosted equivalent (B145.1; none when any role has no price), and their answered
    calls per role family."""
    usages: tuple[Usage, ...] = (
        *(summary.usage if summary else ()),
        *((record.customer_usage,) if record.customer_usage is not None else ()),
    )
    prices = [meter_price(settings, u) for u in usages]
    usd = (
        round(sum(p for p in prices if p is not None), 6)
        if prices and all(p is not None for p in prices)
        else None
    )
    calls: dict[str, int] = {}
    for usage in usages:
        family = role_family(usage.role)
        calls[family] = calls.get(family, 0) + usage.calls
    # Design note 156 D3 (found 8 Dec 2026): an episode ended by the context window counts the
    # call its agent's model refused as too long, which the gateway records as refused, not
    # answered; without taking it out, the records never cover the archive and every admission
    # after the settle time is refused.
    if record.termination == "context_window" and calls.get("agent", 0) > 0:
        calls["agent"] -= 1
    return usd, calls


@dataclass(frozen=True, slots=True)
class Pieces:
    """Design note 143 §3: one agent's pieces for an episode: its context, its harness profile
    and its model option (each none: its active artefact, the profile's own route)."""

    context: AgentContext | None = None
    profile: HarnessProfile | None = None
    option: str | None = None


# Design note 157, D15: a version 2 plugin's session holds one of the sandbox pool's workers
# for its whole episode (note 108 §5), and compose.yaml serves four. An episode whose agent
# runs one waits here for a worker before its env session opens: a session refused for want
# of a worker is an env session opened and never freed (D14).
SANDBOX_WORKERS = 4
SANDBOX = threading.BoundedSemaphore(SANDBOX_WORKERS)


@contextlib.contextmanager
def sandbox_seat(
    plugins: Sequence[Plugin], seats: threading.BoundedSemaphore = SANDBOX
) -> Generator[None]:
    """One of the pool's workers held while the episode runs, when its agent runs a version 2
    plugin; none otherwise."""
    if not any(p.version == 2 for p in plugins):
        yield
        return
    with seats:
        yield


def run_episode(
    settings: Settings,
    registry: Registry,
    *,
    department: str,
    task_id: str,
    agent: str | None,
    seed: int,
    run_id: str,
    counterpart: str = "simulator",
    play: Agent | None = None,
    human_seat: str | None = None,
    client: Callable[[], httpx.Client] | None = None,
    context: AgentContext | None = None,
    variant: EnvVariant | None = None,
    component_writes: str = "refuse",
    profile: HarnessProfile | None = None,
    quarantined: bool = False,
    round_id: str | None = None,
    episode_id: str | None = None,
    with_baselines: bool = True,
    model_option: str | None = None,
    meter_work: str | None = None,
    model_options: Mapping[str, str] | None = None,
    held_out: bool = False,
    customer_member: str | None = None,
    journey_id: str | None = None,
    visit_notes: str | None = None,
    team: bool = False,
    on_session: Callable[[str, str], None] | None = None,
    pieces: Mapping[str, Pieces] | None = None,
    case: str | None = None,
) -> Finished:
    """Run one episode. `play` replaces the agent's side; with `human_seat="customer"` it
    drives a human customer while the workspace agent still runs. `context` and `profile` run
    the agent with that context or harness profile instead of its active one (learners' jobs
    and the gates, notes 023 and 040); every other layer stays at the agent's active artefact.
    `variant` runs it on a reshaped train task (note 026). A profile's plugins run only when a
    person approved them, or, in a learner's `quarantined` job, when they passed their suite
    (note 053). `round_id` marks a learning round's own episode (note 073). `episode_id` names
    the episode; a gate names its planned episodes so a gate run again reuses what it finished
    (note 069). `model_option` runs every agent
    module on that model option of the profile and records it on the episode's start (note
    099); it applies to the agent control runs, so it cannot go with `play`. Every model
    endpoint of the episode sends the meter tag `<run>/<work>/<episode>`, the work being
    `meter_work`, else the round, else `play`; when the settings carry the run's meter, the
    episode is admitted before its session opens (design note 103). `model_options` runs each
    module it names on its own option (note 106). `held_out` plays a held-out evaluation task,
    a department's or a pool's (note 104): recorded under the split `evaluation`, refused on a
    train, selection or sealed task. `customer_member` runs the customer simulator on that
    member of the profile's simulator pools and records it on the start (note 122 §2).
    Design note 127: `journey_id` marks the episode as a step of that journey on its start;
    `visit_notes` opens it as the journey's visit, with the handover notes so far.
    Design note 133: `team` plays it with the department's team, its front desk first;
    `context` and `profile` then replace `agent`'s, the role being learnt, and a model
    option runs every role. Design note 138 §2: `on_session` is told the episode's id and its
    session's once the session opens, so a caller can abort it. Design note 143 §3: `pieces`
    gives each agent it names (the agent, or each seat of a team) its own context, harness
    profile and model option, over `context`, `profile` and `model_option`. Design note 150
    §1 and §4: `case` is the case the episode is a step of by the log's rule (a journey's
    visit: the journey's id with the sequence number of its start); without one the episode
    is its own case. Every call of the episode carries its run, case, episode and trace
    context, and its root span is written when it ends."""
    from habitat_control.shell.plugins import resolve_plugins  # it imports this module

    if (model_option is not None or model_options) and play is not None:
        raise EpisodeError("a model option runs the workspace agent; `play` replaces it")
    in_agent_seat = play is not None and human_seat != "customer"
    team = team or (department in settings.teams and play is None)
    crew = settings.workspace.org.teams.get(department) if team else None
    if team and (crew is None or play is not None):
        raise EpisodeError(f"{department} has no team to play (design note 133)")
    learnt = agent
    seated = crew.front if crew is not None else agent
    plan, split = prepare(settings, department, task_id, HUMAN if in_agent_seat else seated)
    unknown = sorted(set(model_options or {}) - set(plan.modules))
    if unknown:
        raise CandidateRefusedError(
            f"{plan.agent} has no module {', '.join(unknown)}: a model choice names the agent's "
            "modules only (design note 106)"
        )
    if held_out:
        if split not in ("evaluation", "free_play"):
            raise EpisodeError(
                f"{department} task {task_id} is a {split} task, not a held-out one (note 104)"
            )
        split = "evaluation"
    governed = settings.transport == "gateway" and not in_agent_seat
    run_dir = settings.data_dir / run_id
    store = ensure_run(settings, run_id, seed)

    def record(payload: Payload, actor: Actor = SYSTEM) -> Envelope:
        return store.append(payload, actor, datetime.now(UTC))

    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))

    def own(name: str) -> bool:
        return crew is None or name == learnt

    given = pieces or {}
    default_option = model_option

    def context_for(name: str) -> AgentContext | None:
        found = given.get(name)
        if found is not None and found.context is not None:
            return found.context
        return context if own(name) else None

    def profile_for(name: str) -> HarnessProfile | None:
        found = given.get(name)
        if found is not None and found.profile is not None:
            return found.profile
        return profile if own(name) else None

    def option_for(name: str) -> str | None:
        found = given.get(name)
        return found.option if found is not None else default_option

    model_option = option_for(plan.agent)
    with connect() as http:
        running = resolve_context(
            settings, registry, store, plan.agent, http, context_for(plan.agent)
        )
        harness = resolve_harness(
            settings, registry, store, plan.agent, http, profile_for(plan.agent)
        )
        plugins = (
            ()
            if in_agent_seat
            else resolve_plugins(settings, store, harness, quarantined=quarantined)
        )
        # Design note 069: the id is drawn before the episode starts; a gate names its own.
        # Note 103: before its endpoints are built, so every call carries it.
        episode_id = episode_id or uuid.uuid4().hex
        work = meter_work or round_id or "play"
        tag = episode_tag(run_id, work, episode_id)
        # Design note 150 §1: the episode's case; §4: its trace, never a sealed episode's.
        case_id = case or episode_id
        trace = episode_trace(run_id, case_id, episode_id) if split != SEALED_SPLIT else None
        started_at: list[datetime] = []
        act = play or rollout_agent(
            settings, registry, plan, running, profile=harness, plugins=plugins,
            option=model_option, tag=tag, options=model_options, trace=trace,
        )  # fmt: skip

        def seat_act(name: str) -> Agent:
            """A colleague's seat (note 133): its own plan, context, harness and plugins."""
            seat_plan, _ = prepare(settings, department, task_id, name)
            seat_context = resolve_context(settings, registry, store, name, http, context_for(name))
            seat_harness = resolve_harness(settings, registry, store, name, http, profile_for(name))
            seat_plugins = resolve_plugins(settings, store, seat_harness, quarantined=quarantined)
            return rollout_agent(
                settings, registry, seat_plan, seat_context, profile=seat_harness,
                plugins=seat_plugins, option=option_for(name), tag=tag, options=model_options,
                trace=trace,
            )  # fmt: skip

        running_id = context_id(running) if running else None
        harness_id = profile_id(harness) if harness else None
        environment = store_variant(settings, store, variant) if variant else None
        meter = settings.meter if settings.meter and settings.meter.account == run_id else None
        if meter is not None:
            admission = meter.admit(work, episode_id)
            if not admission.admitted:
                raise MeterRefusedError(admission)

        def opened(found: SessionOpened) -> None:
            if on_session is not None:
                on_session(episode_id, found.session_id)
            for payload in opening_payloads(
                plan,
                split,  # type: ignore[arg-type]
                seed,
                running_id,
                environment,
                harness_id,
                round_id,
                episode_id=episode_id,
                profile=settings.profile,
                model_option=model_option,
                model_options=model_options,
                customer_member=customer_member,
                journey=journey_id,
                session=found.session_id,
            ):
                if isinstance(payload, EpisodeStarted):
                    # Note 150 §9: the step's title. The case is not written on the start:
                    # the log's checks read that field as a floor case, which starts once
                    # in a department (`case_started_twice`), so a retried visit would be
                    # refused. Every reader gets the same case from the log's rule
                    # (`habitat_core.record.episode_keys`), which is what `case_id` is.
                    title = department_title(settings, plan.department)
                    named = payload.model_copy(update={"title": title})
                    started_at.append(record(named).at)
                else:
                    record(payload)

        try:
            with sandbox_seat(plugins):
                done = execute_episode(
                    settings,
                    registry,
                    http,
                    plan=plan,
                    seed=seed,
                    run_dir=run_dir,
                    act=act,
                    counterpart=counterpart,
                    governed=governed,
                    variant=variant,
                    component_writes=component_writes,
                    on_open=opened,
                    retrieval=harness.settings.retrieval if harness else None,
                    # Its tools go through the gateway unless a person plays the agent.
                    tools_through_gateway=settings.transport == "gateway" and not in_agent_seat,
                    episode_id=episode_id,
                    with_baselines=with_baselines,
                    tag=tag,
                    customer_member=customer_member,
                    visit_notes=visit_notes,
                    team=crew,
                    seat_act=seat_act if crew is not None else None,
                    trace=trace,
                )
        except BaseException:
            if meter is not None:
                meter.failed(work, episode_id)
            raise
        if meter is not None:
            meter.finished(work, episode_id, *archive_witness(settings, done.summary, done.record))
    episode = done.record
    graded, completed = closing_payloads(
        plan,
        episode_id=done.episode_id,
        report=done.report,
        termination=episode.termination,
        governed=governed,
        trajectory=done.trajectory,
        wrote=agent_wrote(episode) if variant else None,
        # Note 061: every handoff raises a request, so every episode records it.
        handed_off=record_handed_off(episode, reward_handoffs(settings)),
        usage=done.summary.usage if done.summary else (),
        seconds=done.seconds,
        record=episode,
    )
    # Design note 071: the agent's token cost (the seconds are the session's, from open to close).
    # Design note 107 §8: the context sections the episode was delivered, for the scorecard.
    delivered = dict(done.summary.context_tokens) if done.summary else {}
    completed = completed.model_copy(
        update={"cost_usd": done.cost_usd, "context_tokens": delivered}
    )
    # Design note 150 §9: where the grader located the failure, when its report says.
    turn = done.report.turn
    if turn is not None:
        located = LocatedFailure(kind=turn.kind, tool=turn.tool, action=turn.action)
        graded = graded.model_copy(update={"located": located})
    record(graded, GRADER)
    if episode.touches and environment is not None:
        record(
            VerifierTouchAttempted(
                department=plan.department,
                task_id=plan.task_id,
                episode_id=done.episode_id,
                environment=environment,
                touches=episode.touches,
            )
        )
    ended_at = record(completed).at
    record_root_span(settings, trace, plan, started_at[0] if started_at else None, ended_at)
    # Design note 175 (A6): the customer's survey, after the grade and the completion, so the
    # episode's own times are unchanged; never on a sealed task.
    if split != SEALED_SPLIT:
        asked = survey_after(settings, registry, connect, done.episode_id, episode, tag)
        if asked is not None:
            record(asked, GRADER)
    judged: tuple[JudgeScore, ...] = ()
    judges = settings.judges if split in ("train", "validation") and not in_agent_seat else None
    if judges is not None:
        # Design note 079: judged once graded; each scored rubric recorded by the system.
        archive = EpisodeArchive(
            episode_id=done.episode_id, agent=plan.agent, governed=governed, record=episode,
            grade=done.report, summary=done.summary,
        )  # fmt: skip
        view = judge_view(archive, done.policy, split)  # type: ignore[arg-type]
        judged = judges.judge((view,)).of(done.episode_id)
        for score in judged:
            event = scored_event(view, score)
            if event is not None:
                record(event)
    # Note 061: a handoff, a sampled review or a tamper alarm raises its request now.
    raise_due(store, load_routing(settings.root / settings.workspace.habitat.constitution))
    return Finished(
        run=run_id,
        episode_id=done.episode_id,
        plan=plan,
        record=episode,
        report=done.report,
        summary=done.summary,
        baselines=done.baselines,
        trajectory=done.trajectory,
        governed=governed,
        split=split,
        context=running_id,
        harness=harness_id,
        judged=judged,
        judge_host=judges.host if judges is not None else None,
        policy=done.policy,
        seconds=done.seconds,
        handoff_warranted=graded.handoff_warranted,
        cost_usd=done.cost_usd,
    )
