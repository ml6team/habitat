"""Run cards: what each run in the data volume is and what it found (design note 055,
amendment of 21 Oct 2026).

The Overview opens with the workspace's experiment runs. A card is a pure projection of one
run's log: its kind read from the log first (a layer experiment's plan, a comparison's or a
configuration frontier's registration, a day on the floor), then from its id (the account of
a baseline version's condition, a dev run's prefix); its graded episodes and passes; and for
a layer experiment its report's arms, spend and stop, for a comparison its pinned baseline
version and each layer's decision. Control's shell lists the runs and caches the cards.
"""

import itertools
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Final, Literal

from pydantic import AwareDatetime, Field

from .baseline import BaselineRef
from .comparison import fold_comparison
from .dev import DEV_RUN_PREFIX
from .domain import Value
from .events import (
    AgentLoopFinished,
    AttemptProposed,
    ChainResumed,
    ComparisonRegistered,
    ConfigurationFrontierRegistered,
    DayStarted,
    DepartmentRef,
    Envelope,
    EpisodeAborted,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    EvaluationScored,
    LabPlanned,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    RunStarted,
    ScenariosRan,
)
from .judging import COMPLETION, QUALITY
from .lab_report import LabReport, lab_report
from .lab_types import LAB_LAYERS, ArmStats, ScenariosPurpose
from .names import workspace_name
from .phases import loop_name
from .scenarios_report import PlayedLine
from .scorecard import Judged, Scorecard, scorecard

RunKind = Literal["experiment", "comparison", "frontier", "baseline", "dev", "floor", "run"]


class RunArm(Value):
    """A layer experiment's arm on its panel: the baseline it started from or its final."""

    label: Literal["baseline", "final"]
    episodes: int = Field(ge=0)
    passes: int = Field(ge=0)
    rate: float = Field(ge=0, le=1)
    # Design note 138 §8 (B138.25): the arm's tokens (the team's) and seconds an episode, so a
    # card shows the configuration in effect, never the run's pool of episodes.
    tokens_per_episode: float | None = None
    seconds_per_episode: float | None = None


class LayerDecision(Value):
    """A comparison's stop for one layer, with the numbers it rests on (note 105)."""

    layer: str
    decision: str
    tasks: int = Field(ge=0)
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)


class UnitActivity(Value):
    """One department's share of a run (note 055 amendment of 21 Oct 2026, late night,
    B055.26): its agents in the order first seen, its graded episodes and passes, the turns
    and tool calls of the episodes that recorded them (`counted`), and the journeys its
    episodes were visits of."""

    department: str
    agents: tuple[str, ...] = ()
    episodes: int = Field(default=0, ge=0)
    passes: int = Field(default=0, ge=0)
    turns: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    counted: int = Field(default=0, ge=0)
    journeys: int = Field(default=0, ge=0)


def units(log: Log) -> tuple[UnitActivity, ...]:
    """B055.26: each department the log's episodes played, in the order first played."""
    agents: dict[str, dict[str, None]] = {}
    journeys: dict[str, set[str]] = {}
    found: dict[str, UnitActivity] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, EpisodeStarted):
            agents.setdefault(payload.department, {})[payload.agent] = None
            if payload.journey is not None:
                journeys.setdefault(payload.department, set()).add(payload.journey)
            found.setdefault(payload.department, UnitActivity(department=payload.department))
        elif isinstance(payload, EpisodeCompleted):
            unit = found.get(payload.department, UnitActivity(department=payload.department))
            counted = payload.turns is not None and payload.tool_calls is not None
            found[payload.department] = unit.model_copy(
                update={
                    "episodes": unit.episodes + 1,
                    "passes": unit.passes + int(payload.passed),
                    "turns": unit.turns + (payload.turns or 0),
                    "tool_calls": unit.tool_calls + (payload.tool_calls or 0),
                    "counted": unit.counted + int(counted),
                }
            )
    return tuple(
        unit.model_copy(
            update={
                "agents": tuple(agents.get(department, {})),
                "journeys": len(journeys.get(department, set())),
            }
        )
        for department, unit in found.items()
    )


class StoreVisits(Value):
    """Design note 144 §7a (B144.25): one store's visits in a run of the processes: the agents
    that served them in the order first seen, how many passed, its located failures by kind,
    and its hand-overs and misroutes."""

    store: str
    agents: tuple[str, ...] = ()
    visits: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    failures: dict[str, int] = Field(default_factory=dict[str, int])
    handovers: int = Field(default=0, ge=0)
    misroutes: int = Field(default=0, ge=0)


class ProcessesScorecard(Value):
    """Design note 144 §7a (B144.24, B144.25): a run of the processes a scenarios loop started
    from or played, scored by unit over its visits' episodes only, never an environment
    search's rollout or a screen's ask: why it was played, its layout, the runs holding its
    episodes (a start's are its source's), its journeys passed, each store's visits, and each
    store's activity and scorecard."""

    purpose: ScenariosPurpose
    layout: str
    runs: tuple[str, ...] = ()
    journeys: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    stores: tuple[StoreVisits, ...] = ()
    units: tuple[UnitActivity, ...] = ()
    scorecards: tuple[Scorecard, ...] = ()


def _visit_episodes(log: Iterable[Envelope], episodes: frozenset[str]) -> list[Envelope]:
    """The envelopes of the named episodes alone."""
    found: list[Envelope] = []
    for envelope in log:
        named: object = getattr(envelope.payload, "episode_id", None)
        if isinstance(named, str) and named in episodes:
            found.append(envelope)
    return found


def processes_scorecard(ran: ScenariosRan, logs: Mapping[str, Log]) -> ProcessesScorecard:
    """B144.25: a run of the processes scored over the episodes its visits name, read from
    the runs holding them (`logs`, by run); a visit whose run is not among them counts in its
    store's visits but not in its scorecard."""
    visits = [v for j in ran.journeys for v in j.visits]
    episodes = frozenset(v.episode for v in visits)
    runs = tuple(dict.fromkeys(v.run for v in visits))
    started = next(
        (e for run in runs for e in logs.get(run, ()) if isinstance(e.payload, RunStarted)), None
    )
    if started is not None and isinstance(started.payload, RunStarted):
        # Every visited store is a scope of the scorecard, though the run started without it.
        named = {d.id for d in started.payload.departments}
        missing = tuple(
            DepartmentRef(id=store, name=store, domain=store)
            for store in dict.fromkeys(v.store for v in visits)
            if store not in named
        )
        if missing:
            departments = (*started.payload.departments, *missing)
            started = started.model_copy(
                update={"payload": started.payload.model_copy(update={"departments": departments})}
            )
    kept: list[Envelope] = [] if started is None else [started]
    kept.extend(e for run in runs for e in _visit_episodes(logs.get(run, ()), episodes))
    # Each envelope renumbered, so episodes from two runs never share a seq.
    envelopes: Log = tuple(e.model_copy(update={"seq": i}) for i, e in enumerate(kept))
    scores = scorecard(envelopes)
    stores: dict[str, StoreVisits] = {}
    agents: dict[str, dict[str, None]] = {}
    for visit in visits:
        unit = stores.get(visit.store, StoreVisits(store=visit.store))
        failures = dict(unit.failures)
        if visit.failure is not None:
            kind = visit.failure.turn.kind
            failures[kind] = failures.get(kind, 0) + 1
        for agent in visit.agents:
            agents.setdefault(visit.store, {})[agent] = None
        stores[visit.store] = unit.model_copy(
            update={
                "visits": unit.visits + 1,
                "passed": unit.passed + int(visit.outcome == "pass"),
                "failures": failures,
                "handovers": unit.handovers + visit.handovers,
                "misroutes": unit.misroutes + visit.misroutes,
            }
        )
    return ProcessesScorecard(
        purpose=ran.purpose,
        layout=ran.layout,
        runs=runs,
        journeys=len(ran.journeys),
        passed=sum(j.outcome == "pass" for j in ran.journeys),
        stores=tuple(
            unit.model_copy(update={"agents": tuple(agents.get(store, {}))})
            for store, unit in stores.items()
        ),
        units=units(envelopes),
        scorecards=tuple(c for c in scores.departments if c.id in stores),
    )


def visit_runs(log: Log) -> tuple[str, ...]:
    """Design note 144 §7a: the runs holding the episodes of a finished scenarios loop's runs
    of the processes, in the order first named; none while the loop runs, since its scorecard
    comes when it ends (B144.24)."""
    if not any(isinstance(e.payload, AgentLoopFinished) for e in log):
        return ()
    return tuple(
        dict.fromkeys(
            v.run
            for e in log
            if isinstance(e.payload, ScenariosRan)
            for j in e.payload.journeys
            for v in j.visits
        )
    )


PROCESSES_ORDER: tuple[ScenariosPurpose, ...] = ("start", "after", "repeat", "checkpoint")


def loop_processes(
    run: str, log: Log, sources: Mapping[str, Log]
) -> tuple[ProcessesScorecard, ...]:
    """B144.24: a scenarios loop's runs of the processes, each scored by unit: its start
    (from the run it was copied from, when `sources` holds it), its run after an adoption, the
    repeat without a withdrawn change, and the checkpoint. The latest of each purpose."""
    logs = {**sources, run: log}
    latest = {e.payload.purpose: e.payload for e in log if isinstance(e.payload, ScenariosRan)}
    return tuple(
        processes_scorecard(latest[purpose], logs)
        for purpose in PROCESSES_ORDER
        if purpose in latest
    )


class LoopCard(Value):
    """Design note 140 §2 (B140.1, B140.2): a learning loop's face: its name, whether it is
    running, whether it adopted, the step whose measurement adopted its change (or a failed
    validation's), that measurement's gain, interval and detectable gain, its finding, and its
    minutes and episodes. Nothing here is pooled over the loop's episodes."""

    loop: int
    layer: str | None
    name: str
    running: bool
    adopted: bool | None = None
    measured_by: int | None = None
    measured_phase: str | None = None
    gain: float | None = None
    low: float | None = None
    high: float | None = None
    detectable: float | None = None
    finding: str | None = None
    minutes: float | None = None
    episodes: int | None = None
    # Design note 143: the agent a loop over the scenarios changes and its store; omitted
    # otherwise.
    agent: str | None = Field(default=None, exclude_if=lambda v: v is None)
    store: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 144 §7a (B144.24): a finished scenarios loop's runs of the processes, each
    # scored by unit over its visits' episodes; omitted otherwise.
    processes: tuple[ProcessesScorecard, ...] = Field(default=(), exclude_if=lambda v: not v)
    # B144.24: while a scenarios loop runs, what it plays now; omitted otherwise.
    now: "InFlight | None" = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 144 §6: the run that recorded the chain's stop, which plays the environment
    # pass and the final checkpoint, not a learning loop; omitted otherwise.
    stop: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 144 §9 (B144.34, B144.35): what the run played beyond a loop's steps, a line
    # each (the stop's run's every step, a checkpoint); omitted when nothing.
    played: tuple[PlayedLine, ...] = Field(default=(), exclude_if=lambda v: not v)


class RunCard(Value):
    run: str
    kind: RunKind
    workspace: str | None = None
    profile: str | None = None
    started: AwareDatetime | None = None
    last: AwareDatetime | None = None
    events: int = Field(ge=0)
    episodes: int = Field(ge=0)
    passed: int = Field(ge=0)
    experiment: str | None = None
    seed: int | None = None
    baseline: BaselineRef | None = None
    # The environments the run is for: those its plan or registration names, else those its
    # episodes played, in the order first played (note 055, 21 Oct 2026).
    departments: tuple[str, ...] = ()
    # Note 062's scorecard: the whole run's, and each department's (the card's face, B055.19).
    scorecard: Scorecard
    scorecards: tuple[Scorecard, ...] = ()
    # Note 055 amendment of 21 Oct 2026 (late night): each unit the run played (B055.26).
    units: tuple[UnitActivity, ...] = ()
    arms: tuple[RunArm, ...] = ()
    decisions: tuple[LayerDecision, ...] = ()
    spend_usd: float | None = None
    stop: str | None = None
    # Design note 140: a phased learning loop's face; omitted for every other run.
    loop: LoopCard | None = Field(default=None, exclude_if=lambda v: v is None)
    # B143.39: a baseline condition's run while an episode it started has not ended (its log
    # records no end of its own); omitted otherwise.
    measuring: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 144 §9 (B144.34): a seed job the chain's stop ended before it played, with
    # its stop line; it has no loop's face and is no learning loop. Omitted otherwise.
    not_played: str | None = Field(default=None, exclude_if=lambda v: v is None)


def measuring(log: Log) -> bool:
    """B143.39: whether a run has started an episode that has not ended."""
    started = {e.payload.episode_id for e in log if isinstance(e.payload, EpisodeStarted)}
    ended = {
        e.payload.episode_id
        for e in log
        if isinstance(e.payload, (EpisodeCompleted, EpisodeAborted))
    }
    return bool(started - ended)


class RunsView(Value):
    """`/api/runs`: every run, the one changed last first, and the run the app follows."""

    following: str | None = None
    runs: tuple[RunCard, ...] = ()


def _arm(label: Literal["baseline", "final"], stats: ArmStats | None) -> tuple[RunArm, ...]:
    if stats is None:
        return ()
    return (
        RunArm(
            label=label,
            episodes=stats.episodes,
            passes=stats.passes,
            rate=stats.rate,
            tokens_per_episode=stats.tokens_per_episode,
            seconds_per_episode=stats.seconds_per_episode,
        ),
    )


def _kind(run: str, log: Log, accounts: dict[str, BaselineRef]) -> RunKind:
    payloads = [e.payload for e in log]
    if any(isinstance(p, LabPlanned) for p in payloads):
        return "experiment"
    if any(isinstance(p, ComparisonRegistered) for p in payloads):
        return "comparison"
    if any(isinstance(p, ConfigurationFrontierRegistered) for p in payloads):
        return "frontier"
    if run in accounts:
        return "baseline"
    if run.startswith(DEV_RUN_PREFIX):
        return "dev"
    if any(isinstance(p, DayStarted) for p in payloads):
        return "floor"
    return "run"


def _played(log: Log) -> tuple[str, ...]:
    """The departments the log's episodes played, in the order first played."""
    return tuple(
        dict.fromkeys(
            e.payload.department
            for e in log
            if isinstance(e.payload, (EpisodeStarted, EpisodeGraded))
        )
    )


def run_card(
    run: str,
    log: Log,
    accounts: dict[str, BaselineRef],
    sources: Mapping[str, Log] | None = None,
) -> RunCard:
    """The card of the run `run` from its log alone, and the accounts of baseline versions'
    conditions (`baseline_accounts`) to recognise a measurement (B055.12, B055.13). Design
    note 144 §7a: `sources`, the logs of the runs `visit_runs` names, for a finished
    scenarios loop's scorecards by unit."""
    kind = _kind(run, log, accounts)
    started = next((e.payload for e in log if isinstance(e.payload, RunStarted)), None)
    graded = [e.payload for e in log if isinstance(e.payload, EpisodeGraded)]
    scores = scorecard(log)
    card = RunCard(
        run=run,
        kind=kind,
        workspace=workspace_name(started.workspace) if started is not None else None,
        profile=started.profile if started is not None else None,
        started=log[0].at if log else None,
        last=log[-1].at if log else None,
        events=len(log),
        episodes=len(graded),
        passed=sum(1 for g in graded if g.outcome == "pass"),
        baseline=accounts.get(run) if kind == "baseline" else None,
        departments=_played(log),
        scorecard=scores.environment,
        scorecards=scores.departments,
        units=units(log),
        measuring=kind == "baseline" and measuring(log),
    )
    if kind == "experiment":
        report = lab_report(log)
        if report is None:
            return card
        arms = (*_arm("baseline", report.baseline), *_arm("final", report.final))
        loop = _loop_card(report, log)
        if loop is not None and report.scenarios is not None:
            processes = loop_processes(run, log, sources or {})
            loop = loop.model_copy(update={"processes": processes}) if processes else loop
        if loop is not None:
            # B140.1, B140.2: a loop's arms are its adopting measurement's, or none.
            measured = next((s for s in report.steps if s.step == loop.measured_by), None)
            arms = (
                (*_arm("baseline", measured.incumbent), *_arm("final", measured.candidate))
                if measured is not None
                else ()
            )
        return card.model_copy(
            update={
                "experiment": report.experiment,
                "seed": report.seed,
                "departments": report.departments,
                "arms": arms,
                "spend_usd": report.spent.usd,
                "stop": report.stop_text,
                "loop": loop,
                "not_played": report.scenarios.not_played if report.scenarios else None,
            }
        )
    if kind == "comparison":
        state = fold_comparison(log)
        pinned = state.registration.baseline if state.registration is not None else None
        registered = state.registered
        spec = state.registration.spec if state.registration is not None else {}
        department = spec.get("department")
        return card.model_copy(
            update={
                "departments": (department,) if isinstance(department, str) else card.departments,
                "experiment": registered.experiment if registered is not None else None,
                "seed": registered.seed if registered is not None else None,
                "baseline": None
                if pinned is None
                else BaselineRef(baseline=pinned.name, version=pinned.version),
                "decisions": tuple(
                    LayerDecision(
                        layer=stop.layer,
                        decision=stop.decision,
                        tasks=stop.tasks,
                        wins=stop.wins,
                        losses=stop.losses,
                    )
                    for stop in state.stops.values()
                ),
            }
        )
    if kind == "frontier":
        registered_frontier = next(
            e.payload for e in log if isinstance(e.payload, ConfigurationFrontierRegistered)
        )
        return card.model_copy(
            update={
                "experiment": registered_frontier.experiment,
                "seed": registered_frontier.seed,
                "departments": tuple(
                    dict.fromkeys(a.department for a in registered_frontier.agents)
                ),
            }
        )
    return card


# Design note 144 §6: what the run that recorded the chain's stop plays; §9 (B144.30): no
# environment pass follows the stop, so a stop's run that searched no store plays the final
# checkpoint alone and is titled by it.
AFTER_THE_STOP: Final = "After the stop: the environment pass and the final checkpoint"
AFTER_THE_STOP_CHECKPOINT: Final = "After the stop: the final checkpoint"


def _scenarios_card(report: LabReport, log: Log) -> LoopCard | None:
    """Design note 143: a loop over the scenarios' face: its name by its agent, whether it is
    running, whether it adopted, its finding, minutes and episodes."""
    found = report.scenarios
    # Design note 144 §9 (B144.34): a seed job the chain's stop ended is no learning loop, so
    # it has no loop's face; its card says it was not played.
    if found is None or found.not_played is not None:
        return None
    # Design note 144 (B144.17, B144.34): the run that recorded the stop runs until it records
    # its own end, after its steps and the final checkpoint, never between two of them.
    stop = found.chain.text if found.chain is not None else None
    after_stop = found.chain is not None and not found.agent
    finished = (
        found.finding is not None
        or found.stopped is not None
        or (after_stop and report.stop is not None)
    )
    number = found.loop or 1
    flight = None if finished else in_flight(log)
    searched = any(
        isinstance(e.payload, (LabStepStarted, LabStepped)) and e.payload.layer == "environment"
        for e in log
    )
    name = (
        (AFTER_THE_STOP if searched else AFTER_THE_STOP_CHECKPOINT)
        if after_stop
        else found.name or f"Learning loop {number}"
    )
    return LoopCard(
        loop=number, layer=None, name=name, stop=after_stop,
        running=flight is not None or (after_stop and not finished), now=flight,
        adopted=bool(found.adopted) if finished else None,
        finding=found.finding or found.stopped or stop,
        minutes=found.minutes if finished else None,
        episodes=found.episodes if finished else None, agent=found.agent, store=found.store,
        played=found.played,
    )  # fmt: skip


def _loop_card(report: LabReport, log: Log) -> LoopCard | None:
    """A phased loop's face from its report (design note 140 §2); none for other schedules."""
    if report.scenarios is not None:
        return _scenarios_card(report, log)
    if report.schedule != "phases":
        return None
    plan = report.plan
    phase = report.phases[0] if report.phases else None
    now = in_flight(log)
    # B140.7: before its plan a loop is numbered by its place in the chain and named by the
    # layer its diagnosis runs for.
    early = now.layer if now is not None and now.layer in LAB_LAYERS else None
    layer = phase.layer if phase is not None else (plan.phase if plan is not None else early)
    chained = report.carried.iteration if report.carried is not None else 1
    number = phase.loop if phase is not None else (plan.loop if plan is not None else chained)
    measured = phase.measured_by if phase is not None else None
    step = next((s for s in report.steps if s.step == measured), None)
    # B140.1: a gain only with the measurement behind it (an older loop's end recorded its best
    # branch's, which measured no adoption).
    figures = phase if phase is not None and measured is not None else None
    return LoopCard(
        loop=number,
        layer=layer,
        name=loop_name(number, layer),
        running=phase is None and now is not None,
        adopted=(phase.adopted_by is not None) if phase is not None else None,
        measured_by=measured,
        measured_phase=step.phase if step is not None else None,
        gain=figures.gain if figures is not None else None,
        low=figures.low if figures is not None else None,
        high=figures.high if figures is not None else None,
        detectable=phase.detectable if phase is not None else None,
        finding=phase.finding if phase is not None else None,
        minutes=phase.minutes if phase is not None else None,
        episodes=phase.episodes if phase is not None else None,
    )


# --- The judges' scores per agent configuration (note 055, B055.23) ------------------------


class ConfigurationJudged(Value):
    """One agent configuration in a run, as its episodes' starts record it, with the judges'
    mean score per rubric over the episodes they scored. Advisory: it decides nothing."""

    agent: str
    context: str | None = None
    harness: str | None = None
    model: str | None = None
    model_option: str | None = None
    model_options: dict[str, str] = Field(default_factory=dict[str, str])
    episodes: int = Field(ge=0)
    completion: Judged
    quality: Judged


def _rubric(scores: dict[tuple[str, str], float], episodes: list[str], rubric: str) -> Judged:
    """The judges' mean score on `rubric` over the episodes they scored."""
    found = [scores[(e, rubric)] for e in episodes if (e, rubric) in scores]
    return Judged(mean=sum(found) / len(found) if found else None, judged=len(found))


def judged_configurations(log: Log) -> tuple[ConfigurationJudged, ...]:
    """Each configuration the run's episodes started with, in the order first started, with
    its episodes and the judges' scores on them (B055.23). A score for an episode the log never
    started counts under no configuration; a later score of an episode and rubric replaces an
    earlier one, as in the scorecard."""
    starts: dict[str, tuple[object, ...]] = {}
    keys: dict[tuple[object, ...], EpisodeStarted] = {}
    scores: dict[tuple[str, str], float] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as p:
                key = (
                    p.agent, p.context, p.harness, p.model, p.model_option,
                    tuple(sorted(p.model_options.items())),
                )  # fmt: skip
                # A floor episode may start without an id: it counts, and no score can name it.
                starts[p.episode_id or f"seq:{envelope.seq}"] = key
                keys.setdefault(key, p)
            case EvaluationScored() as p:
                scores[(p.episode_id, p.rubric)] = p.score
            case _:
                pass
    found: list[ConfigurationJudged] = []
    for key, first in keys.items():
        episodes = [episode for episode, of in starts.items() if of == key]

        found.append(
            ConfigurationJudged(
                agent=first.agent,
                context=first.context,
                harness=first.harness,
                model=first.model,
                model_option=first.model_option,
                model_options=dict(first.model_options),
                episodes=len(episodes),
                completion=_rubric(scores, episodes, COMPLETION),
                quality=_rubric(scores, episodes, QUALITY),
            )
        )
    return tuple(found)


# --- Design note 135: a run's agents with measurements -------------------------------------


class AgentLine(Value):
    """One agent of a run that held a seat in at least one of its completed episodes: the
    episodes it took part in and how many of them passed (a team's outcome is the team's),
    its own tokens and the episodes' seconds, per episode, and the handovers it gave and
    received (note 133)."""

    agent: str
    episodes: int = Field(ge=1)
    passes: int = Field(ge=0)
    rate: float = Field(ge=0, le=1)
    tokens_per_episode: float | None
    seconds_per_episode: float | None
    opened: int = Field(ge=0)
    handovers_given: int = Field(default=0, ge=0)
    handovers_received: int = Field(default=0, ge=0)


def run_agents(
    log: Iterable[Envelope], only: frozenset[str] | None = None
) -> tuple[AgentLine, ...]:
    """B135.1, B135.3: every agent seated in a completed episode, in the order first seen; an
    episode recorded before seats counts for the agent that opened it. With `only` (B138.25),
    the episodes it names alone: a layer run's configuration in effect."""
    seen: dict[str, dict[str, float]] = {}
    for envelope in log:
        done = envelope.payload
        if not isinstance(done, EpisodeCompleted):
            continue
        if only is not None and done.episode_id not in only:
            continue
        seats = done.seats or (done.agent,)
        for index, agent in enumerate(dict.fromkeys(seats)):
            row = seen.setdefault(
                agent,
                {"episodes": 0, "passes": 0, "tokens": 0, "timed": 0, "tokened": 0,
                 "seconds": 0.0, "opened": 0, "given": 0, "received": 0},
            )  # fmt: skip
            row["episodes"] += 1
            row["passes"] += 1 if done.passed else 0
            row["opened"] += 1 if index == 0 else 0
            tokens = (
                done.agent_tokens.get(agent)
                if done.seats
                else (done.usage.tokens if done.usage is not None else None)
            )
            if tokens is not None:
                row["tokens"] += tokens
                row["tokened"] += 1
            if done.seconds is not None:
                row["seconds"] += done.seconds
                row["timed"] += 1
        for giver, taker in itertools.pairwise(seats):
            seen[giver]["given"] += 1
            seen[taker]["received"] += 1
    return tuple(
        AgentLine(
            agent=agent,
            episodes=int(row["episodes"]),
            passes=int(row["passes"]),
            rate=row["passes"] / row["episodes"],
            tokens_per_episode=row["tokens"] / row["tokened"] if row["tokened"] else None,
            seconds_per_episode=row["seconds"] / row["timed"] if row["timed"] else None,
            opened=int(row["opened"]),
            handovers_given=int(row["given"]),
            handovers_received=int(row["received"]),
        )
        for agent, row in seen.items()
    )


class InFlight(Value):
    """Design note 135: what a layer run is playing since its last recorded step: the layer
    and step its round names (`lab-s<seed>-<step>-<layer>`), the model option its episodes run
    on, and the episodes started, completed and passed since. Design note 138 §8: from the
    step's `LabStepStarted`, its attempt of those planned, the candidate in words, the panel
    items it may play, when it started, and the episodes aborted."""

    layer: str
    step: int | None = None
    option: str | None = None
    round: str | None = None
    started: int = Field(ge=0)
    completed: int = Field(ge=0)
    passed: int = Field(default=0, ge=0)
    label: str | None = None
    attempt: int | None = None
    of: int | None = None
    items: int | None = None
    since: AwareDatetime | None = None
    aborted: int = Field(default=0, ge=0)
    # Design note 140 §3 (B140.10): a confirmation or a validation, and the steps it combines.
    phase: str | None = Field(default=None, exclude_if=lambda v: v is None)
    combines: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    # B140.37: a running intervention's proposal, so its page shows its aim and change while
    # its panel plays: the analysis's aim and pattern, the surface and the change in lines.
    aim: str | None = Field(default=None, exclude_if=lambda v: v is None)
    pattern: str | None = Field(default=None, exclude_if=lambda v: v is None)
    surface: str | None = Field(default=None, exclude_if=lambda v: v is None)
    lines: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 143: the agent the running step changes; omitted otherwise.
    agent: str | None = Field(default=None, exclude_if=lambda v: v is None)


# B144.24: a scenarios loop's card names what it plays now, defined after the card.
LoopCard.model_rebuild()
RunCard.model_rebuild()
RunsView.model_rebuild()


def in_flight(log: Iterable[Envelope]) -> InFlight | None:
    """The step after the last recorded one, read from its `LabStepStarted` and the episodes
    it started; none before any starts or once the run has stopped."""
    started: list[EpisodeStarted] = []
    completed = passed = aborted = 0
    stopped = False
    begun: LabStepStarted | None = None
    since: datetime | None = None
    proposed: dict[tuple[int, int], AttemptProposed] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, AttemptProposed):
            proposed[(payload.step, payload.attempt)] = payload
        elif isinstance(payload, LabStepped):
            started, completed, passed, aborted, begun, since = [], 0, 0, 0, None, None
        elif isinstance(payload, LabStepStarted):
            started, completed, passed, aborted = [], 0, 0, 0
            begun, since = payload, envelope.at
        elif isinstance(payload, LabStopped):
            stopped = True
        elif isinstance(payload, ChainResumed):
            # Design note 159 (B159.47): a run resumed after its chain's stop plays again.
            stopped = False
        elif isinstance(payload, EpisodeStarted):
            started.append(payload)
        elif isinstance(payload, EpisodeCompleted):
            completed += 1
            passed += payload.passed
        elif isinstance(payload, EpisodeAborted):
            aborted += 1
    if stopped or (not started and begun is None):
        return None
    if begun is not None:
        found = (
            proposed.get((begun.step, begun.attempt))
            if begun.attempt is not None and begun.phase is None
            else None
        )
        return InFlight(
            layer=begun.layer,
            step=begun.step,
            option=begun.option,
            started=len(started),
            completed=completed,
            passed=passed,
            label=begun.label,
            attempt=begun.attempt,
            of=begun.of,
            items=begun.items,
            since=since,
            aborted=aborted,
            phase=begun.phase,
            combines=begun.combines,
            aim=found.aim if found is not None else None,
            pattern=found.analysis.pattern if found and found.analysis else None,
            surface=found.surface if found is not None else None,
            lines=found.lines if found is not None else (),
            agent=begun.agent,
        )
    last = started[-1]
    named = next(
        (s.round for s in reversed(started) if s.round and s.round.startswith("lab-s")), None
    )
    layer, step = "panel", None
    if named is not None:
        parts = named.split("-")
        if len(parts) >= 4 and parts[2].isdigit():
            step, layer = int(parts[2]), parts[3]
    elif last.model_option is not None:
        layer = "model"
    return InFlight(
        layer=layer,
        step=step,
        option=last.model_option,
        round=named,
        started=len(started),
        completed=completed,
        passed=passed,
    )
