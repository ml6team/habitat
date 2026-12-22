"""A learning loop over the environment's processes, as its pages and reports read it (design
note 143). Pure: folded from one loop's run log.

Its start (the run of the processes it builds on), the ranking that chose its agent, its plan,
its four steps with their screens, the runs of the processes it played (after an adoption,
repeated without a withdrawn change, the checkpoint), its finding and what it left in effect.
A run of the processes is reported in counts, never as a rate with an interval (the rule: "forget
about non-determinism or statistical significance" for the processes).
"""

from collections.abc import Sequence
from statistics import fmean

from pydantic import Field

from .domain import Value
from .events import (
    AgentLoopFinished,
    AgentsRanked,
    ChainStopped,
    EnvironmentSearched,
    ExperimentRunEnded,
    LabPlanned,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    LoopPlanned,
    MemoryUpdated,
    ModelsShortlisted,
    ScenariosRan,
)
from .experiment_memory import after_resume, resumed, standing_stop
from .lab_types import (
    AgentPieces,
    AgentRank,
    BreakCheck,
    JourneyRecord,
    LabLayer,
    LayoutCoverage,
    PredictionCheck,
    ScenariosPurpose,
    ScreenVerdict,
    StepOutcome,
)
from .scenarios import STEP_WORDS, check_text, loop_name, step_name, store_word

ADOPTED: frozenset[StepOutcome] = frozenset({"promoted", "promoted_efficiency"})


class ScenarioLine(Value):
    """One scenario's journey in a run of the processes, in counts: whether it passed, its
    visits passed of its visits, where it failed (each failed visit's store, agent and kind),
    its hand-overs and misroutes, and its seconds when it passed (time to successful
    resolution)."""

    scenario: str
    journey: str
    outcome: str
    passed_visits: int
    visits: int
    failed_at: tuple[str, ...] = ()
    handovers: int = 0
    misroutes: int = 0
    resolution_seconds: float | None = None


class ProcessesLine(Value):
    """A run of the processes: why it was played, its layout, every journey and its line in
    counts, the totals, and what an adoption's run settled and checked."""

    purpose: ScenariosPurpose
    layout: str
    journeys: tuple[JourneyRecord, ...]
    scenarios: tuple[ScenarioLine, ...]
    passed: int
    visits_passed: int
    visits: int
    handovers: int
    misroutes: int
    resolution_seconds: float | None = None
    seconds: float = 0.0
    source: str | None = None
    step: int | None = None
    breaks: tuple[BreakCheck, ...] = ()
    checks: tuple[PredictionCheck, ...] = ()
    withdrawn: tuple[int, ...] = ()


class StepRecordLine(Value):
    """One step of the loop (an option of the models step, or the change of another), its
    screen, and whether it was adopted."""

    step: int
    layer: LabLayer
    name: str
    label: str
    outcome: StepOutcome
    adopted: bool
    withdrawn: bool = False
    screen: ScreenVerdict | None = None
    reasons: tuple[str, ...] = ()
    minutes: float = 0.0
    attempt: int | None = None
    # Design note 144 §9 (B144.34): the store the step searched or changed: its search's
    # department, else its agent's store in the run's visits; omitted when unknown.
    store: str | None = Field(default=None, exclude_if=lambda v: v is None)


class PlayedLine(Value):
    """Design note 144 §9 (B144.34, B144.35): one thing a run played beyond a learning loop's
    steps, in words: in the run that recorded the chain's stop, each step ("environment, the
    Shop: nothing in its band"); in any run, its checkpoint on the evaluation layout in counts
    ("the final checkpoint: 1 of 7 visits, 0 of 3 journeys"). A step's line names its step."""

    text: str
    layer: LabLayer | None = Field(default=None, exclude_if=lambda v: v is None)
    step: int | None = Field(default=None, exclude_if=lambda v: v is None)


class ScenariosReport(Value):
    """B143.15, B143.19: one learning loop over the environment's processes."""

    loop: int | None = None
    agent: str | None = None
    store: str | None = None
    name: str | None = None
    ranks: tuple[AgentRank, ...] = ()
    reason: str = ""
    summary: str = ""
    start: ProcessesLine | None = None
    steps: tuple[StepRecordLine, ...] = ()
    after: ProcessesLine | None = None
    repeat: ProcessesLine | None = None
    checkpoint: ProcessesLine | None = None
    finding: str | None = None
    adopted: tuple[int, ...] = ()
    withdrawn: tuple[int, ...] = ()
    minutes: float = 0.0
    episodes: int = 0
    asks: int = 0
    in_effect: dict[str, AgentPieces] = Field(default_factory=dict[str, AgentPieces])
    # What each agent ran with at the loop's start, beside what it left in effect.
    started_with: dict[str, AgentPieces] = Field(default_factory=dict[str, AgentPieces])
    coverage: LayoutCoverage | None = None
    # The chain stopped at this loop (every agent set aside), and why; the step running now.
    stopped: str | None = None
    running: str | None = None
    # Design note 144: the chain's stop (B144.17, B144.18), the experiment memory as the loop
    # left it (§1), the models step's shortlist (B144.5) and the experiment's deadline (§6);
    # each omitted on a record without it, so a record from before note 144 reads as it did.
    chain: ChainStopped | None = Field(default=None, exclude_if=lambda v: v is None)
    memory: MemoryUpdated | None = Field(default=None, exclude_if=lambda v: v is None)
    shortlists: tuple[ModelsShortlisted, ...] = Field(default=(), exclude_if=lambda v: not v)
    until: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 144 §9 (B144.34): a seed job the chain's stop ended before it played, never a
    # learning loop, with its stop line; omitted otherwise. And what the run played beyond a
    # loop's steps (the stop's run's every step, any run's checkpoint); omitted when nothing.
    not_played: str | None = Field(default=None, exclude_if=lambda v: v is None)
    played: tuple[PlayedLine, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 159, step 3 (B159.72): the experiment's rate of verified learning after
    # this loop, in words; the report leads with it. Omitted on a record without it.
    rate: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Steps 4 and 5 (B159.96, B159.99): each experiment run this loop ended, its rate in
    # words, and the strategies' rates so far; omitted when the loop ended none.
    experiment_runs: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


def processes_line(run: ScenariosRan) -> ProcessesLine:
    """A run of the processes in counts."""
    lines: list[ScenarioLine] = []
    for journey in run.journeys:
        failed = tuple(
            f"{v.store}: {v.failure.agent} ({v.failure.turn.kind.replace('_', ' ')})"
            if v.failure is not None
            else f"{v.store}: {v.outcome}"
            for v in journey.visits
            if v.outcome != "pass"
        )
        lines.append(
            ScenarioLine(
                scenario=journey.scenario, journey=journey.journey, outcome=journey.outcome,
                passed_visits=sum(v.outcome == "pass" for v in journey.visits),
                visits=len(journey.visits), failed_at=failed,
                handovers=sum(v.handovers for v in journey.visits),
                misroutes=sum(v.misroutes for v in journey.visits),
                resolution_seconds=journey.seconds if journey.outcome == "pass" else None,
            )
        )  # fmt: skip
    resolved = [s.resolution_seconds for s in lines if s.resolution_seconds is not None]
    return ProcessesLine(
        purpose=run.purpose, layout=run.layout, journeys=run.journeys, scenarios=tuple(lines),
        passed=sum(j.outcome == "pass" for j in run.journeys),
        visits_passed=sum(s.passed_visits for s in lines),
        visits=sum(s.visits for s in lines),
        handovers=sum(s.handovers for s in lines), misroutes=sum(s.misroutes for s in lines),
        resolution_seconds=round(fmean(resolved), 1) if resolved else None,
        seconds=run.seconds, source=run.source, step=run.step, breaks=run.breaks,
        checks=run.checks, withdrawn=run.withdrawn,
    )  # fmt: skip


def _step_line(
    step: LabStepped, withdrawn: Sequence[int], store: str | None = None
) -> StepRecordLine:
    layer = step.layer if step.layer != "baseline" else "model"
    return StepRecordLine(
        step=step.step, layer=layer, name=step_name(layer),  # type: ignore[arg-type]
        label=step.label or step_name(layer),  # type: ignore[arg-type]
        outcome=step.outcome, adopted=step.outcome in ADOPTED and step.step not in withdrawn,
        withdrawn=step.step in withdrawn, screen=step.screen, reasons=step.reasons,
        minutes=round(step.seconds / 60, 2), attempt=step.attempt, store=store,
    )  # fmt: skip


def _stores(log: Log) -> tuple[dict[str, str], dict[str, str]]:
    """B144.34: each environment search's store by its round, and each agent's store, read
    from the visits of the run's runs of the processes (a team's seats included), then from
    the memory."""
    rounds = {
        e.payload.round: e.payload.department
        for e in log
        if isinstance(e.payload, EnvironmentSearched)
    }
    agents: dict[str, str] = {}
    for e in log:
        if isinstance(e.payload, ScenariosRan):
            for journey in e.payload.journeys:
                for visit in journey.visits:
                    for agent in visit.agents:
                        agents.setdefault(agent, visit.store)
        elif isinstance(e.payload, MemoryUpdated):
            for memory in e.payload.agents:
                agents.setdefault(memory.agent, memory.store)
    return rounds, agents


def _step_store(step: LabStepped, rounds: dict[str, str], agents: dict[str, str]) -> str | None:
    """A search's round names its step's round and more ("lab-s2-0-environment-a1-...")."""
    if step.round is not None:
        for name, store in rounds.items():
            if name.startswith(step.round) or step.round.startswith(name):
                return store
    return agents.get(step.agent) if step.agent is not None else None


PLAYED_WORDS: dict[str, str] = {
    "promoted": "adopted",
    "promoted_efficiency": "adopted",
    "positive": "positive, not adopted",
    "no_gain": "no gain",
    "regressed": "worse",
    "nothing_proposed": "nothing proposed",
    "failed": "failed",
}
NO_BAND = "band of learnability"


def step_played(line: StepRecordLine) -> PlayedLine:
    """B144.34: a step of the run that recorded the stop in words, by its layer and store:
    "environment, the Shop: nothing in its band"."""
    where = STEP_WORDS[line.layer]
    if line.store is not None:
        where = f"{where}, the {store_word(line.store)}"
    if line.outcome == "nothing_proposed":
        words = (
            "nothing in its band" if any(NO_BAND in r for r in line.reasons) else "nothing proposed"
        )
    elif line.withdrawn:
        words = f"{line.label}, withdrawn after a break"
    elif line.screen is not None and not line.screen.measurable:
        words = f"{line.label}, not measurable at its decisions"
    else:
        words = f"{line.label}, {PLAYED_WORDS.get(line.outcome, line.outcome.replace('_', ' '))}"
    return PlayedLine(text=f"{where}: {words}", layer=line.layer, step=line.step)


def checkpoint_played(line: ProcessesLine, final: bool) -> PlayedLine:
    """B144.35: a checkpoint on the evaluation layout in counts, its own line: "the final
    checkpoint: 1 of 7 visits, 0 of 3 journeys"."""
    name = "the final checkpoint" if final else "the checkpoint"
    return PlayedLine(
        text=f"{name}: {line.visits_passed} of {line.visits} visits, "
        f"{line.passed} of {len(line.scenarios)} journeys"
    )


def scenarios_report(log: Log, coverage: LayoutCoverage | None = None) -> ScenariosReport:
    """B143.15, B143.19: a loop's record from its run's log."""
    ranked = next((e.payload for e in reversed(log) if isinstance(e.payload, AgentsRanked)), None)
    planned = next((e.payload for e in log if isinstance(e.payload, LoopPlanned)), None)
    finished = next((e.payload for e in log if isinstance(e.payload, AgentLoopFinished)), None)
    # Design note 159 (B159.47): a stop the run was resumed after is a record, not its stop.
    chain = standing_stop(log)
    memory = next((e.payload for e in reversed(log) if isinstance(e.payload, MemoryUpdated)), None)
    lab = next((e.payload for e in log if isinstance(e.payload, LabPlanned)), None)
    again = resumed(log)
    # B159.47: after a resume, the deadline in force is the one it recorded.
    until = again.until if again is not None else lab.until if lab is not None else None
    runs = [e.payload for e in log if isinstance(e.payload, ScenariosRan)]
    by_purpose = {r.purpose: r for r in runs}
    withdrawn = finished.withdrawn if finished is not None else ()
    ended = next(
        (
            e.payload
            for e in reversed(after_resume(log))
            if isinstance(e.payload, LabStopped) and e.payload.layer is None
        ),
        None,
    )
    # B144.34: a seed job the chain's stop ended records its stop line (or, in a record from
    # before 27 Oct, the stop itself) and nothing it played: no run of the processes, ranking,
    # plan, step or end of a loop.
    played_any = any(isinstance(e.payload, (LabStepStarted, LabStepped)) for e in log)
    not_played = (
        (ended.text if ended is not None else chain.text if chain is not None else None)
        if not runs
        and not played_any
        and finished is None
        and ranked is None
        and planned is None
        and (chain is not None or (ended is not None and ended.reason == "done"))
        else None
    )
    if not_played is not None:
        return ScenariosReport(
            coverage=coverage, chain=chain, memory=memory, not_played=not_played,
            until=until,
        )  # fmt: skip
    rounds, stores = _stores(log)
    agent = (
        finished.agent if finished is not None
        else planned.agent if planned is not None and planned.agent
        else ranked.chosen if ranked is not None
        else None
    )  # fmt: skip
    steps = tuple(
        _step_line(e.payload, withdrawn, _step_store(e.payload, rounds, stores))
        for e in log
        if isinstance(e.payload, LabStepped) and e.payload.agent is not None
    )
    stopped = next(
        (
            e.payload.text
            for e in log
            if isinstance(e.payload, LabStopped)
            and e.payload.layer is None
            and e.payload.reason == "done"
            and ranked is not None
            and ranked.chosen is None
        ),
        None,
    )
    store = (
        finished.store if finished is not None
        else planned.store if planned is not None
        else next((r.store for r in ranked.ranks if r.agent == agent), None)
        if ranked is not None and agent is not None
        else None
    )  # fmt: skip
    loop = (
        finished.loop if finished is not None
        else ranked.loop if ranked is not None
        else planned.loop if planned is not None
        else chain.loop if chain is not None
        else None
    )  # fmt: skip
    final = by_purpose.get("repeat") or by_purpose.get("after") or by_purpose.get("start")
    started = [e.payload for e in log if isinstance(e.payload, LabStepStarted)]
    recorded = {s.step for s in steps}
    running = (
        started[-1].label
        if started
        and finished is None
        and stopped is None
        and chain is None
        and started[-1].step not in recorded
        else None
    )
    # B144.34: the run that recorded the chain's stop plays its steps after the stop and the
    # final checkpoint, not a learning loop: its minutes run from its first record to its
    # last, and each thing it played is a line; any run's checkpoint is a line (B144.35).
    after_stop = chain is not None and agent is None
    checkpoint = processes_line(by_purpose["checkpoint"]) if "checkpoint" in by_purpose else None
    last_one = after_stop or (lab is not None and lab.policy.get("checkpoint_final") is True)
    played = (
        *(step_played(s) for s in steps if after_stop),
        *((checkpoint_played(checkpoint, last_one),) if checkpoint is not None else ()),
    )
    minutes = (
        finished.minutes if finished is not None
        else round((log[-1].at - log[0].at).total_seconds() / 60, 2) if after_stop and log
        else 0.0
    )  # fmt: skip
    return ScenariosReport(
        loop=loop, agent=agent, store=store,
        name=loop_name(loop, agent, store) if loop and agent and store else None,
        ranks=ranked.ranks if ranked is not None else (),
        reason=ranked.reason if ranked is not None else "",
        summary=planned.summary if planned is not None else "",
        start=processes_line(by_purpose["start"]) if "start" in by_purpose else None,
        steps=steps,
        after=processes_line(by_purpose["after"]) if "after" in by_purpose else None,
        repeat=processes_line(by_purpose["repeat"]) if "repeat" in by_purpose else None,
        checkpoint=checkpoint,
        finding=finished.finding if finished is not None else None,
        adopted=finished.adopted if finished is not None else (),
        withdrawn=withdrawn,
        minutes=minutes,
        episodes=finished.episodes if finished is not None else 0,
        asks=finished.asks if finished is not None else 0,
        in_effect=dict(final.config.agents) if final is not None else {},
        started_with=dict(by_purpose["start"].config.agents) if "start" in by_purpose else {},
        coverage=coverage, stopped=stopped, running=running, chain=chain, memory=memory,
        shortlists=tuple(e.payload for e in log if isinstance(e.payload, ModelsShortlisted)),
        until=until, played=played, rate=finished.rate if finished is not None else None,
        experiment_runs=tuple(
            line
            for e in log
            if isinstance(e.payload, ExperimentRunEnded)
            for line in (
                f"Experiment run {e.payload.experiment_run} ended ({e.payload.reason}): "
                f"{e.payload.rate}",
                *((f"Strategies: {e.payload.strategies}",) if e.payload.strategies else ()),
            )
        ),
    )  # fmt: skip


# --- The text report (B143.15) ---------------------------------------------------------------

SCENARIO_TITLES = {
    "shopping_trip": "Shopping trip",
    "cancelled_trip": "Cancelled trip",
    "travel_abroad": "Travel abroad",
}


def _minutes(seconds: float | None) -> str:
    return f"{seconds / 60:.1f} min" if seconds is not None else "-"


def processes_lines(line: ProcessesLine, title: str) -> list[str]:
    """A run of the processes as text: per scenario, its outcome, visits and where it failed."""
    lines = [
        f"{title}: {line.passed} of {len(line.scenarios)} journeys passed, "
        f"{line.visits_passed} of {line.visits} visits; {line.handovers} hand-overs, "
        f"{line.misroutes} misroutes; {_minutes(line.seconds)} wall time"
    ]
    for scenario in line.scenarios:
        where = "; failed at " + ", ".join(scenario.failed_at) if scenario.failed_at else ""
        resolved = (
            f", {_minutes(scenario.resolution_seconds)} to resolution"
            if scenario.resolution_seconds is not None
            else ""
        )
        lines.append(
            f"- {SCENARIO_TITLES.get(scenario.scenario, scenario.scenario)}: {scenario.outcome}, "
            f"{scenario.passed_visits} of {scenario.visits} visits{resolved}{where}"
        )
    for check in line.breaks:
        withdrawn = (
            f"withdrew step {', '.join(map(str, check.withdrawn))}"
            if check.withdrawn
            else "no step lost significantly there; recorded as a single run's flip"
        )
        lines.append(f"- suspected break, {check.journey} at {check.store}: {withdrawn}")
    for found in line.checks:
        lines.append(
            f"- the screen's prediction for step {found.step} at {found.store} "
            f"({found.kind.replace('_', ' ')}): {check_text(found)}"
        )
    return lines


def render_scenarios(report: ScenariosReport) -> str:
    """One loop over the environment's processes, as text."""
    lines: list[str] = []
    if report.not_played is not None:
        return f"Not played: {report.not_played}\n"
    if report.stopped:
        return f"The chain stops: {report.stopped}\n"
    if report.chain is not None and report.agent is None:
        said = [f"The chain stops: {report.chain.text}", *(p.text for p in report.played)]
        return "\n".join(said) + "\n"
    if report.rate:
        # B159.72: a loop of the harness leads with the rate.
        lines.append(f"Rate so far: {report.rate}")
    lines.extend(report.experiment_runs)
    lines.append(report.name or "Learning loop")
    if report.reason:
        lines.append(f"Why this agent: {report.reason}")
    if report.start is not None:
        lines.extend(processes_lines(report.start, "Its start"))
    for step in report.steps:
        verdict = step.screen.reason if step.screen is not None else "; ".join(step.reasons)
        state = "adopted" if step.adopted else "withdrawn" if step.withdrawn else "not adopted"
        lines.append(f"{step.name}, {step.label}: {state}; {verdict}")
    for found, title in (
        (report.after, "The run of the processes after it"),
        (report.repeat, "Repeated without the withdrawn change"),
        (report.checkpoint, "The checkpoint on the evaluation layout"),
    ):
        if found is not None:
            lines.extend(processes_lines(found, title))
    if report.finding:
        lines.append(f"Finding: {report.finding}")
    return "\n".join(lines) + "\n"
