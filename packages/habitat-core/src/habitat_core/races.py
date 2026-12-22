"""The Frontier race and the Layer race, measured from a run's log (design note 056). Pure.

The Frontier race places each agent at its tokens per task against its verified success, one
point per configuration epoch, frame by frame, and traces the agents no one beats on both.
The Layer race reports what each layer spent (rounds, episodes, hours) and what the gate
accepted. Neither is a sealed score or a matched-budget comparison, and both say so.
"""

import statistics
from collections.abc import Iterable, Mapping
from typing import Literal

from pydantic import AwareDatetime

from .domain import Value
from .events import (
    ArtefactPromoted,
    CandidateEvaluated,
    CandidateProposed,
    DayStarted,
    Envelope,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeGraded,
    GateDecided,
    PromotionDeclined,
    RolledBack,
    RunStarted,
)
from .floor_types import UsageTotals
from .history import ENVIRONMENT, LAYER_ORDER
from .overview import HUMAN_AGENT

FRONTIER_UNIT = "tokens per task"
FRONTIER_SCOPE = "verified on train and validation episodes in this run, not sealed"
LAYER_RACE_SOURCE = "registry"
LAYER_RACE_NOTE = "from this run's registry: not a matched-budget comparison"


# --- The Frontier race ------------------------------------------------------------------------


class FrontierPoint(Value):
    agent: str
    epoch: int
    start: int
    end: int | None
    episodes: int
    passed: int
    success: float
    measured: int
    tokens_per_task: float | None
    owned: bool


class FrontierAgent(Value):
    agent: str
    name: str
    owned: bool
    points: tuple[FrontierPoint, ...]


class FrontierFrame(Value):
    seq: int
    at: AwareDatetime
    points: tuple[FrontierPoint, ...]
    # Agents on the frontier, by tokens per task.
    frontier: tuple[str, ...]


class FrontierView(Value):
    unit: str = FRONTIER_UNIT
    scope: str = FRONTIER_SCOPE
    agents: tuple[FrontierAgent, ...]
    frames: tuple[FrontierFrame, ...]
    unmeasured: tuple[str, ...]


class _Episode(Value):
    seq: int
    passed: bool
    tokens: int | None


def _episode_key(agent: str, department: str, task: str, case: str | None) -> tuple[str, str, str]:
    return agent, department, case or task


def _owned(envelopes: tuple[Envelope, ...]) -> set[str]:
    """Agents with a model layer (only owned agents have one, D2) or an owned day bundle."""
    owned: set[str] = set()
    for envelope in envelopes:
        match envelope.payload:
            case CandidateProposed(layer="model") | ArtefactPromoted(layer="model") as p:
                owned.add(p.agent)
            case DayStarted(agents=bundles):
                owned.update(b.agent for b in bundles if b.owned)
            case _:
                pass
    return owned


def dominated(point: FrontierPoint, others: Iterable[FrontierPoint]) -> bool:
    """Some other point costs no more and verifies no less, and is better in one of the two."""
    if point.tokens_per_task is None:
        return True
    cost = point.tokens_per_task
    for other in others:
        if other.agent == point.agent or other.tokens_per_task is None:
            continue
        if (
            other.tokens_per_task <= cost
            and other.success >= point.success
            and (other.tokens_per_task < cost or other.success > point.success)
        ):
            return True
    return False


def frontier_of(points: tuple[FrontierPoint, ...]) -> tuple[str, ...]:
    on = [p for p in points if p.tokens_per_task is not None and not dominated(p, points)]
    return tuple(p.agent for p in sorted(on, key=lambda p: (p.tokens_per_task or 0.0, p.agent)))


def _point(
    agent: str, epoch: int, start: int, end: int | None, done: list[_Episode], owned: bool
) -> FrontierPoint:
    costs = [e.tokens for e in done if e.tokens is not None]
    passed = sum(1 for e in done if e.passed)
    return FrontierPoint(
        agent=agent,
        epoch=epoch,
        start=start,
        end=end,
        episodes=len(done),
        passed=passed,
        success=passed / len(done) if done else 0.0,
        measured=len(costs),
        tokens_per_task=statistics.fmean(costs) if costs else None,
        owned=owned,
    )


def frontier(log: Iterable[Envelope], usage: Mapping[str, UsageTotals]) -> FrontierView:
    """`usage` maps episode ids to their archive's usage, for completions that carry none."""
    envelopes = tuple(log)
    started = next((e.payload for e in envelopes if isinstance(e.payload, RunStarted)), None)
    names = {a.id: a.name for a in (started.agents if started else ()) if a.id != HUMAN_AGENT}
    owned = _owned(envelopes)
    # Per agent: the seqs where its configuration changed, and its episodes per epoch.
    starts: dict[str, list[int]] = {a: [0] for a in names}
    epochs: dict[str, list[list[_Episode]]] = {a: [[]] for a in names}
    graded: dict[tuple[str, str, str], str] = {}
    for envelope in envelopes:
        match envelope.payload:
            case ArtefactPromoted(agent=agent) | RolledBack(agent=agent) if agent in names:
                starts[agent].append(envelope.seq)
                epochs[agent].append([])
            case EpisodeGraded() as g:
                graded[_episode_key(g.agent, g.department, g.task_id, g.case)] = g.episode_id
            case EpisodeCompleted() as c if c.agent in names:
                key = _episode_key(c.agent, c.department, c.task_id, c.case)
                episode_id = graded.pop(key, None)
                totals = c.usage or (usage.get(episode_id) if episode_id else None)
                tokens = totals.tokens if totals is not None else None
                epochs[c.agent][-1].append(
                    _Episode(seq=envelope.seq, passed=c.passed, tokens=tokens)
                )
            case _:
                pass
    agents: list[FrontierAgent] = []
    for agent, name in names.items():
        bounds = [*starts[agent][1:], None]
        points = tuple(
            _point(agent, i, starts[agent][i], bounds[i], done, agent in owned)
            for i, done in enumerate(epochs[agent])
            if done
        )
        agents.append(FrontierAgent(agent=agent, name=name, owned=agent in owned, points=points))
    frame_seqs = sorted(
        {s for a in names for s in starts[a][1:]} | ({envelopes[-1].seq} if envelopes else set())
    )
    at_of = {e.seq: e.at for e in envelopes}
    frames: list[FrontierFrame] = []
    for seq in frame_seqs:
        current: list[FrontierPoint] = []
        for agent in names:
            for i in range(len(epochs[agent]) - 1, -1, -1):
                done = [e for e in epochs[agent][i] if e.seq <= seq]
                if done:
                    end = starts[agent][i + 1] if i + 1 < len(starts[agent]) else None
                    current.append(_point(agent, i, starts[agent][i], end, done, agent in owned))
                    break
        frozen = tuple(current)
        if not frozen:
            continue  # nobody has finished an episode yet: nothing to draw
        frames.append(
            FrontierFrame(seq=seq, at=at_of[seq], points=frozen, frontier=frontier_of(frozen))
        )
    unmeasured = tuple(
        a.agent for a in agents if a.points and all(p.tokens_per_task is None for p in a.points)
    )
    return FrontierView(agents=tuple(agents), frames=tuple(frames), unmeasured=unmeasured)


# --- The Layer race ----------------------------------------------------------------------------


class LayerRow(Value):
    layer: str
    rounds: int
    candidates: int
    episodes: int
    decisions: int
    promotions: int
    rejections: int
    holds: int
    declines: int
    accepted_gain: float
    sealed_gain: float | None
    hours: float
    gain_per_100: float | None
    gain_per_hour: float | None


class LayerRaceView(Value):
    source: Literal["registry", "experiment"] = LAYER_RACE_SOURCE
    note: str = LAYER_RACE_NOTE
    rows: tuple[LayerRow, ...]


class _Tally:
    """Counters for one layer while the log is folded; frozen into a `LayerRow` at the end."""

    def __init__(self) -> None:
        self.rounds: set[str] = set()
        self.candidates = 0
        self.episodes = 0
        self.decisions = 0
        self.promotions = 0
        self.rejections = 0
        self.holds = 0
        self.declines = 0
        self.gain = 0.0
        self.sealed: float | None = None

    def row(self, layer: str, hours: float) -> LayerRow:
        per_100 = self.gain / self.episodes * 100 if self.episodes else None
        return LayerRow(
            layer=layer, rounds=len(self.rounds), candidates=self.candidates,
            episodes=self.episodes, decisions=self.decisions, promotions=self.promotions,
            rejections=self.rejections, holds=self.holds, declines=self.declines,
            accepted_gain=self.gain, sealed_gain=self.sealed, hours=hours,
            gain_per_100=per_100, gain_per_hour=self.gain / hours if hours > 0 else None,
        )  # fmt: skip


def _layer_order(layer: str) -> tuple[int, str]:
    return (LAYER_ORDER.index(layer), "") if layer in LAYER_ORDER else (len(LAYER_ORDER), layer)


def layer_race(log: Iterable[Envelope]) -> LayerRaceView:
    envelopes = tuple(log)
    tallies: dict[str, _Tally] = {}
    times: dict[tuple[str, str], list[AwareDatetime]] = {}
    round_of: dict[tuple[str, str, str], str] = {}
    decisions: dict[int, GateDecided] = {}

    def tally(layer: str) -> _Tally:
        return tallies.setdefault(layer, _Tally())

    def stamp(layer: str, round_id: str, at: AwareDatetime) -> None:
        tally(layer).rounds.add(round_id)
        times.setdefault((layer, round_id), []).append(at)

    for envelope in envelopes:
        at = envelope.at
        match envelope.payload:
            case CandidateProposed() as p:
                layer = str(p.layer)
                tally(layer).candidates += 1
                stamp(layer, p.round, at)
                round_of[(p.agent, layer, p.candidate)] = p.round
            case CandidateEvaluated() as p:
                tally(str(p.layer)).episodes += p.episodes
                stamp(str(p.layer), p.round, at)
            case GateDecided() as p:
                layer = str(p.layer)
                found = tally(layer)
                found.decisions += 1
                found.rejections += p.outcome == "reject"
                found.holds += p.outcome == "hold"
                if p.validation is not None:
                    found.episodes += p.validation.candidate.episodes
                    found.episodes += p.validation.incumbent.episodes
                decisions[envelope.seq] = p
                proposed = round_of.get((p.agent, layer, p.candidate))
                if proposed is not None:
                    stamp(layer, proposed, at)
            case ArtefactPromoted(gate=int() as gate) as p if gate in decisions:
                found = tally(str(p.layer))
                found.promotions += 1
                decision = decisions[gate]
                if decision.validation is not None:
                    found.gain += decision.validation.diff
                if decision.sealed is not None:
                    found.sealed = (found.sealed or 0.0) + decision.sealed.pooled.diff
            case PromotionDeclined() as p:
                tally(str(p.layer)).declines += 1
            case EnvironmentProposed() as p:
                tally(ENVIRONMENT).candidates += 1
                stamp(ENVIRONMENT, f"{p.department}/{p.round}", at)
            case EnvironmentScored() as p:
                stamp(ENVIRONMENT, f"{p.department}/{p.round}", at)
            case EnvironmentSearched() as p:
                tally(ENVIRONMENT).episodes += p.rollouts
                stamp(ENVIRONMENT, f"{p.department}/{p.round}", at)
            case EnvironmentAdopted():
                tally(ENVIRONMENT).promotions += 1
            case _:
                pass
    hours: dict[str, float] = {}
    for (layer, _), stamps in times.items():
        span = (max(stamps) - min(stamps)).total_seconds() / 3600
        hours[layer] = hours.get(layer, 0.0) + span
    rows = tuple(
        tallies[layer].row(layer, hours.get(layer, 0.0))
        for layer in sorted(tallies, key=_layer_order)
    )
    return LayerRaceView(rows=rows)
