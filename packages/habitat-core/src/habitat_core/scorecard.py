"""The scorecard: one fold of the log, per agent, per department and for the environment
(design note 062). Pure.

Every scope's measures come from its own episodes and requests, never from the scopes below.
Every people measure is shown counting all answers (real and simulated people's) and counting
real people's only. Sums run in log order with plain additions, and times through whole
microseconds, so the web's TypeScript fold (`web/src/scorecard/fold.ts`) gives the same
numbers (B059.12).

The simulated people's model calls sit beside the log, in the attempts file (note 083); a
caller that reads them passes them in, priced, and every scope reports their tokens and cost
apart from the agent's (note 093). Folded from the log alone, that measure is none.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import AwareDatetime, Field

from .domain import Value
from .episode_starts import starts_of
from .events import (
    PERSONS,
    SEED_REASON,
    ArtefactPromoted,
    CandidateProposed,
    CaseHandedOff,
    Envelope,
    EnvironmentAdopted,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    PromotionDeclined,
    RolledBack,
    RunStarted,
)
from .floor_types import UsageTotals
from .gate import HARNESS_CUTOFFS, AutonomyEvidence
from .requests import RequestRow, request_rows, seconds_between

Scope = Literal["environment", "department", "agent"]
# The person in the agent's seat is not an agent whose work the scorecard measures.
HUMAN_AGENT = "human"
ROUTES = ("review_desk", "gate", "plugins", "alarms")
LOOPS = ("in", "on")
LAYERS = ("context", "harness", "model", "environment", "improver")


class PeopleSplit(Value):
    """A people measure counting all answers, and counting real people's only."""

    all: float | None
    real: float | None


class Judged(Value):
    """The mean judge score on one rubric, and how many episodes it was given on."""

    mean: float | None
    judged: int


class TokenMeasures(Value):
    """Tokens summed over the episodes that recorded usage: input (cached included), cached
    input and output; per episode, and per resolved task (none without a pass)."""

    input: int
    cached_input: int
    output: int
    total: int
    episodes: int
    per_episode: float | None
    per_resolved: float | None


class SecondsMeasures(Value):
    total: float | None
    episodes: int
    per_episode: float | None
    per_resolved: float | None


class RouteLoop(Value):
    """Requests on one route and loop: raised, answered (by real and by simulated people),
    withdrawn, open, the seconds the answered ones waited, the seconds the open ones have
    waited by the scope's last event, and what the answers said."""

    route: str
    loop: str
    raised: int
    answered: int
    answered_real: int
    answered_simulated: int
    withdrawn: int
    open: int
    waited: float
    waited_real: float
    open_waiting: float
    verdicts: dict[str, int]


class LayerShare(Value):
    """One layer: active artefacts and those people drafted (origination); candidates that
    reached a person or went live, and those a person declined or rolled back (rework)."""

    layer: str
    active: int
    person: int
    origination: float | None
    delivered: int
    reworked: int
    reworked_real: int
    artefact_rework: PeopleSplit


class PersonCall(Value):
    """One simulated person's model call on a request, from the attempts beside the run's log,
    with its cost under the profile it ran on (none: no price). Note 093."""

    request: int
    at: AwareDatetime
    role: str
    usage: UsageTotals
    cost_usd: float | None


class PeopleCost(Value):
    """The simulated people's model calls on the scope's requests: their tokens (input, cached
    input and output, as `TokenMeasures`), and their cost summed over the calls priced. Real
    people's answers cost no tokens. Never part of the agent's tokens or token cost."""

    calls: int
    input: int
    cached_input: int
    output: int
    total: int
    cost_usd: float | None
    priced: int


class ContextMeasure(Value):
    """Design note 107 §8: each context section's mean delivered tokens per episode, over the
    episodes that reported any delivered section."""

    episodes: int
    per_episode: dict[str, float]


class Scorecard(Value):
    scope: Scope
    id: str
    episodes: int
    passes: int
    graded: int
    success: float | None
    completion: Judged
    quality: Judged
    closure: float | None
    tokens: TokenMeasures
    cost_usd: float | None
    priced: int
    seconds: SecondsMeasures
    waiting: PeopleSplit
    rework: float | None
    unwarranted: int
    observed_rework: PeopleSplit
    verification: PeopleSplit
    agreement: PeopleSplit
    decided: PeopleSplit
    layers: tuple[LayerShare, ...]
    requests: tuple[RouteLoop, ...]
    # Design note 093: none when the fold was not given the simulated people's calls.
    people_cost: PeopleCost | None = None
    # Design note 107 §8: omitted when no episode in scope reported a delivered section.
    context: ContextMeasure | None = Field(default=None, exclude_if=lambda value: value is None)


class ScorecardView(Value):
    at: int
    environment: Scorecard
    departments: tuple[Scorecard, ...]
    agents: tuple[Scorecard, ...]


# --- Arithmetic the TypeScript fold repeats exactly -------------------------------------------


def _sum(values: Iterable[float]) -> float:
    """Left to right, one addition at a time (Python's `sum` compensates; JavaScript's not)."""
    total = 0.0
    for value in values:
        total += value
    return total


def _ratio(hits: float, total: float) -> float | None:
    return hits / total if total else None


# --- The episodes ----------------------------------------------------------------------------


@dataclass(slots=True)
class _Episode:
    agent: str
    department: str
    task_id: str
    case: str | None
    split: str
    episode: str | None = None
    graded: str | None = None
    termination: str | None = None
    warranted: bool | None = None
    handed_off: bool = False
    passed: bool = False
    usage: UsageTotals | None = None
    seconds: float | None = None
    cost: float | None = None
    completion: float | None = None
    quality: float | None = None
    # (actor kind, verdict) of every review of the episode, in log order.
    reviews: list[tuple[str, str]] = field(default_factory=lambda: list[tuple[str, str]]())
    context_tokens: dict[str, int] = field(default_factory=lambda: dict[str, int]())


@dataclass(slots=True)
class _Decision:
    """A candidate that reached a person or went live, and what people did with it."""

    owner: str
    layer: str
    actor: str
    declined: bool
    rolled_back_by: str | None = None


@dataclass(slots=True)
class _Fold:
    agents: list[tuple[str, tuple[str, ...]]] = field(
        default_factory=lambda: list[tuple[str, tuple[str, ...]]]()
    )
    departments: list[str] = field(default_factory=lambda: list[str]())
    # Episodes in flight, by the seq of their start (note 085).
    open: dict[int, _Episode] = field(default_factory=lambda: dict[int, _Episode]())
    done: list[_Episode] = field(default_factory=lambda: list[_Episode]())
    scores: dict[tuple[str, str], float] = field(
        default_factory=lambda: dict[tuple[str, str], float]()
    )
    reviews: list[tuple[str, str | None, str, str]] = field(
        default_factory=lambda: list[tuple[str, str | None, str, str]]()
    )
    active: dict[tuple[str, str], str] = field(default_factory=lambda: dict[tuple[str, str], str]())
    curricula: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict[str, tuple[str, ...]]()
    )
    seeds: set[str] = field(default_factory=lambda: set[str]())
    drafted: set[str] = field(default_factory=lambda: set[str]())
    decisions: list[_Decision] = field(default_factory=lambda: list[_Decision]())
    promoted_at: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: dict[tuple[str, str, str], int]()
    )


def _gather(envelopes: Sequence[Envelope]) -> _Fold:
    fold = _Fold()
    starts = starts_of(envelopes)

    def open_of(envelope: Envelope) -> _Episode | None:
        start = starts.get(envelope.seq)
        return fold.open.get(start.seq) if start is not None else None

    for envelope in envelopes:
        actor = envelope.actor.kind
        match envelope.payload:
            case RunStarted() as p:
                fold.agents = [(a.id, a.badges) for a in p.agents if a.id != HUMAN_AGENT]
                fold.departments = [d.id for d in p.departments]
            case EpisodeStarted() as p if p.agent != HUMAN_AGENT:
                fold.open[envelope.seq] = _Episode(
                    p.agent, p.department, p.task_id, p.case, p.split
                )
            case EpisodeGraded() as p:
                found = open_of(envelope)
                if found is not None:
                    found.graded, found.episode = p.outcome, p.episode_id
                    found.termination, found.warranted = p.termination, p.handoff_warranted
            case CaseHandedOff() as p:
                found = open_of(envelope)
                if found is not None:
                    found.handed_off = True
                    found.episode = found.episode or p.episode_id
            case EpisodeCompleted() as p:
                start = starts.get(envelope.seq)
                found = fold.open.pop(start.seq, None) if start is not None else None
                if found is not None:
                    found.passed = p.passed
                    found.handed_off = found.handed_off or bool(p.handed_off)
                    found.episode = p.episode_id or found.episode
                    found.usage, found.seconds, found.cost = p.usage, p.seconds, p.cost_usd
                    found.context_tokens = dict(p.context_tokens)
                    fold.done.append(found)
            case EvaluationScored() as p:
                fold.scores[(p.episode_id, p.rubric)] = p.score
            case EpisodeReviewed() as p:
                fold.reviews.append((p.episode_id, p.case, actor, p.verdict))
            case CandidateProposed() as p if p.improver == "person":
                fold.drafted.add(p.candidate)
            case ArtefactPromoted() as p:
                fold.active[(p.agent, str(p.layer))] = p.artefact
                if p.gate is None and p.reason == SEED_REASON:
                    fold.seeds.add(p.artefact)
                elif p.gate is not None:
                    fold.promoted_at[(p.agent, str(p.layer), p.artefact)] = len(fold.decisions)
                    fold.decisions.append(_Decision(p.agent, str(p.layer), actor, False))
            case PromotionDeclined() as p:
                fold.decisions.append(_Decision(p.agent, str(p.layer), actor, True))
            case RolledBack() as p:
                fold.active[(p.agent, str(p.layer))] = p.restored
                index = fold.promoted_at.get((p.agent, str(p.layer), p.undone))
                if index is not None and actor in PERSONS:
                    fold.decisions[index].rolled_back_by = actor
            case EnvironmentAdopted() as p:
                fold.curricula[p.department] = p.variants
            case _:
                pass
    by_id: dict[str, _Episode] = {}
    by_case: dict[str, _Episode] = {}
    for episode in fold.done:
        if episode.episode is not None:
            by_id[episode.episode] = episode
        if episode.case is not None:
            by_case[episode.case] = episode
    for episode in fold.done:
        if episode.episode is not None:
            episode.completion = fold.scores.get((episode.episode, "completion"))
            episode.quality = fold.scores.get((episode.episode, "quality"))
    for episode_id, case, actor, verdict in fold.reviews:
        found = by_id.get(episode_id) or (by_case.get(case) if case is not None else None)
        if found is not None:
            found.reviews.append((actor, verdict))
    return fold


# --- One scope ---------------------------------------------------------------------------------


def _agrees(graded: str, verdict: str) -> bool:
    """`ok` on a pass and `rework` on a fail agree with the grader; nothing else does."""
    return (verdict == "ok" and graded == "pass") or (verdict == "rework" and graded == "fail")


def _people(
    episodes: Sequence[_Episode], real: bool
) -> tuple[float | None, float | None, float | None]:
    """(verification, observed rework, agreement), counting real people's reviews only when
    `real`, else every person's."""
    counted = ("human",) if real else tuple(PERSONS)
    reviewed = rework = comparable = agreeing = 0
    for episode in episodes:
        reviews = [verdict for actor, verdict in episode.reviews if actor in counted]
        if reviews:
            reviewed += 1
            rework += reviews[-1] == "rework"
        if episode.graded in ("pass", "fail"):
            for verdict in reviews:
                comparable += 1
                agreeing += _agrees(episode.graded, verdict)
    return (
        _ratio(reviewed, len(episodes)),
        _ratio(rework, reviewed),
        _ratio(agreeing, comparable),
    )


def _tokens(episodes: Sequence[_Episode]) -> TokenMeasures:
    """Over the episodes that recorded usage: their tokens over them, and over their passes."""
    used = [(e.usage, e.passed) for e in episodes if e.usage is not None]
    total = sum(u.input_tokens + u.output_tokens for u, _ in used)
    return TokenMeasures(
        input=sum(u.input_tokens for u, _ in used),
        cached_input=sum(u.cached_input_tokens for u, _ in used),
        output=sum(u.output_tokens for u, _ in used),
        total=total,
        episodes=len(used),
        per_episode=_ratio(total, len(used)),
        per_resolved=_ratio(total, sum(passed for _, passed in used)),
    )


def _context(episodes: Sequence[_Episode]) -> ContextMeasure | None:
    """Each section's mean delivered tokens over the episodes that reported any (note 107)."""
    reported = [e.context_tokens for e in episodes if e.context_tokens]
    if not reported:
        return None
    sections = sorted({s for tokens in reported for s in tokens})
    return ContextMeasure(
        episodes=len(reported),
        per_episode={s: _sum(t.get(s, 0) for t in reported) / len(reported) for s in sections},
    )


def _seconds(episodes: Sequence[_Episode]) -> SecondsMeasures:
    """Over the episodes that recorded their seconds, as for tokens."""
    timed = [(e.seconds, e.passed) for e in episodes if e.seconds is not None]
    total = _sum(s for s, _ in timed) if timed else None
    return SecondsMeasures(
        total=total,
        episodes=len(timed),
        per_episode=_ratio(total, len(timed)) if total is not None else None,
        per_resolved=(
            _ratio(total, sum(passed for _, passed in timed)) if total is not None else None
        ),
    )


def _route_loops(rows: Sequence[RequestRow], last: Envelope | None) -> tuple[RouteLoop, ...]:
    found: list[RouteLoop] = []
    for route in ROUTES:
        for loop in LOOPS:
            mine = [r for r in rows if r.route == route and r.loop == loop]
            if not mine:
                continue
            answered = [r for r in mine if r.state == "answered"]
            real = [r for r in answered if r.answered_by == "human"]
            verdicts: dict[str, int] = {}
            for row in answered:
                if row.verdict is not None:
                    verdicts[row.verdict] = verdicts.get(row.verdict, 0) + 1
            opened = [r for r in mine if r.state == "open"]
            found.append(
                RouteLoop(
                    route=route,
                    loop=loop,
                    raised=len(mine),
                    answered=len(answered),
                    answered_real=len(real),
                    answered_simulated=sum(r.answered_by == "simulated_person" for r in answered),
                    withdrawn=sum(r.state == "withdrawn" for r in mine),
                    open=len(opened),
                    waited=_sum(r.waited or 0.0 for r in answered),
                    waited_real=_sum(r.waited or 0.0 for r in real),
                    open_waiting=_sum(
                        seconds_between(r.at, last.at) for r in opened if last is not None
                    ),
                    verdicts=dict(sorted(verdicts.items())),
                )
            )
    return tuple(found)


def _people_cost(
    calls: Sequence[PersonCall] | None, rows: Sequence[RequestRow]
) -> PeopleCost | None:
    """The simulated people's calls on these requests (note 093); none when not given."""
    if calls is None:
        return None
    mine = {r.seq for r in rows}
    found = [c for c in calls if c.request in mine]
    priced = [c.cost_usd for c in found if c.cost_usd is not None]
    return PeopleCost(
        calls=sum(c.usage.calls for c in found),
        input=sum(c.usage.input_tokens for c in found),
        cached_input=sum(c.usage.cached_input_tokens for c in found),
        output=sum(c.usage.output_tokens for c in found),
        total=sum(c.usage.input_tokens + c.usage.output_tokens for c in found),
        cost_usd=_sum(priced) if priced else None,
        priced=len(priced),
    )


def _layers(fold: _Fold, owners: frozenset[str] | None) -> tuple[LayerShare, ...]:
    """Origination and artefact rework per layer, over the scope's owners (all when none)."""

    def mine(owner: str) -> bool:
        return owners is None or owner in owners

    shares: list[LayerShare] = []
    for layer in LAYERS:
        if layer == "environment":
            departments = [d for d in fold.departments if mine(d)]
            active = len(departments)
            person = sum(1 for d in departments if not fold.curricula.get(d))
        else:
            artefacts = [a for (o, ly), a in fold.active.items() if ly == layer and mine(o)]
            active = len(artefacts)
            person = sum(1 for a in artefacts if a in fold.seeds or a in fold.drafted)
        decided = [d for d in fold.decisions if d.layer == layer and mine(d.owner)]
        reworked = [
            d for d in decided
            if (d.declined and d.actor in PERSONS) or d.rolled_back_by is not None
        ]  # fmt: skip
        reworked_real = [
            d for d in decided
            if (d.declined and d.actor == "human") or d.rolled_back_by == "human"
        ]  # fmt: skip
        if not active and not decided:
            continue
        shares.append(
            LayerShare(
                layer=layer,
                active=active,
                person=person,
                origination=_ratio(person, active),
                delivered=len(decided),
                reworked=len(reworked),
                reworked_real=len(reworked_real),
                artefact_rework=PeopleSplit(
                    all=_ratio(len(reworked), len(decided)),
                    real=_ratio(len(reworked_real), len(decided)),
                ),
            )
        )
    return tuple(shares)


def _scorecard(
    scope: Scope,
    scope_id: str,
    fold: _Fold,
    episodes: Sequence[_Episode],
    rows: Sequence[RequestRow],
    owners: frozenset[str] | None,
    last: Envelope | None,
    calls: Sequence[PersonCall] | None = None,
) -> Scorecard:
    passes = sum(e.passed for e in episodes)
    graded = sum(e.graded is not None for e in episodes)
    completion = [e.completion for e in episodes if e.completion is not None]
    quality = [e.quality for e in episodes if e.quality is not None]
    ended = [e for e in episodes if e.termination is not None]
    priced = [e.cost for e in episodes if e.cost is not None]
    unwarranted = sum(e.handed_off and e.warranted is False for e in episodes)
    rework = sum((not e.passed) or (e.handed_off and e.warranted is False) for e in episodes)
    in_loop = [r for r in rows if r.loop == "in" and r.state == "answered"]
    verification, observed, agreement = _people(episodes, real=False)
    verification_real, observed_real, agreement_real = _people(episodes, real=True)
    decided = [
        d for d in fold.decisions if owners is None or d.owner in owners
    ]  # fmt: skip
    return Scorecard(
        scope=scope,
        id=scope_id,
        episodes=len(episodes),
        passes=passes,
        graded=graded,
        success=_ratio(passes, len(episodes)),
        completion=Judged(mean=_ratio(_sum(completion), len(completion)), judged=len(completion)),
        quality=Judged(mean=_ratio(_sum(quality), len(quality)), judged=len(quality)),
        closure=_ratio(sum(e.termination not in HARNESS_CUTOFFS for e in ended), len(ended)),
        tokens=_tokens(episodes),
        cost_usd=_sum(priced) if priced else None,
        priced=len(priced),
        seconds=_seconds(episodes),
        waiting=PeopleSplit(
            all=_sum(r.waited or 0.0 for r in in_loop),
            real=_sum(r.waited or 0.0 for r in in_loop if r.answered_by == "human"),
        ),
        rework=_ratio(rework, len(episodes)),
        unwarranted=unwarranted,
        observed_rework=PeopleSplit(all=observed, real=observed_real),
        verification=PeopleSplit(all=verification, real=verification_real),
        agreement=PeopleSplit(all=agreement, real=agreement_real),
        decided=PeopleSplit(
            all=_ratio(sum(d.actor in PERSONS for d in decided), len(decided)),
            real=_ratio(sum(d.actor == "human" for d in decided), len(decided)),
        ),
        layers=_layers(fold, owners),
        requests=_route_loops(rows, last),
        people_cost=_people_cost(calls, rows),
        context=_context(episodes),
    )


def scorecard(
    log: Iterable[Envelope], at: int | None = None, people: Iterable[PersonCall] | None = None
) -> ScorecardView:
    """The environment's, each department's and each agent's scorecard at seq `at`; with the
    simulated people's priced calls, their tokens and cost on each scope too (note 093): those
    made by the time of the last envelope at the cursor."""
    envelopes = tuple(e for e in log if at is None or e.seq <= at)
    fold = _gather(envelopes)
    rows = request_rows(envelopes)
    last = envelopes[-1] if envelopes else None
    badges = dict(fold.agents)
    calls = (
        None
        if people is None
        else tuple(c for c in people if last is not None and (at is None or c.at <= last.at))
    )
    environment = _scorecard("environment", "environment", fold, fold.done, rows, None, last, calls)
    departments = tuple(
        _scorecard(
            "department", d, fold,
            [e for e in fold.done if e.department == d],
            [r for r in rows if r.department == d],
            frozenset({d, *(a for a, held in badges.items() if d in held)}),
            last,
            calls,
        )
        for d in fold.departments
    )  # fmt: skip
    agents = tuple(
        _scorecard(
            "agent", a, fold,
            [e for e in fold.done if e.agent == a],
            [r for r in rows if r.agent == a],
            frozenset({a}),
            last,
            calls,
        )
        for a, _ in fold.agents
    )  # fmt: skip
    return ScorecardView(
        at=envelopes[-1].seq if envelopes else -1,
        environment=environment,
        departments=departments,
        agents=agents,
    )


def autonomy_evidence(log: Iterable[Envelope], agent: str, window: int) -> AutonomyEvidence:
    """People's checking of the agent's last `window` completed episodes (note 059, B059.8):
    real people's reviews only, agreement by note 062's rule."""
    fold = _gather(tuple(log))
    recent = [e for e in fold.done if e.agent == agent][-window:]
    reviewed = comparable = agreeing = 0
    for episode in recent:
        reviews = [verdict for actor, verdict in episode.reviews if actor == "human"]
        reviewed += bool(reviews)
        if episode.graded in ("pass", "fail"):
            for verdict in reviews:
                comparable += 1
                agreeing += _agrees(episode.graded, verdict)
    return AutonomyEvidence(
        window=window,
        episodes=len(recent),
        reviewed=reviewed,
        comparable=comparable,
        agreeing=agreeing,
    )
