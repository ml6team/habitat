"""The survey's validity gate (design note 175, part A, A10 and A11). Pure.

Before the simulated customer's rating can steer an initiative it must pass three tests on the
record: separation, repeatability and spread. A visit's survey is its survey at temperature 0
(`survey.TEMPERATURE`); one at another temperature is a repeat and never stands in for it
(B175.10). Every line below is a proposal.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from .events import CustomerSurveyed, EpisodeGraded
from .survey import TEMPERATURE

Score = Literal["csat", "recommend"]
Metric = Literal["csat", "recommend", "composite"]

# Separation: the rating's AUROC for resolved against unresolved visits, at least this.
SEPARATION_LINE = 0.75
# Repeatability: the share of repeats within `WITHIN` points of the visit's survey, at least
# this, over at least `LEAST_REPEAT_VISITS` visits.
REPEAT_LINE = 0.80
WITHIN = 1
LEAST_REPEAT_VISITS = 30
# Spread: the share of the visits' answers at the top of the scale, at most this.
TOP_LINE = 0.80
TOP: Mapping[Score, int] = {"csat": 5, "recommend": 10}
# The repeatability sample the gate asks for (`habitat grade repeat`'s defaults).
SAMPLE_SIZE = 30
REPEATS = 3
REPEAT_TEMPERATURE = 0.7
RESOLVED = "pass"
UNRESOLVED = "fail"


@dataclass(frozen=True)
class Visit:
    """A graded visit: its run, id, department and outcome."""

    run: str
    episode_id: str
    department: str
    outcome: str


@dataclass(frozen=True)
class Answer:
    """A survey of a visit, by the visit's run and id: its temperature and scores (none for a
    survey that failed)."""

    run: str
    episode_id: str
    temperature: float
    csat: int | None
    recommend: int | None


@dataclass(frozen=True)
class ScoreReading:
    score: Score
    separation: float | None
    repeatability: float | None
    repeat_visits: int
    repeats: int
    top_share: float | None
    passed: bool
    why: tuple[str, ...]


@dataclass(frozen=True)
class GateReading:
    read: int
    resolved: int
    unresolved: int
    left_by_grade: int
    left_no_survey: int
    csat: ScoreReading
    recommend: ScoreReading
    metric: Metric


def gate_inputs(
    logs: Mapping[str, Iterable[object]],
) -> tuple[tuple[Visit, ...], tuple[Answer, ...]]:
    """The graded visits and every survey of the record, from each run's payloads: a survey
    names its visit by the run it names (a backfill's or a repeat's), else its own run."""
    visits: list[Visit] = []
    answers: list[Answer] = []
    for run in sorted(logs):
        for payload in logs[run]:
            if isinstance(payload, EpisodeGraded):
                visits.append(Visit(run, payload.episode_id, payload.department, payload.outcome))
            elif isinstance(payload, CustomerSurveyed):
                answers.append(
                    Answer(
                        run=payload.episode_run or run,
                        episode_id=payload.episode_id,
                        temperature=payload.temperature,
                        csat=payload.csat,
                        recommend=payload.recommend,
                    )
                )
    return tuple(visits), tuple(answers)


def auroc(resolved: Sequence[int], unresolved: Sequence[int]) -> float | None:
    """The chance that a resolved visit scores above an unresolved one, a tie counted half
    (the Mann-Whitney statistic over the product of the counts); none without both."""
    if not resolved or not unresolved:
        return None
    wins = sum(
        1.0 if high > low else 0.5 if high == low else 0.0
        for high in resolved
        for low in unresolved
    )
    return wins / (len(resolved) * len(unresolved))


Key = tuple[str, str]


def _value(answer: Answer, score: Score) -> int:
    """An answered survey's score; both are set together (`CustomerSurveyed`)."""
    value = answer.csat if score == "csat" else answer.recommend
    return 0 if value is None else value


def _surveys(answers: Sequence[Answer]) -> dict[Key, Answer]:
    """Each visit's survey: its first answered survey at temperature 0 (B175.10)."""
    found: dict[Key, Answer] = {}
    for answer in answers:
        key = (answer.run, answer.episode_id)
        if answer.temperature == TEMPERATURE and answer.csat is not None and key not in found:
            found[key] = answer
    return found


def _score(
    score: Score,
    read: Sequence[tuple[Visit, Answer]],
    repeats: Mapping[Key, Sequence[Answer]],
) -> ScoreReading:
    resolved = [_value(a, score) for visit, a in read if visit.outcome == RESOLVED]
    unresolved = [_value(a, score) for visit, a in read if visit.outcome == UNRESOLVED]
    separation = auroc(resolved, unresolved)
    pairs = [
        (_value(base, score), _value(again, score))
        for visit, base in read
        for again in repeats.get((visit.run, visit.episode_id), ())
    ]
    repeat_visits = sum(1 for visit, _ in read if repeats.get((visit.run, visit.episode_id)))
    enough = repeat_visits >= LEAST_REPEAT_VISITS
    within = sum(1 for base, again in pairs if abs(base - again) <= WITHIN)
    repeatability = within / len(pairs) if enough and pairs else None
    answers = [_value(a, score) for _, a in read]
    top_share = sum(1 for v in answers if v == TOP[score]) / len(answers) if answers else None
    why: list[str] = []
    if separation is None:
        why.append("no resolved visit" if not resolved else "no unresolved visit")
    elif separation < SEPARATION_LINE:
        why.append(f"separation {separation:.3f} below {SEPARATION_LINE:.3f}")
    if repeatability is None:
        why.append(f"repeatability not enough: {repeat_visits} visits of {LEAST_REPEAT_VISITS}")
    elif repeatability < REPEAT_LINE:
        why.append(f"repeatability {repeatability:.3f} below {REPEAT_LINE:.3f}")
    if top_share is None:
        why.append("no answer to read the spread from")
    elif top_share > TOP_LINE:
        why.append(f"spread {top_share:.3f} at the top, above {TOP_LINE:.3f}")
    return ScoreReading(
        score=score,
        separation=separation,
        repeatability=repeatability,
        repeat_visits=repeat_visits,
        repeats=len(pairs),
        top_share=top_share,
        passed=not why,
        why=tuple(why),
    )


def _metric(csat: ScoreReading, recommend: ScoreReading) -> Metric:
    """The passing score that separates better, CSAT on a tie; the composite with none."""
    passing = [s for s in (csat, recommend) if s.passed]
    if not passing:
        return "composite"
    return max(passing, key=lambda s: (s.separation or 0.0, s.score == "csat")).score


def read_gate(visits: Sequence[Visit], answers: Sequence[Answer]) -> GateReading:
    """B175.14 to B175.16: the gate over `visits`, each read with its survey at temperature 0;
    repeats are the answered surveys at any other temperature."""
    surveys = _surveys(answers)
    repeats: dict[Key, list[Answer]] = {}
    for answer in answers:
        if answer.temperature != TEMPERATURE and answer.csat is not None:
            repeats.setdefault((answer.run, answer.episode_id), []).append(answer)
    seen: set[Key] = set()
    read: list[tuple[Visit, Answer]] = []
    by_grade = no_survey = 0
    for visit in visits:
        key = (visit.run, visit.episode_id)
        if key in seen:
            continue
        seen.add(key)
        if visit.outcome not in (RESOLVED, UNRESOLVED):
            by_grade += 1
        elif key not in surveys:
            no_survey += 1
        else:
            read.append((visit, surveys[key]))
    csat = _score("csat", read, repeats)
    recommend = _score("recommend", read, repeats)
    return GateReading(
        read=len(read),
        resolved=sum(1 for v, _ in read if v.outcome == RESOLVED),
        unresolved=sum(1 for v, _ in read if v.outcome == UNRESOLVED),
        left_by_grade=by_grade,
        left_no_survey=no_survey,
        csat=csat,
        recommend=recommend,
        metric=_metric(csat, recommend),
    )


def gate_lines(reading: GateReading, label: str) -> tuple[str, ...]:
    """The reading as lines of numbers, no transcript or reason (A11)."""

    def line(s: ScoreReading) -> str:
        sep = "none" if s.separation is None else f"{s.separation:.3f}"
        rep = "not enough" if s.repeatability is None else f"{s.repeatability:.3f}"
        top = "none" if s.top_share is None else f"{s.top_share:.3f}"
        verdict = "PASS" if s.passed else "FAIL (" + "; ".join(s.why) + ")"
        return (
            f"  {s.score:<9} separation {sep}  repeatability {rep} "
            f"({s.repeats} repeats, {s.repeat_visits} visits)  top {top}  {verdict}"
        )

    return (
        f"{label}: {reading.read} visits read ({reading.resolved} resolved, "
        f"{reading.unresolved} unresolved); left out {reading.left_by_grade} by grade, "
        f"{reading.left_no_survey} with no answered survey",
        line(reading.csat),
        line(reading.recommend),
        f"  goal metric: {reading.metric}",
    )
