"""An environment's processes as the experiment's subject, a learning loop per agent, the
screen deciding (design note 143). Pure.

A run of the processes plays every scenario of a layout once; each visit carries its grade,
its agent (the seats of a team) and its located failure. After every run the agents are
ranked by their located failures, then by their seconds a visit; a loop takes the top agent
not set aside and changes it at the models, context, harness and environment steps, each
intervention measured by its screen: the changed agent and the agent as the loop left it,
asked again at the agent's failure decisions and canaries, paired by ask number, positive
when its wins outnumber its losses significantly (one-sided exact binomial, p < 0.05), or, for
a model or harness intervention, when it loses nothing significantly and is significantly
faster a decision. Only the interventions are measured statistically; a run of the processes
reports what happened, in counts.
"""

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from math import comb
from statistics import fmean
from typing import Final, Literal

from .domain import Message, ToolCall, Turn
from .lab_types import (
    AgentCoverage,
    AgentRank,
    BreakCheck,
    FailurePattern,
    JourneyRecord,
    LabLayer,
    LayoutCoverage,
    LayoutJourney,
    PointAnswers,
    PredictionCheck,
    ReplayVerdict,
    ScreenPoint,
    ScreenRoute,
    ScreenVerdict,
    VisitRecord,
    VisitTarget,
)
from .screen import right
from .sequential_screen import decision as sequential_decision

# B143.13: a screen's asks per arm at each point, and the significance it decides at.
ASKS: Final = 10
ALPHA: Final = 0.05
# Decision 22: at most this many canaries a screen asks at.
MAX_CANARIES: Final = 8
# The layers whose interventions may also pass as right and faster (B139.21, read where they
# act): models and harness.
EFFICIENCY_LAYERS: Final[frozenset[LabLayer]] = frozenset({"model", "harness"})
STEP_WORDS: Final[Mapping[LabLayer, str]] = {
    "model": "models",
    "prompt": "context",
    "harness": "harness",
    "environment": "environment",
}
STORE_WORDS: Final[Mapping[str, str]] = {
    "retail": "Shop",
    "airline": "Airline",
    "telecom": "Telco",
    "banking_knowledge": "Bank",
}
SCENARIO_WORDS: Final[Mapping[str, str]] = {
    "shopping_trip": "the shopping trip",
    "cancelled_trip": "the cancelled trip",
    "travel_abroad": "travel abroad",
}
# Design note 156 §2: the endings a seated agent owns, in words.
ENDING_WORDS: Final[Mapping[str, str]] = {
    "loop_guard": "the loop guard",
    "context_window": "the context window",
    "max_steps": "the step limit",
}
ENDINGS: Final = frozenset(ENDING_WORDS)
# Design note 156 §1: at most this many failure points a loop, from its reproducible patterns.
MAX_FAILURE_POINTS: Final = 4


# --- The screen's statistics (B143.13) ---------------------------------------------------------


def upper_tail(k: int, n: int) -> float:
    """P(X >= k) for X ~ Binomial(n, 1/2): the one-sided exact p of `k` successes of `n`
    discordant pairs; 1 when there is no pair."""
    if n <= 0 or k <= 0:
        return 1.0
    return min(1.0, sum(comb(n, i) for i in range(k, n + 1)) / 2**n)


def paired_counts(
    points: Sequence[ScreenPoint], answers: Sequence[PointAnswers]
) -> tuple[int, int]:
    """The wins and losses over every point's asks, paired by ask number: a win is a candidate
    ask right where the start's ask of the same number is wrong."""
    wins = losses = 0
    for found in answers:
        kind = points[found.point].turn.kind
        for start, candidate in zip(found.start_classes, found.candidate_classes, strict=False):
            mine, theirs = right(kind, candidate), right(kind, start)
            wins += mine and not theirs
            losses += theirs and not mine
    return wins, losses


def faster_counts(answers: Sequence[PointAnswers]) -> tuple[int, int]:
    """Pairs in which the candidate's ask took fewer seconds than the start's, and more."""
    faster = slower = 0
    for found in answers:
        for start, candidate in zip(found.start_seconds, found.candidate_seconds, strict=False):
            faster += candidate < start
            slower += candidate > start
    return faster, slower


def _mean(values: Iterable[float]) -> float | None:
    found = list(values)
    return round(fmean(found), 3) if found else None


def screen_verdict(
    points: Sequence[ScreenPoint],
    answers: Sequence[PointAnswers],
    layer: LabLayer,
    *,
    alpha: float = ALPHA,
    sequential: bool = False,
) -> ScreenVerdict:
    """B143.13: an intervention's screen decided: positive on the quality route when its wins
    outnumber its losses at p < `alpha` (one-sided exact binomial on the discordant pairs);
    for a model or harness intervention also on the efficiency route, when its losses are not
    significantly more than its wins and it is faster a decision at p < `alpha` (one-sided
    sign test on the paired seconds). Also the failure points it fixed (right more often than
    the start and in most asks) and the canaries it broke (right less often than the start)."""
    wins, losses = paired_counts(points, answers)
    n = wins + losses
    p_better, p_worse = upper_tail(wins, n), upper_tail(losses, n)
    # B143.25: a failure point is fixed when the change is right more often than the start and
    # in most of its asks; a smaller rise is a win, not a fix.
    fixed = sum(
        1
        for a in answers
        if points[a.point].failure
        and a.candidate_right > a.start_right
        and 2 * a.candidate_right > a.asks
    )
    broken = sum(
        1 for a in answers if not points[a.point].failure and a.candidate_right < a.start_right
    )
    faster, slower = faster_counts(answers)
    timed = faster + slower
    p_faster = upper_tail(faster, timed) if timed else None
    start_s = _mean(s for a in answers for s in a.start_seconds)
    candidate_s = _mean(s for a in answers for s in a.candidate_seconds)
    route: ScreenRoute | None = None
    canaries = sum(1 for p in points if not p.failure)
    # Design note 154 §4 (B154.7, B154.8): with sequential screens the quality route is the
    # sequential test's "better"; between its bounds at the stop the screen is not settled.
    ended = sequential_decision(wins, losses) if sequential else None
    better = ended == "better" if sequential else bool(n) and p_better < alpha
    if better and canaries > 0:
        # Design note 144 §4d (B144.12): no adoption without a decision the agent got right
        # asked again, on the quality route too (decision 30 covers the efficiency route).
        route = "quality"
    elif (
        layer in EFFICIENCY_LAYERS
        and canaries > 0
        and wins >= losses
        and p_worse >= alpha
        and p_faster is not None
        and p_faster < alpha
        and (layer != "model" or not _slower_on_mean(start_s, candidate_s))
    ):
        # Decision 30: "as right" needs a decision the agent got right to be asked at, and
        # no more losses than wins; without a canary it is unmeasured.
        route = "efficiency"
    asks = max((a.asks for a in answers), default=ASKS)
    # Design note 155 §5 (B155.9): a quality win with no win at a failure point.
    at_failures, _ = paired_counts(points, [a for a in answers if points[a.point].failure])
    verdict = ScreenVerdict(
        points=tuple(points), answers=tuple(answers), asks=asks, wins=wins, losses=losses,
        p_better=round(p_better, 6), p_worse=round(p_worse, 6), fixed=fixed, broken=broken,
        start_seconds=start_s, candidate_seconds=candidate_s,
        p_faster=round(p_faster, 6) if p_faster is not None else None,
        positive=route is not None, route=route, sequential=sequential,
        settled=ended != "continue", canary_only=route == "quality" and at_failures == 0,
    )  # fmt: skip
    return verdict.model_copy(update={"reason": verdict_text(verdict, layer)})


def _slower_on_mean(start: float | None, candidate: float | None) -> bool:
    """Design note 156 §5 (B156.19): a model option is not "faster" when its seconds a
    decision are higher than the start's on the mean, whatever the sign test says."""
    return start is not None and candidate is not None and candidate > start


def point_key(point: ScreenPoint) -> str:
    """Design note 144 §4c: a screen point's name in the experiment memory, its recorded
    decision: the episode and the action number."""
    return f"{point.episode}#{point.turn.action}"


def start_asks(
    answers: Sequence[Sequence[PointAnswers]], topped_up: Sequence[PointAnswers] = ()
) -> dict[int, int]:
    """Design note 155 §2: how often the start was asked at each point: the most asks of any
    candidate there (the start is asked beside every candidate still going, so the longest
    candidate's asks are the start's), plus its top-up."""
    found: dict[int, int] = {}
    for candidate in answers:
        for answer in candidate:
            found[answer.point] = max(found.get(answer.point, 0), answer.asks)
    for answer in topped_up:
        found[answer.point] = found.get(answer.point, 0) + answer.asks
    return found


def top_up_points(
    points: Sequence[ScreenPoint],
    answers: Sequence[Sequence[PointAnswers]],
    asked: int,
    least: int,
) -> tuple[int, ...]:
    """Design note 155 §2 (B155.3): the failure points a writing step's start is asked again
    at, by number: those its candidates were asked at and no arm answered right, while the
    start was asked fewer than `least` times (`asked`); none once it was asked enough."""
    if asked >= least:
        return ()
    asked_at = {a.point for candidate in answers for a in candidate}
    right = {
        a.point for candidate in answers for a in candidate if a.start_right or a.candidate_right
    }
    return tuple(i for i, p in enumerate(points) if p.failure and i in asked_at and i not in right)


def start_answers(
    chosen: Sequence[int], answers: Sequence[PointAnswers]
) -> tuple[PointAnswers, ...]:
    """Design note 155 §2: the start asked beside itself at the points `chosen` (the step's
    numbers, in the ask's order): each point's answers of both arms, as the start's alone."""
    return tuple(
        PointAnswers(
            point=chosen[a.point], asks=2 * a.asks, start_right=a.start_right + a.candidate_right,
            candidate_right=0, start_classes=(*a.start_classes, *a.candidate_classes),
            start_tokens=a.start_tokens + a.candidate_tokens,
            start_seconds=(*a.start_seconds, *a.candidate_seconds),
            start_answers=(*a.start_answers, *a.candidate_answers),
        )
        for a in answers
    )  # fmt: skip


def unmeasurable_points(
    points: Sequence[ScreenPoint],
    answers: Sequence[Sequence[PointAnswers]],
    *,
    topped_up: Sequence[PointAnswers] = (),
    least: int = 0,
) -> tuple[str, ...]:
    """Design note 144 §4c (B144.11): the step's failure points no arm answered right in any
    ask, the start and every candidate wrong each time (and the start's top-up, note 155), by
    `point_key`, in the points' order; a point no candidate was asked at is not among them.
    Design note 155 §2 (B155.2): nor is one where the start was asked fewer than `least`
    times."""
    asked: dict[int, bool] = {}
    for candidate in answers:
        for found in candidate:
            if not points[found.point].failure:
                continue
            wrong = found.start_right == 0 and found.candidate_right == 0
            asked[found.point] = asked.get(found.point, True) and wrong
    for found in topped_up:
        if found.point in asked:
            asked[found.point] = asked[found.point] and found.start_right == 0
    counted = start_asks(answers, topped_up)
    return tuple(
        point_key(points[i]) for i in sorted(asked) if asked[i] and counted.get(i, 0) >= least
    )


def screen_step(
    points: Sequence[ScreenPoint],
    answers: Sequence[Sequence[PointAnswers]],
    layer: LabLayer,
    *,
    alpha: float = ALPHA,
    sequential: bool = False,
    topped_up: Sequence[PointAnswers] = (),
    least: int = 0,
) -> tuple[ScreenVerdict, ...]:
    """A step's screen decided: one verdict per candidate, in the candidates' order. Design
    note 144 §4c (B144.11): when no arm answered right at any failure point of the step, no
    verdict is positive and each reads "not measurable at its decisions", never "no gain".
    Design note 155 (B155.1 to B155.3): only a writing step judges points not measurable, each
    verdict naming the failure points no arm answered right where the start was asked at
    least `least` times (its top-up counted, recorded beside the answers and read by nothing
    else); the models step names none and reads "no option was right at its decisions"."""
    verdicts = tuple(
        screen_verdict(points, a, layer, alpha=alpha, sequential=sequential) for a in answers
    )
    blind = unmeasurable_points(points, answers, topped_up=topped_up)
    judged = (
        ()
        if layer == "model"
        else unmeasurable_points(points, answers, topped_up=topped_up, least=least)
    )
    failures = {point_key(p) for p in points if p.failure}
    measurable = not failures or not failures <= set(blind)
    found: list[ScreenVerdict] = []
    for verdict in verdicts:
        kept = {"unmeasurable": judged, "topped_up": tuple(topped_up)}
        if measurable:
            found.append(verdict.model_copy(update=kept))
            continue
        changed = verdict.model_copy(
            update={
                **kept, "measurable": False, "positive": False, "route": None,
                "canary_only": False,
            }
        )  # fmt: skip
        found.append(changed.model_copy(update={"reason": verdict_text(changed, layer)}))
    return tuple(found)


def _p(value: float) -> str:
    return "p < 0.001" if value < 0.001 else f"p = {value:.3f}"


def verdict_text(verdict: ScreenVerdict, layer: LabLayer) -> str:
    """The screen's verdict in counts (B143.15's finding uses it): "won 9, lost 1 of 40 paired
    asks at 1 failure point and 3 canaries, p = 0.011; fixed 1, broke none". Design note 144:
    a step blind at every failure point reads "not measurable at its decisions" (§4c), and
    one that would pass better at its decisions with no canary asked reads "not adopted: no
    decision the agent got right to guard" (§4d)."""
    failures = sum(1 for p in verdict.points if p.failure)
    canaries = len(verdict.points) - failures
    if not verdict.measurable:
        # Design note 155 §1 (B155.1): the models step judges nothing; it says what it saw.
        said = "no option was right" if layer == "model" else "not measurable"
        return (
            f"{said} at its decisions: no answer at its "
            f"{_count(failures, 'failure point')} was right"
        )
    pairs = sum(min(len(a.start_classes), len(a.candidate_classes)) for a in verdict.answers)
    where = f"{_count(failures, 'failure point')} and {_count(canaries, 'canary', 'canaries')}"
    said = f"won {verdict.wins}, lost {verdict.losses} of {pairs} paired asks at {where}"
    said += f", {_p(verdict.p_better)}"
    said += f"; fixed {verdict.fixed}, broke {verdict.broken or 'none'}"
    if verdict.start_seconds is not None and verdict.candidate_seconds is not None:
        said += (
            f"; {verdict.candidate_seconds:.1f} s a decision against {verdict.start_seconds:.1f}"
        )
        if verdict.p_faster is not None and layer in EFFICIENCY_LAYERS:
            faster = "faster" if verdict.p_faster < ALPHA else "not faster"
            said += f", {faster} ({_p(verdict.p_faster)})"
    if verdict.sequential:
        said += f"; sequential, {verdict.asks} asks a point"
    if verdict.route == "quality" and verdict.canary_only:
        # Design note 155 §5 (B155.9): adopted as before, said as it is.
        return f"positive, better at a canary, at no failure point: {said}"
    if verdict.route == "quality":
        return f"positive, better at its decisions: {said}"
    if verdict.route == "efficiency":
        return f"positive, as right and faster: {said}"
    if not verdict.points:
        return f"no gain: no decision to ask at; {said}"
    if not verdict.settled:
        # B154.8: between the test's bounds when it stopped: never "no better".
        return f"not settled after {verdict.asks} asks a point: {said}"
    if canaries == 0 and verdict.wins + verdict.losses and verdict.p_better < ALPHA:
        return f"not adopted: no decision the agent got right to guard; {said}"
    # B143.25: the step's outcome words, "worse" when it loses significantly, else "no gain".
    if verdict.p_worse < ALPHA:
        return f"worse, wrong more often at its decisions ({_p(verdict.p_worse)}): {said}"
    if layer in EFFICIENCY_LAYERS and canaries == 0 and verdict.p_faster is not None:
        faster = "faster, but " if verdict.p_faster < ALPHA else ""
        return f"no gain: {faster}no canary to show it is as right; {said}"
    return f"no gain: {said}"


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


# --- Failures, ranking and the set-aside rule (B143.11) ----------------------------------------


def visits(journeys: Sequence[JourneyRecord]) -> tuple[tuple[JourneyRecord, int, VisitRecord], ...]:
    """Every visit with its journey and its number in it, in the run's order."""
    return tuple((j, n, v) for j in journeys for n, v in enumerate(j.visits))


def failures_of(
    journeys: Sequence[JourneyRecord], agent: str
) -> tuple[tuple[JourneyRecord, int, VisitRecord], ...]:
    """The agent's located failures: the failed visits whose located decision is its own."""
    return tuple(
        (j, n, v)
        for j, n, v in visits(journeys)
        if v.outcome == "fail" and v.failure is not None and v.failure.agent == agent
    )


def failure_key(journey: JourneyRecord, visit: VisitRecord) -> str:
    """A failure's identity for the set-aside rule: its scenario, store and kind."""
    kind = visit.failure.turn.kind if visit.failure is not None else "unlocated"
    return f"{journey.scenario}/{visit.store}/{kind}"


def failure_keys(journeys: Sequence[JourneyRecord], agent: str) -> tuple[str, ...]:
    return tuple(sorted(failure_key(j, v) for j, _, v in failures_of(journeys, agent)))


def seconds_a_visit(journeys: Sequence[JourneyRecord], agent: str) -> float | None:
    """The mean seconds of the visits the agent took part in (the cost proxy of self-hosted
    models)."""
    found = [v.seconds for _, _, v in visits(journeys) if agent in v.agents and v.seconds]
    return round(fmean(found), 1) if found else None


class LoopHistory:
    """What the set-aside rule reads of an earlier loop: its agent, the failures it started
    from, and whether it adopted nothing."""

    def __init__(self, agent: str, failures: Sequence[str], nothing_adopted: bool) -> None:
        self.agent = agent
        self.failures = tuple(sorted(failures))
        self.nothing_adopted = nothing_adopted


def rank_agents(
    journeys: Sequence[JourneyRecord],
    stores: Mapping[str, str],
    history: Sequence[LoopHistory],
) -> tuple[tuple[AgentRank, ...], str | None, str]:
    """B143.11: every agent of the environment (`stores`: agent to store), most located
    failures first, then the most seconds a visit, then by id; an agent whose last loop
    adopted nothing is set aside until its failures differ from those that loop started from.
    The chosen agent (none when every agent is set aside) and why, in words."""
    last: dict[str, LoopHistory] = {}
    for record in history:
        last[record.agent] = record
    ranks: list[AgentRank] = []
    for agent, store in stores.items():
        failed = len(failures_of(journeys, agent))
        seconds = seconds_a_visit(journeys, agent)
        before = last.get(agent)
        keys = failure_keys(journeys, agent)
        aside = before is not None and before.nothing_adopted and keys == before.failures
        why = (
            "set aside: its last loop adopted nothing and its failures are unchanged"
            if aside
            else f"{_count(failed, 'located failure')}"
            + (f", {seconds:.0f} s a visit" if seconds is not None else ", no visit timed")
        )
        ranks.append(
            AgentRank(
                agent=agent, store=store, failures=failed, seconds=seconds, set_aside=aside,
                why=why,
            )
        )  # fmt: skip
    ordered = tuple(
        sorted(ranks, key=lambda r: (r.set_aside, -r.failures, -(r.seconds or 0.0), r.agent))
    )
    chosen = next((r for r in ordered if not r.set_aside), None)
    if chosen is None:
        return (
            ordered,
            None,
            "every agent is set aside: each one's last loop adopted nothing and its failures "
            "are unchanged",
        )
    if chosen.failures:
        reason = f"{chosen.agent.title()} has the most located failures ({chosen.failures})"
        if _tied(ordered, chosen):
            reason += f", and the most seconds a visit of the agents tied at {chosen.failures}"
    else:
        reason = (
            f"no agent not set aside has a located failure; {chosen.agent.title()} costs the "
            "most seconds a visit"
        )
    return ordered, chosen.agent, reason


def _tied(ordered: Sequence[AgentRank], chosen: AgentRank) -> bool:
    return any(
        r.agent != chosen.agent and not r.set_aside and r.failures == chosen.failures
        for r in ordered
    )


# --- Points: the agent's failure decisions and canaries (B143.13) ------------------------------


def failure_points(journeys: Sequence[JourneyRecord], agent: str) -> tuple[ScreenPoint, ...]:
    """The agent's located failure decisions as screen points, in the run's order."""
    found: list[ScreenPoint] = []
    for journey, number, visit in failures_of(journeys, agent):
        assert visit.failure is not None
        found.append(
            ScreenPoint(
                episode=visit.episode, department=visit.store, task_id=visit.task, seed=0,
                turn=visit.failure.turn, failure=True, run=visit.run, journey=journey.journey,
                visit=number, agent=agent,
            )
        )  # fmt: skip
    return tuple(found)


def canary_points(candidates: Sequence[ScreenPoint]) -> tuple[ScreenPoint, ...]:
    """Decision 22, as design note 144 §4d (B144.12) extends it: the agent's decisions that
    went right, run by run in the order the candidates give them (the start's first, then the
    experiment's earlier runs of the processes, latest first), in each its expected writes,
    then the kept turns of passed visits without one; each decision once (`point_key`), at
    most `MAX_CANARIES`."""
    runs = list(dict.fromkeys(p.run for p in candidates if not p.failure))
    seen: set[str] = set()
    found: list[ScreenPoint] = []
    for run in runs:
        mine = [p for p in candidates if not p.failure and p.run == run]
        for point in (
            *(p for p in mine if p.turn.kind == "decisive_write"),
            *(p for p in mine if p.turn.kind == "kept"),
        ):
            if point_key(point) not in seen:
                seen.add(point_key(point))
                found.append(point)
    return tuple(found[:MAX_CANARIES])


# --- Reproducible failures, endings and visits out of reach (design note 156) -----------------


def visit_key(journey: JourneyRecord, visit: VisitRecord) -> str:
    """A visit by its scenario and store: `cancelled_trip/banking_knowledge`."""
    return f"{journey.scenario}/{visit.store}"


def visit_owner(visit: VisitRecord) -> tuple[str, str] | None:
    """B156.3, B156.7: a failed visit's agent and kind: its located failure's; else, when its
    session ended by the loop guard, the context window or the step limit, the agent seated at
    its end, kind `ending`; else nobody's."""
    if visit.outcome != "fail":
        return None
    if visit.failure is not None:
        return visit.failure.agent, visit.failure.turn.kind
    if visit.ending in ENDINGS:
        return (visit.seats[-1] if visit.seats else visit.agent), "ending"
    return None


def failure_patterns(
    plays: Sequence[Sequence[JourneyRecord]], agent: str, out_of_reach: Collection[str] = ()
) -> tuple[FailurePattern, ...]:
    """B156.4, B156.5: the visits `agent` failed over `plays`, each counted by the plays it
    failed in, its kind in each listed; the most plays first, then the first seen. A visit out
    of reach is not counted (B156.1)."""
    found: dict[str, tuple[str, str, list[str], list[str]]] = {}
    for play in plays:
        seen: set[str] = set()
        for journey in play:
            for visit in journey.visits:
                key = visit_key(journey, visit)
                owned = visit_owner(visit)
                if key in out_of_reach or owned is None or owned[0] != agent or key in seen:
                    continue
                seen.add(key)
                entry = found.setdefault(key, (journey.scenario, visit.store, [], []))
                entry[2].append(owned[1])
                if owned[1] == "ending" and visit.ending:
                    entry[3].append(visit.ending)
    ordered = sorted(found.items(), key=lambda kv: -len(kv[1][2]))
    return tuple(
        FailurePattern(
            agent=agent, scenario=scenario, store=store, plays=len(kinds), of=max(len(plays), 1),
            kinds=tuple(kinds), endings=tuple(endings),
        )
        for _, (scenario, store, kinds, endings) in ordered
    )  # fmt: skip


def _and(words: Sequence[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def pattern_words(pattern: FailurePattern) -> str:
    """A failure pattern in words: "the cancelled trip's Airline visit, failed in 3 of 3 plays
    (a missing write, a transfer, a wrong write)"; an ending's: "the cancelled trip's Bank
    visit ended by the loop guard, the context window and the step limit, in 3 of 3 plays"."""
    where = (
        f"{SCENARIO_WORDS.get(pattern.scenario, pattern.scenario)}'s "
        f"{store_word(pattern.store)} visit"
    )
    counted = f"{pattern.plays} of {pattern.of} plays"
    if pattern.kinds and all(k == "ending" for k in pattern.kinds):
        named = list(dict.fromkeys(ENDING_WORDS.get(e, e) for e in pattern.endings))
        return f"{where} ended by {_and(named)}, in {counted}"
    kinds = ", ".join(
        "an ending" if k == "ending" else f"a {k.replace('_', ' ')}" for k in pattern.kinds
    )
    return f"{where}, failed in {counted} ({kinds})"


def _point_at(journey: JourneyRecord, number: int, visit: VisitRecord, agent: str) -> ScreenPoint:
    assert visit.failure is not None
    return ScreenPoint(
        episode=visit.episode, department=visit.store, task_id=visit.task, seed=0,
        turn=visit.failure.turn, failure=True, run=visit.run, journey=journey.journey,
        visit=number, agent=agent,
    )  # fmt: skip


def reproducible_points(
    plays: Sequence[Sequence[JourneyRecord]],
    agent: str,
    out_of_reach: Collection[str] = (),
    *,
    limit: int = MAX_FAILURE_POINTS,
) -> tuple[ScreenPoint, ...]:
    """B156.2, B156.6: a loop's failure points. With one play, its located failures, as before
    (a visit out of reach left out). With more, the located failures at the agent's patterns
    failed in two or more plays (all its patterns when none is), one play at a time across
    those patterns, the most reproducible first, at most `limit`. An ending makes no point."""
    if not plays:
        return ()
    if len(plays) == 1:
        return tuple(
            p
            for p in failure_points(plays[0], agent)
            if f"{_scenario_of(p.journey or '')}/{p.department}" not in out_of_reach
        )
    patterns = [
        p
        for p in failure_patterns(plays, agent, out_of_reach)
        if any(k != "ending" for k in p.kinds)
    ]
    chosen = [p for p in patterns if p.plays >= 2] or patterns
    found: list[ScreenPoint] = []
    for play in plays:
        for pattern in chosen:
            for journey in play:
                for number, visit in enumerate(journey.visits):
                    owned = visit_owner(visit)
                    if (
                        visit_key(journey, visit) == pattern.visit
                        and owned is not None
                        and owned[0] == agent
                        and visit.failure is not None
                    ):
                        found.append(_point_at(journey, number, visit, agent))
                        if len(found) >= limit:
                            return tuple(found)
    return tuple(found)


def visit_targets(points: Sequence[ScreenPoint]) -> tuple[VisitTarget, ...]:
    """Design note 156 §3: the visits a positive step is replayed on: each distinct visit
    (scenario and store) of its failure points, at its first point's play."""
    found: dict[str, VisitTarget] = {}
    for point in points:
        if not point.failure or point.journey is None or point.visit is None or point.run is None:
            continue
        scenario = _scenario_of(point.journey)
        found.setdefault(
            f"{scenario}/{point.department}",
            VisitTarget(
                scenario=scenario, journey=point.journey, visit=point.visit,
                store=point.department, task=point.task_id, run=point.run,
                episode=point.episode, agent=point.agent or "",
            ),
        )  # fmt: skip
    return tuple(found.values())


def replay_target(points: Sequence[ScreenPoint]) -> tuple[VisitTarget, ...]:
    """Design note 157 §1 (B157.8): the one visit a positive step is replayed on: the first
    visit of its failure points, which note 156 §1 orders most reproducible first; none when
    it targets no failing visit."""
    return visit_targets(points)[:1]


# Design note 157 §1: a step's replays adopt it on the quality route when the one-sided exact
# sign test on their untied pairs reads p below this.
REPLAY_ALPHA = 0.10


def to_person(visit: VisitRecord) -> bool:
    """Design note 159 §6: whether a visit ended with the case handed to a person: its located
    failure is a transfer."""
    return visit.failure is not None and visit.failure.turn.kind == "transfer"


def replay_verdict(
    changed: Sequence[VisitRecord],
    unchanged: Sequence[VisitRecord],
    route: ScreenRoute,
    *,
    margin: float,
    alpha: float = REPLAY_ALPHA,
    by_task: bool = False,
) -> ReplayVerdict:
    """Design note 157 §1 and §2 (B157.4 to B157.7), its time rule amended by design note 159
    §6 (B159.4, B159.5, B159.10, B159.11): a positive step's visit replays, paired in order. A
    win is a pair whose replay with the change passed and without did not, a loss the reverse;
    ties carry nothing. Time is read over the pairs both arms passed, so a change that
    completes the work is not charged for the visits the other arm ended early. The quality
    route adopts when the wins among the untied pairs pass a one-sided exact sign test at
    `alpha` and the change's visits took at most `margin` more seconds on that mean (with no
    such pair, time is not compared); the efficiency route when the losses do not exceed the
    wins and the change's visits took at least `margin` fewer. Each arm's replays that ended
    with the case handed to a person are counted beside it.

    Design note 166, part 3 (B166.12): with `by_task` the quality route's test reads one pair
    a task (its store and task): won when the change passed more of its replays than the
    start, lost when fewer, tied otherwise. The pairs' counts stay beside the tasks', and no
    task is named."""
    pairs = list(zip(changed, unchanged, strict=True))
    tasks = task_counts(changed, unchanged) if by_task and route == "quality" else None
    wins = sum(1 for a, b in pairs if a.outcome == "pass" and b.outcome != "pass")
    losses = sum(1 for a, b in pairs if a.outcome != "pass" and b.outcome == "pass")
    passed_with = sum(1 for v in changed if v.outcome == "pass")
    passed_without = sum(1 for v in unchanged if v.outcome == "pass")
    both = [
        (a.seconds, b.seconds) for a, b in pairs
        if a.outcome == "pass" and b.outcome == "pass"
        and a.seconds is not None and b.seconds is not None
    ]  # fmt: skip
    seconds_with = _mean(a for a, _ in both)
    seconds_without = _mean(b for _, b in both)
    people_with = sum(1 for v in changed if to_person(v))
    people_without = sum(1 for v in unchanged if to_person(v))
    n = len(pairs)
    said = (
        f"on its visits: passed {passed_with} of {n} with the change, {passed_without} of {n} "
        f"without (won {wins}, lost {losses}"
    )
    timed = seconds_with is not None and seconds_without is not None
    against = (
        f", over {_count(len(both), 'pair')} both passed, {seconds_with:.0f} s a visit against "
        f"{seconds_without:.0f}"
        if seconds_with is not None and seconds_without is not None
        else ", no pair both passed, time not compared"
    )
    percent = f"{margin * 100:.0f}%"
    p: float | None = None
    if route == "quality":
        if tasks is None:
            p = upper_tail(wins, wins + losses)
        else:
            won, lost, tied = tasks
            p = upper_tail(won, won + lost)
            said += f"; of {won + lost + tied} tasks won {won}, lost {lost}, tied {tied}"
        slower = (
            seconds_with is not None
            and seconds_without is not None
            and seconds_with > seconds_without * (1 + margin)
        )
        adopted = p < alpha and not slower
        said += f", {_replay_p(p)})"
        if p < alpha and slower:
            said += f"{against}, slower by more than {percent}"
        elif p < alpha and not timed:
            said += against
    else:
        faster = (
            seconds_with is not None
            and seconds_without is not None
            and seconds_with <= seconds_without * (1 - margin)
        )
        adopted = losses <= wins and faster
        said += f"){against}"
        if losses <= wins and timed and not faster:
            said += f", not {percent} faster"
    if people_with or people_without:
        said += (
            f"; handed to a person {people_with} of {n} with the change, {people_without} of "
            f"{n} without"
        )
    return ReplayVerdict(
        replays=n, passed_with=passed_with, passed_without=passed_without, wins=wins,
        losses=losses, seconds_with=seconds_with, seconds_without=seconds_without, route=route,
        adopted=adopted, text=f"{said}: {'adopted' if adopted else 'not adopted'}", p=p,
        margin=margin, both_passed=len(both), to_person_with=people_with,
        to_person_without=people_without,
        tasks_won=tasks[0] if tasks else None, tasks_lost=tasks[1] if tasks else None,
        tasks_tied=tasks[2] if tasks else None,
    )  # fmt: skip


def task_counts(
    changed: Sequence[VisitRecord], unchanged: Sequence[VisitRecord]
) -> tuple[int, int, int]:
    """Design note 166, part 3 (B166.12): paired replays counted by task: the tasks the change
    passed more replays of than the start (won), fewer (lost), and as many (tied). A task is
    its store and its task id."""
    passed: dict[tuple[str, str], list[int]] = {}
    for with_change, without in zip(changed, unchanged, strict=True):
        counts = passed.setdefault((with_change.store, with_change.task), [0, 0])
        counts[0] += with_change.outcome == "pass"
        counts[1] += without.outcome == "pass"
    won = sum(1 for mine, theirs in passed.values() if mine > theirs)
    lost = sum(1 for mine, theirs in passed.values() if mine < theirs)
    return won, lost, len(passed) - won - lost


def _replay_p(p: float) -> str:
    return f"p {p:.3f}" if p < 0.01 else f"p {p:.2f}"


# --- Breaks and the check of the screen (B143.14, B143.15) --------------------------------------


def suspected_breaks(
    start: Sequence[JourneyRecord], after: Sequence[JourneyRecord], agent: str
) -> tuple[tuple[JourneyRecord, int, VisitRecord], ...]:
    """B143.14: the journeys that passed in the start and fail at the agent after: each one's
    failed visit whose located decision is the agent's."""
    passed = {j.scenario for j in start if j.outcome == "pass"}
    return tuple((j, n, v) for j, n, v in failures_of(after, agent) if j.scenario in passed)


def withdrawn_steps(checks: Sequence[BreakCheck]) -> tuple[int, ...]:
    """The steps any settled break withdrew, in order."""
    return tuple(sorted({s for c in checks for s in c.withdrawn}))


def prediction_checks(
    step: int, verdict: ScreenVerdict, after: Sequence[JourneyRecord]
) -> tuple[PredictionCheck, ...]:
    """B143.15: each failure point the adopted intervention won, beside its visit in the run
    that followed: passed, failed elsewhere, or failed again at a decision of the same kind.
    Design note 144 §4e (B144.13): a failed visit with a located failure also says where
    against the point's decision, by action number (the same, later or earlier), with both
    numbers."""
    by_journey = {(j.scenario, v.store): v for j in after for v in j.visits}
    scenario_of = {j.journey: j.scenario for j in after}
    found: list[PredictionCheck] = []
    for answer in verdict.answers:
        point = verdict.points[answer.point]
        if not point.failure or answer.candidate_right <= answer.start_right:
            continue
        journey = point.journey or ""
        scenario = scenario_of.get(journey) or _scenario_of(journey)
        visit = by_journey.get((scenario, point.department))
        if visit is None:
            continue
        if visit.outcome == "pass":
            held = "passed"
        elif visit.failure is not None and visit.failure.turn.kind == point.turn.kind:
            held = "failed_again"
        else:
            held = "failed_elsewhere"
        where: Literal["same", "later", "earlier"] | None = None
        was = now = None
        if held != "passed" and visit.failure is not None:
            was, now = point.turn.action, visit.failure.turn.action
            where = "same" if now == was else ("later" if now > was else "earlier")
        found.append(
            PredictionCheck(
                step=step, journey=journey, store=point.department, kind=point.turn.kind,
                held=held,  # type: ignore[arg-type]
                where=where, action_was=was, action_now=now,
            )
        )  # fmt: skip
    return tuple(found)


def check_text(check: PredictionCheck) -> str:
    """B144.13: a prediction's check in words: "passed", "failed later, at action 21; it was
    8", "failed again at action 8", "failed earlier, at action 3; it was 8", or, without a
    located failure, "failed at another decision"."""
    if check.held == "passed":
        return "passed"
    if check.where is None or check.action_now is None:
        return "failed at another decision"
    if check.where == "same":
        return f"failed again at action {check.action_now}"
    return f"failed {check.where}, at action {check.action_now}; it was {check.action_was}"


def _scenario_of(journey: str) -> str:
    return journey.split("~", 1)[0]


# --- The layout's coverage (B143.8) -------------------------------------------------------------


def layout_coverage(
    layout: Sequence[LayoutJourney],
    evaluation: Sequence[LayoutJourney],
    holdings: Mapping[str, tuple[str, tuple[str, ...]]],
) -> LayoutCoverage:
    """B143.8: per agent (`holdings`: agent to its store and the processes it holds), the
    processes the scenarios' layout exercises at its store, with the visits that do, and the
    gaps; and every task the evaluation layout shares with it."""
    agents: list[AgentCoverage] = []
    for agent, (store, holds) in holdings.items():
        exercised: dict[str, list[str]] = {}
        for journey in layout:
            for visit in journey.visits:
                if visit.store != store:
                    continue
                for process in visit.processes:
                    if process in holds:
                        exercised.setdefault(process, []).append(
                            f"{journey.scenario}: {visit.store} {visit.task}"
                        )
        agents.append(
            AgentCoverage(
                agent=agent, store=store, holds=tuple(holds),
                exercised={k: tuple(v) for k, v in exercised.items()},
                gaps=tuple(p for p in holds if p not in exercised),
            )
        )  # fmt: skip
    mine = {(v.store, v.task) for j in layout for v in j.visits}
    theirs = {(v.store, v.task) for j in evaluation for v in j.visits}
    shared = tuple(sorted(f"{s}/{t}" for s, t in mine & theirs))
    return LayoutCoverage(
        layout=tuple(layout), evaluation=tuple(evaluation), agents=tuple(agents), shared=shared
    )


# --- Names and findings in counts (B143.15, B143.23) --------------------------------------------


def store_word(store: str) -> str:
    return STORE_WORDS.get(store, store)


def loop_name(number: int, agent: str, store: str) -> str:
    """B143.23: "Learning loop 1: Fatima, the Bank"."""
    return f"Learning loop {number}: {agent.title()}, the {store_word(store)}"


# Design note 144 §10 (B144.37): the planner reads at most this many turns of a failed visit
# before its located decision, each cut to this many characters.
TURNS_BEFORE: Final = 12
TURN_WIDTH: Final = 300


def turn_words(turn: Turn) -> str | None:
    """One transcript turn as the planner reads it: "customer: ...", "agent: ...", "agent
    calls search_direct_flight({...})", "result: []" or "error: ..."; none for the system's
    messages (the policy)."""
    if isinstance(turn, Message):
        return None if turn.role == "system" else f"{turn.role}: {turn.content}"
    if isinstance(turn, ToolCall):
        arguments = json.dumps(turn.arguments, ensure_ascii=False)
        return f"{turn.side} calls {turn.name}({arguments})"
    return f"{'error' if turn.error else 'result'}: {turn.content}"


def turns_before(
    transcript: Sequence[Turn], index: int, limit: int = TURNS_BEFORE, width: int = TURN_WIDTH
) -> tuple[str, ...]:
    """B144.37: the turns before transcript turn `index` (a located decision), the last
    `limit` of them in order, each in words (`turn_words`) and cut to `width` characters."""
    said = [w for w in (turn_words(t) for t in transcript[: max(index, 0)]) if w is not None]
    return tuple(w if len(w) <= width else w[: width - 3] + "..." for w in said[-limit:])


def point_words(point: ScreenPoint) -> str:
    """Design note 144 §10 (B144.38): a screen point in words with its visit: "failure point
    in the shopping trip, at the Shop: went wrong at action 4, a missing write", "canary in the
    cancelled trip, at the Airline: decided at action 5: cancel_reservation, an expected
    write"."""
    kind = "failure point" if point.failure else "canary"
    scenario = _scenario_of(point.journey or "")
    where = SCENARIO_WORDS.get(scenario, scenario)
    said = point.turn.text or f"action {point.turn.action}, a {point.turn.kind.replace('_', ' ')}"
    return f"{kind} in {where}, at the {store_word(point.department)}: {said}"


def measured_at(points: Sequence[ScreenPoint]) -> tuple[str, ...]:
    """B144.38: where a step's screen measures its change, its failure points first, then its
    canaries, each in words (`point_words`)."""
    ordered = (*(p for p in points if p.failure), *(p for p in points if not p.failure))
    return tuple(point_words(p) for p in ordered)


def step_name(layer: LabLayer) -> str:
    """B143.23: a step by its layer: "the models step"."""
    return f"the {STEP_WORDS[layer]} step"


def journeys_line(journeys: Sequence[JourneyRecord]) -> str:
    """A run of the processes in counts: "2 of 3 journeys passed; 5 of 7 visits"."""
    passed = sum(j.outcome == "pass" for j in journeys)
    all_visits = [v for j in journeys for v in j.visits]
    visited = sum(v.outcome == "pass" for v in all_visits)
    return (
        f"{passed} of {_count(len(journeys), 'journey')} passed; "
        f"{visited} of {_count(len(all_visits), 'visit')}"
    )


def outcome_change(
    start: Sequence[JourneyRecord], after: Sequence[JourneyRecord]
) -> tuple[str, ...]:
    """Per scenario, the journey's outcome before and after, in words."""
    before = {j.scenario: j.outcome for j in start}
    lines: list[str] = []
    for journey in after:
        was = before.get(journey.scenario)
        name = SCENARIO_WORDS.get(journey.scenario, journey.scenario)
        if was is None:
            lines.append(f"{name} {_word(journey.outcome)}")
        elif was == journey.outcome:
            lines.append(f"{name} {_word(journey.outcome)} again")
        else:
            lines.append(f"{name} {_word(journey.outcome)}, against {_word(was)} before")
    return tuple(lines)


def _word(outcome: str) -> str:
    return {"pass": "passed", "fail": "failed"}.get(outcome, outcome)


def loop_finding(
    number: int,
    agent: str,
    store: str,
    failures: int,
    steps: Sequence[tuple[LabLayer, str, ScreenVerdict | None, bool]],
    start: Sequence[JourneyRecord],
    after: Sequence[JourneyRecord] | None,
) -> str:
    """B143.15: the loop's finding in counts: the agent's failures addressed, each step's
    intervention with its screen (wins, losses, p, canaries broken) and whether it was
    adopted, and per scenario the journey's outcome before and after."""
    parts = [
        f"{loop_name(number, agent, store)}: {agent.title()} had "
        f"{_count(failures, 'located failure')} in its start"
    ]
    adopted = [label for _, label, _, taken in steps if taken]
    for layer, label, verdict, taken in steps:
        name = step_name(layer)
        if verdict is None:
            parts.append(f"{name}: {label}")
            continue
        state = "adopted" if taken else "not adopted"
        parts.append(f"{name}: {label}, {state}; {verdict.reason}")
    if not adopted:
        parts.append("nothing adopted, so the processes were not played again")
    elif after is not None:
        parts.append(
            "in the run of the processes after it, " + "; ".join(outcome_change(start, after))
        )
    return ". ".join(part[:1].upper() + part[1:] for part in parts) + "."
