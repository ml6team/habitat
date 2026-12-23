"""Town days in batch: the engine driven by an executor and a planner (design notes 031 to 033).

A town day runs in its own run, never the workspace's (ADR office-floor). Each agent's bundle comes
from the workspace run's registry: its active context, or the harness's defaults when it has
none yet. Executors answer the engine's `Run` requests; planners its `PlanRequest`s.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
import yaml
from habitat_core.allocation import rule_plan
from habitat_core.context import AgentContext, context_id
from habitat_core.demand import FloorOverride as FloorOverride
from habitat_core.demand import FloorSettings, scaled, with_override
from habitat_core.domain import Message
from habitat_core.episodes import EpisodeSummary
from habitat_core.events import (
    Actor,
    ClockAdvanced,
    DayStarted,
    EpisodeCompleted,
    ExperimentStarted,
    Log,
    Payload,
)
from habitat_core.floor import (
    Emit,
    FloorAgent,
    Input,
    Planned,
    PlanRequest,
    Request,
    Resolved,
    Run,
    Step,
    carried_over,
    drive,
    episode_minutes,
    floor_run_started,
    floor_tasks,
    next_morning,
    open_day,
    recorded,
    resume,
    synthetic_outcome,
    verify_run,
    workspace_layout,
)
from habitat_core.floor_types import (
    AgentBundle,
    ExecutorKind,
    PlanReply,
    Regime,
    UsageTotals,
    add_usage,
)
from habitat_core.harness import HarnessProfile, profile_id
from habitat_core.matrix import ScoreMatrix, matrix_id, matrix_outcome
from habitat_core.problems import Problem
from habitat_core.registry import active_artefact, registry
from habitat_core.reward import RewardPolicy, record_handed_off
from habitat_core.workspace import AgentManifest, process_departments
from habitat_core.world import Outcome, World

from habitat_control.core.episode import EpisodePlan, closing_payloads, plan_episode
from habitat_control.core.registry import registration, seed_context
from habitat_control.shell.artefacts import get_context, put_context
from habitat_control.shell.people import load_routing, raise_due
from habitat_control.shell.retry import retrying, transient_summary
from habitat_control.shell.runner import (
    EpisodeError,
    Executed,
    Settings,
    TransientError,
    active_profile,
    artefact_store,
    event_store,
    execute_episode,
    harness_defaults,
    resolve,
    reward_handoffs,
    rollout_agent,
    split_lock,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.stores import Held, held_log

TOWN = Actor(kind="system", id="town")
GRADER = Actor(kind="grader", id="habitat-grader")
DAY_MINUTES = 24 * 60
SYNTHETIC_PASS = {"retail": 0.7, "telecom": 0.55, "airline": 0.65, "banking_knowledge": 0.6}

Executor = Callable[[World, Run], Outcome]
Planner = Callable[[PlanRequest], PlanReply]


class TownError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TownRun:
    run_id: str
    regime: Regime
    executor: ExecutorKind
    floor: FloorSettings
    seed: int = 0
    days: int = 1
    matrix: ScoreMatrix | None = None
    experiment: ExperimentStarted | None = None


@dataclass(frozen=True, slots=True)
class Floor:
    """What a town day starts from: the agents with their bundles, contexts and tasks."""

    agents: tuple[FloorAgent, ...]
    contexts: Mapping[str, AgentContext | None]
    tasks: Mapping[str, tuple[str, ...]]
    # Design note 040: each agent's active harness profile in the workspace run; none runs
    # the harness's defaults. A town day never seeds one.
    profiles: Mapping[str, HarnessProfile | None] = field(
        default_factory=dict[str, HarnessProfile | None]
    )


# --- Settings and bundles ---------------------------------------------------------------


def floor_settings(settings: Settings, rate_scale: float = 1.0) -> FloorSettings:
    found = settings.workspace.floor or FloorSettings()
    return scaled(found, rate_scale) if rate_scale != 1.0 else found


def floor_override(settings: FloorSettings, override: FloorOverride | None) -> FloorSettings:
    return with_override(settings, override)


def _route(settings: Settings, role: str) -> str:
    try:
        return resolve(settings, role).model
    except EpisodeError:
        return "unresolved"


def _context(
    settings: Settings,
    agent: AgentManifest,
    http: httpx.Client | None,
    services: Registry | None,
) -> AgentContext | None:
    """The agent's active context in the workspace run, else the harness's defaults."""
    workspace_run = event_store(settings, settings.workspace.habitat.name).read()
    active = active_artefact(registry(workspace_run), agent.id, "context")
    if active is not None:
        return get_context(artefact_store(settings), active)
    if http is None or services is None:
        return None
    seeded = seed_context(agent, harness_defaults(http, services, agent.harness))
    if isinstance(seeded, Problem):
        raise TownError(seeded.render())
    return seeded


def prepare_floor(
    settings: Settings,
    *,
    tasks: Mapping[str, tuple[str, ...]] | None = None,
    http: httpx.Client | None = None,
    services: Registry | None = None,
) -> Floor:
    """Bundles for every agent with a badge; the floor's tasks are train tasks only, of the
    units' own work: an environment's journeys run in the lab (note 126)."""
    lock = split_lock(settings)
    org = settings.workspace.org
    journeys = process_departments(org)
    departments = tuple(d.id for d in org.departments if d.id not in journeys)
    if tasks is None:
        if lock is None:
            raise TownError("the floor needs the workspace's split lock: run `habitat splits draw`")
        tasks = floor_tasks(lock, departments)
    contexts: dict[str, AgentContext | None] = {}
    profiles: dict[str, HarnessProfile | None] = {}
    agents: list[FloorAgent] = []
    for agent in settings.workspace.agents:
        if not agent.badges:
            continue
        context = _context(settings, agent, http, services)
        contexts[agent.id] = context
        profile = active_profile(settings, agent.id)
        profiles[agent.id] = profile
        bundle = AgentBundle(
            agent=agent.id,
            home=agent.badges[0],
            context=context_id(context) if context else None,
            harness=agent.harness,
            models={m: _route(settings, f"agent.{agent.id}.{m}") for m in agent.modules},
            # Design note 066: the day records the profile and plugins the agent runs.
            profile=profile_id(profile) if profile else None,
            plugins=dict(profile.settings.plugins) if profile else {},
        )
        agents.append(FloorAgent(id=agent.id, name=agent.name, badges=agent.badges, bundle=bundle))
    return Floor(agents=tuple(agents), contexts=contexts, tasks=dict(tasks), profiles=profiles)


# --- Executors --------------------------------------------------------------------------


def synthetic_executor(seed: int) -> Executor:
    def run(_: World, request: Run) -> Outcome:
        return synthetic_outcome(seed, request.case, request.department, SYNTHETIC_PASS)

    return run


def matrix_executor(matrix: ScoreMatrix) -> Executor:
    def run(world: World, request: Run) -> Outcome:
        found = matrix_outcome(
            matrix, world.seed, request.case, request.agent, request.department, request.task_id
        )
        if found is None:
            raise TownError(
                f"the matrix has no attempt of {request.agent}'s class on "
                f"{request.department} task {request.task_id}"
            )
        return found

    return run


def usage_totals(summary: EpisodeSummary | None) -> UsageTotals | None:
    """An episode's token usage summed over its model roles."""
    if summary is None:
        return None
    found: UsageTotals | None = None
    for usage in summary.usage:
        found = add_usage(
            found,
            UsageTotals(
                calls=usage.calls,
                input_tokens=usage.input_tokens,
                cached_input_tokens=usage.cached_input_tokens,
                output_tokens=usage.output_tokens,
            ),
        )
    return found


def outcome_of(plan: EpisodePlan, executed: Executed, case: str, policy: RewardPolicy) -> Outcome:
    """A live episode as the engine's outcome: its grade, minutes, handoff and tokens."""
    record, report = executed.record, executed.report
    graded, _ = closing_payloads(
        plan,
        episode_id=executed.episode_id,
        report=report,
        termination=record.termination,
        governed=executed.governed,
        trajectory=executed.trajectory,
    )
    messages = sum(1 for t in record.transcript if isinstance(t, Message) and t.role != "system")
    return Outcome(
        passed=report.outcome == "pass",
        minutes=episode_minutes(messages, len(record.calls)),
        termination=record.termination,
        handed_off=record_handed_off(record, policy),
        usage=usage_totals(executed.summary),
        episode_id=executed.episode_id,
        graded=graded.model_copy(update={"case": case}),
        failed_checks=tuple(c.name for c in graded.checks if not c.passed),
        reward_basis=graded.basis or ("DB",),
        # Design note 071: the episode's time and token cost, copied onto its completion.
        seconds=executed.seconds,
        cost_usd=executed.cost_usd,
    )


def live_executor(
    settings: Settings,
    services: Registry,
    floor: Floor,
    run_dir: Path,
    client: Callable[[], httpx.Client] | None = None,
    counterpart: Callable[[Run], str] = lambda _: "simulator",
) -> Executor:
    """Each case as a real episode: env session, rollout worker, grader (note 031)."""
    policy = reward_handoffs(settings)
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))

    def run(_: World, request: Run) -> Outcome:
        plan = plan_episode(settings.workspace, request.department, request.task_id, request.agent)
        if isinstance(plan, Problem):
            raise TownError(plan.render())
        profile = floor.profiles.get(request.agent)
        act = rollout_agent(
            settings, services, plan, floor.contexts.get(request.agent), profile=profile
        )
        with connect() as http:
            executed = execute_episode(
                settings,
                services,
                http,
                plan=plan,
                seed=request.seed,
                run_dir=run_dir,
                act=act,
                counterpart=counterpart(request),
                governed=settings.transport == "gateway",
                retrieval=profile.settings.retrieval if profile else None,
            )
        if transient_summary(executed.summary):
            raise TransientError(f"the rollout could not reach its services: {executed.summary}")
        return outcome_of(plan, executed, request.case, policy)

    return run


# --- Planners ---------------------------------------------------------------------------


def rule_planner(request: PlanRequest) -> PlanReply:
    return PlanReply(blocks=rule_plan(request.view), planner="rule")


def model_planner(
    settings: Settings,
    services: Registry,
    client: Callable[[], httpx.Client] | None = None,
) -> Planner:
    """The agent's planning role through the rollout worker (note 033)."""
    cards = {a.id: a.role_card for a in settings.workspace.agents}
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(300, connect=10)))

    def plan(request: PlanRequest) -> PlanReply:
        role = f"agent.{request.agent}.plan"
        try:
            endpoint = resolve(settings, role)
        except EpisodeError as error:
            return PlanReply(reason=str(error)[:300], planner=role)
        body = {
            "view": request.view.model_dump(mode="json"),
            "role_card": cards.get(request.agent, ""),
            "model": endpoint.model_dump(mode="json"),
        }
        try:
            with connect() as http:
                response = http.post(f"{services.services['rollout'].url}/plans", json=body)
        except httpx.HTTPError as error:
            return PlanReply(reason=f"planner unreachable: {error}"[:300], planner=role)
        if response.status_code != 200:
            return PlanReply(reason=f"planner answered {response.status_code}", planner=role)
        return PlanReply.model_validate(response.json())

    return plan


# --- Running days -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TownResult:
    run_id: str
    events: int
    days: int


def register_contexts(settings: Settings, log: Held, floor: Floor) -> None:
    for context in floor.contexts.values():
        if context is None:
            continue
        put_context(artefact_store(settings), context)
        event = registration(log.read(), context)
        if event is not None:
            log.append(event, TOWN, datetime.now(UTC))


def start_run(settings: Settings, town: TownRun, log: Held) -> None:
    if log.read():
        return
    log.append(
        floor_run_started(settings.workspace, town.run_id, settings.profile, town.seed),
        TOWN,
        datetime.now(UTC),
    )
    if town.experiment is not None:
        log.append(town.experiment, TOWN, datetime.now(UTC))


class Interrupted(Exception):  # noqa: N818 - a stop, not an error
    """The run stopped at a step boundary, or could not reach its services: it resumes from
    its log when run again (note 036). The CLI exits with 75."""


def run_town(
    settings: Settings,
    town: TownRun,
    floor: Floor,
    executor: Executor,
    planner: Planner = rule_planner,
    *,
    stop: Callable[[], bool] = lambda: False,
    sleep: Callable[[float], None] = time.sleep,
    notify: Callable[[str], None] = lambda _: None,
) -> TownResult:
    """Bring the town run to `town.days` ended days, resuming whatever its log holds: a day
    left open is rebuilt by replay, its missing events appended and its pending requests
    asked again (note 036). Every input is recorded before the events it causes."""
    routing = load_routing(settings.root / settings.workspace.habitat.constitution)
    with held_log(stores_of(settings), town.run_id) as log:
        start_run(settings, town, log)
        register_contexts(settings, log, floor)

        def record(emit: Emit) -> None:
            payload: Payload = emit.payload
            log.append(payload, GRADER if emit.actor == "grader" else TOWN, datetime.now(UTC))
            if isinstance(payload, EpisodeCompleted):
                # Note 061: a handed-off case, a sampled review or a tamper alarm raises its
                # request between the engine's events; the replay skips them.
                raise_due(log, routing)

        def answer(world: World, request: Request) -> Input:
            match request:
                case Run():
                    outcome = retrying(lambda: executor(world, request), sleep=sleep, notify=notify)
                    given: Input = Resolved(case=request.case, outcome=outcome)
                case PlanRequest(agent=agent, trigger=trigger):
                    reply = retrying(lambda: planner(request), sleep=sleep, notify=notify)
                    given = Planned(agent=agent, trigger=trigger, reply=reply)
            log.append(recorded(given, world.clock), TOWN, datetime.now(UTC))
            return given

        resumed = resume(log.read())
        if isinstance(resumed, tuple):
            raise TownError(f"cannot resume {town.run_id}: {resumed[0].render()}")
        for emit in resumed.missing:
            record(emit)
        raise_due(log, routing)
        ended = resumed.ended
        try:
            if resumed.world is not None:
                world, _ = drive(
                    Step(world=resumed.world, requests=resumed.pending), answer, record, stop=stop
                )
                if not world.ended:
                    raise Interrupted(f"{town.run_id} stopped on day {world.day}")
                ended += 1
            while ended < town.days:
                record_, memories = carried_over(log.read())
                opened = open_day(
                    seed=town.seed,
                    regime=town.regime,
                    executor=town.executor,
                    settings=town.floor,
                    layout=workspace_layout(settings.workspace),
                    departments=tuple(d.id for d in settings.workspace.org.departments),
                    tasks=floor.tasks,
                    agents=floor.agents,
                    day=_days(log) + 1,
                    clock=next_morning(_clock(log)) if _days(log) else 0,
                    record=record_,
                    memories=memories,
                    matrix=matrix_id(town.matrix) if town.matrix else None,
                )
                world, _ = drive(opened, answer, record, stop=stop)
                if not world.ended:
                    raise Interrupted(f"{town.run_id} stopped on day {world.day}")
                ended += 1
        except TransientError as error:
            log.verify()
            raise Interrupted(f"{town.run_id}: {error}") from error
        log.verify()
        return TownResult(run_id=town.run_id, events=len(log.read()), days=ended)


def _days(log: Held) -> int:
    return sum(1 for e in log.read() if isinstance(e.payload, DayStarted))


def _clock(log: Held) -> int:
    return max(
        (e.payload.minute for e in log.read() if isinstance(e.payload, ClockAdvanced)), default=0
    )


def replay_check(log: Log) -> str | None:
    """None when the engine reproduces every logged event of every day from the run's
    recorded inputs, else the first problem (note 036)."""
    problems = verify_run(log)
    return problems[0].render() if problems else None


def load_matrix(path: Path) -> ScoreMatrix:
    return ScoreMatrix.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
