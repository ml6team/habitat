"""The rules of a learning loop of the harness (design note 159, "How step 3 is built"): which
diagnosis the fixed order takes, a class's draws, a trial's verdict, control's own check of a
change set, a loop's minutes by stage and the rate of verified learning. Pure: seeds are
passed in, and nothing here reads a store.

The records these rules pass are in `habitat_core.harness_records`; what control asks of an
agent is in `habitat_core.harness_asks`.
"""

import hashlib
import math
import random
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from statistics import NormalDist, mean, variance
from typing import Final, Literal, cast

from pydantic import Field, JsonValue

from .agent_claims import diagnosis_problem
from .canonical import canonical_json
from .change_screen import MAX_ASKS, MAX_GUARD
from .classes import added_lines, base_task, held_out_replays, leak_words, leaked
from .dataset import LEAST_HELD_OUT, ClassCounts, Diagnosis, Lever
from .domain import Value
from .events import (
    CandidatesRanked,
    CheckPlayed,
    LeftOutCandidate,
    RankedCandidate,
    ResultRecorded,
)
from .evidence import INSTEAD, Reading
from .evidence_rank import RevertedWork, SourceCandidate, SourceRanking, rank_on_source
from .harness_clock import AFTER_ADOPTION, LoopClock
from .harness_records import (
    LAB_MOVES,
    STRATEGY_PARTS,
    ChangeLines,
    LegalMove,
    LoopResult,
    Move,
    MoveTool,
    ReviewVerdict,
    Signal,
    Strategy,
    StrategyPart,
)
from .lab import EarlySpec
from .lab_types import ChangeSurface, LabLayer, VisitRecord

# The surface a lever has in step 3: the spec's layer a change at it is written at. A
# diagnosis whose lever is the model, the environment or the process is recorded and left
# for the lab agent of step 4.
LEVER_LAYER: Final[Mapping[Lever, LabLayer]] = {"context": "prompt", "harness": "harness"}
LEVER_WORDS: Final[Mapping[Lever, str]] = {
    "model": "the model",
    "context": "the context",
    "harness": "the harness",
    "environment": "the environment",
    "process": "the process",
    "tooling": "a tooling recommendation",
}
# The layer each surface of a change set belongs to. A curriculum is the environment
# search's, which step 3 does not offer.
SURFACE_LAYER: Final[Mapping[ChangeSurface, LabLayer]] = {
    "resolve": "prompt",
    "triage": "prompt",
    "playbook": "prompt",
    "settings": "harness",
    "code": "harness",
}
# A class needs this many held-out tasks the agent's survey played (B159.46).
LEAST_HELD_OUT_TASKS: Final = 2
# B159.54: a refused change set is asked for once more, and no more.
CHANGE_SET_ASKS: Final = 2
# The moves between a diagnosis chosen and a verdict: the loop time of note 159 §1.
LOOP_TIME_MOVES: Final[tuple[MoveTool, ...]] = ("plan", "implement", "trial", "run_loop")
NO_CANDIDATE: Final = "no diagnosis can be tried"


def record_id(value: Value) -> str:
    """A record's id: the digest of its content, as a diagnosis's is."""
    body = canonical_json(value.model_dump(mode="json"))
    return "sha256:" + hashlib.sha256(body.encode()).hexdigest()


def short(record: str) -> str:
    """A record id as a line names it: its first twelve hex characters."""
    return record.removeprefix("sha256:")[:12]


# --- Which diagnosis the fixed order takes (B159.51, B159.63) ------------------------------------


class Counted(Value):
    """A recorded diagnosis as the loop reads it: its record id, the diagnosis, what its
    class query selects on the two partitions, and the loop it was made in."""

    record: str
    diagnosis: Diagnosis
    counts: ClassCounts
    loop: int = Field(default=1, ge=1)


class TaskCases(Value):
    """The cases of one task a class query selects, and how many of them passed. Design note
    174 (B174.2): `keys`, each selected case's `(run, case)` when the reader names them; empty
    when it cannot."""

    task: str
    cases: int = Field(ge=0)
    passed: int = Field(ge=0)
    keys: tuple[tuple[str, str], ...] = ()


def task_cases(rows: Iterable[tuple[str, str, str, bool]]) -> tuple[TaskCases, ...]:
    """B174.2: a class query's selected cases, each `(task, run, case, passed)`, folded into
    their base tasks (B159.36) with their cases, in the order first met."""
    found: dict[str, tuple[int, int, list[tuple[str, str]]]] = {}
    for task, run, case, passed in rows:
        base = base_task(task)
        cases, passes, keys = found.get(base, (0, 0, []))
        found[base] = (cases + 1, passes + int(passed), [*keys, (run, case)])
    return tuple(
        TaskCases(task=t, cases=c, passed=p, keys=tuple(k)) for t, (c, p, k) in found.items()
    )


class ClassTasks(Value):
    """The tasks of the cases a class query selects on each partition. Control's own: no
    agent is given a held-out task or a count per held-out task (B159.56)."""

    learning: tuple[TaskCases, ...] = ()
    held_out: tuple[TaskCases, ...] = ()


class Candidate(Value):
    """A diagnosis the fixed order can try: its agent and store, the layer its lever is
    written at, the class's learning tasks the agent's survey played (those the survey failed
    among them), its held-out tasks the survey played, and the held-out cases it selects that
    failed, which it is ranked by."""

    counted: Counted
    agent: str
    store: str
    layer: LabLayer
    learning: tuple[str, ...]
    failed_learning: tuple[str, ...]
    held_out: tuple[str, ...]
    failed_held_out: int = Field(ge=0)


class LeftOut(Value):
    """A diagnosis the fixed order cannot try, and why, in words."""

    record: str
    statement: str
    why: str


def diagnosis_agent(diagnosis: Diagnosis, stores: Mapping[str, str]) -> str | None:
    """The agent a diagnosis is about, among the agents the spec names (`stores`, each with
    its store): the one it names, or, when it names none, the one agent seated at its
    department; none otherwise."""
    if diagnosis.agent:
        return diagnosis.agent if diagnosis.agent in stores else None
    seated = [agent for agent, store in stores.items() if store == diagnosis.department]
    return seated[0] if len(seated) == 1 else None


def _surveyed(
    found: Sequence[TaskCases], survey: Mapping[str, VisitRecord], *, by_case: bool = False
) -> tuple[str, ...]:
    """Of the tasks a class selects on one partition, those the survey played, in the
    survey's order; a task with a persona's suffix is its base task. Design note 174
    (B174.2): `by_case` (version 2), a task only when the survey's own case of it, `(run,
    episode)`, is selected; a task whose reader named no case counts as before."""
    named = {base_task(t.task) for t in found if t.cases}
    unnamed = {base_task(t.task) for t in found if t.cases and not t.keys}
    keys = {key for t in found for key in t.keys}

    def selected(task: str, visit: VisitRecord) -> bool:
        base = base_task(task)
        if base not in named:
            return False
        return not by_case or base in unnamed or (visit.run, visit.episode) in keys

    return tuple(task for task, visit in survey.items() if selected(task, visit))


def _why_not(
    counted: Counted,
    stores: Mapping[str, str],
    layers: Collection[LabLayer],
    surveys: Mapping[str, Sequence[VisitRecord]],
    tasks: Mapping[str, ClassTasks],
    tried: Mapping[str, int],
    version: int = 1,
    stale: Collection[str] = (),
) -> Candidate | str:
    diagnosis, counts = counted.diagnosis, counted.counts
    agent = diagnosis_agent(diagnosis, stores)
    if version >= 2 and agent is not None and agent in stale:
        # B169.10: a class counted on plays of a configuration no longer in effect waits
        # for an observe, whatever else holds of it.
        return f"{agent}'s observations are stale: observe it first"
    if counted.record in tried:
        return f"tried in learning loop {tried[counted.record]}"
    if agent is None:
        named = diagnosis.agent or diagnosis.department or "none"
        return f"its agent, {named}, is not one the spec names"
    if version >= 2:
        # Design note 171 (B171.1, B171.2): what the diagnosis claims, against the source.
        claimed = diagnosis_problem(diagnosis, agent, surveys.get(agent, ()))
        if claimed is not None:
            return claimed
    layer = LEVER_LAYER.get(diagnosis.lever)
    if layer is None:
        return f"its lever, {LEVER_WORDS[diagnosis.lever]}, has no surface"
    if layer not in layers:
        return f"its lever, {LEVER_WORDS[diagnosis.lever]}, is at a layer the spec does not name"
    if version < 2 and counts.held_out < LEAST_HELD_OUT:
        # Under version 2 the count of cases grows with every replay (B169.2): held-out
        # groups, below, decide.
        return f"selects {counts.held_out} held-out cases"
    survey = {v.task: v for v in surveys.get(agent, ())}
    found = tasks.get(counted.record, ClassTasks())
    # Design note 174 (B174.2): under version 2 through the survey's own cases only, so a
    # replay of the lab's adds no held-out group and no failed work (B169.1, B169.2).
    by_case = version >= 2
    held = _surveyed(found.held_out, survey, by_case=by_case)
    if len(held) < LEAST_HELD_OUT_TASKS:
        return (
            f"its held-out cases are of {len(held)} tasks the survey played, fewer than "
            f"{LEAST_HELD_OUT_TASKS}"
        )
    learning = _surveyed(found.learning, survey, by_case=by_case)
    failed = tuple(t for t in learning if survey[t].outcome != "pass")
    if not failed:
        return "no failed learning task"
    return Candidate(
        counted=counted, agent=agent, store=stores[agent], layer=layer, learning=learning,
        failed_learning=failed, held_out=held,
        failed_held_out=counts.held_out - counts.held_out_passed,
    )  # fmt: skip


def candidate_diagnoses(
    diagnoses: Sequence[Counted],
    *,
    stores: Mapping[str, str],
    layers: Collection[LabLayer],
    surveys: Mapping[str, Sequence[VisitRecord]],
    tasks: Mapping[str, ClassTasks],
    tried: Mapping[str, int],
    by_source: bool = False,
    version: int = 1,
    stale: Collection[str] = (),
    reverted: Sequence[RevertedWork] = (),
) -> tuple[tuple[Candidate, ...], tuple[LeftOut, ...]]:
    """B159.51, B159.63: the diagnoses the fixed order can try, ranked, and every other with
    why it cannot be tried.

    A diagnosis is a candidate when its agent is one the spec names (`stores`), its lever has
    a surface at one of the spec's `layers`, its class query selects at least five held-out
    cases among at least two held-out tasks the agent's survey played (`surveys`, `tasks`),
    and at least one learning task the survey failed. One already tried in the experiment
    (`tried`, by record, the loop that tried it) is left out. Candidates are ranked by the
    held-out cases they select that failed, most first, ties in the order given. Each record
    is read once.

    Design note 167 (B167.1): with `by_source`, under the evidence protocol, candidates are
    ranked by the learning tasks of the survey that failed in their class, most first: the
    class's failed work on the source snapshot. The count of held-out cases grows with every
    replay the lab makes of a class, so it ranks nothing there.

    Design note 169: under `version` 2 a diagnosis of an agent whose observations are all
    `stale` is left out until it is observed, eligibility counts held-out groups and not
    cases, and the candidates are ranked by `source_ranked`."""
    found: list[Candidate] = []
    out: list[LeftOut] = []
    seen: set[str] = set()
    for counted in diagnoses:
        if counted.record in seen:
            continue
        seen.add(counted.record)
        verdict = _why_not(counted, stores, layers, surveys, tasks, tried, version, stale)
        if isinstance(verdict, str):
            out.append(
                LeftOut(
                    record=counted.record, statement=counted.diagnosis.failure_class, why=verdict
                )
            )
        else:
            found.append(verdict)
    if version >= 2:
        ranked2, left2, _ = source_ranked(found, surveys, reverted)
        return ranked2, (*out, *left2)
    ranked = sorted(
        found, key=lambda c: -len(c.failed_learning) if by_source else -c.failed_held_out
    )
    return tuple(ranked), tuple(out)


def _work_total(surveys: Mapping[str, Sequence[VisitRecord]]) -> int:
    return len({(agent, base_task(v.task)) for agent, found in surveys.items() for v in found})


def source_ranked(
    found: Sequence[Candidate],
    surveys: Mapping[str, Sequence[VisitRecord]],
    reverted: Sequence[RevertedWork] = (),
) -> tuple[tuple[Candidate, ...], tuple[LeftOut, ...], SourceRanking]:
    """B169.3, B169.4, B169.18, B169.19: candidates ranked on the source snapshot (each
    survey's work keys): their order by `rank_on_source`, the ones it leaves out with why,
    and the ranking itself for the record."""
    source: list[SourceCandidate] = []
    for c in found:
        survey = surveys.get(c.agent, ())
        failed = tuple(sorted({base_task(t) for t in c.failed_learning}))
        held = {base_task(t) for t in c.held_out}
        passed = {base_task(v.task) for v in survey if v.outcome == "pass"} - held - set(failed)
        source.append(
            SourceCandidate(
                name=c.counted.record, agent=c.agent, lever=c.counted.diagnosis.lever,
                failed_work=failed, held_out_groups=len(held), passed_work=len(passed),
                mechanism=(
                    c.counted.diagnosis.symptom.kind
                    if c.counted.diagnosis.symptom is not None else ""
                ),
            )
        )  # fmt: skip
    ranking = rank_on_source(source, work_total=_work_total(surveys), reverted=reverted)
    by_record = {c.counted.record: c for c in found}
    ordered = tuple(by_record[r.proposal.name] for r in ranking.ranking.ranked)
    left = tuple(
        LeftOut(
            record=item.name, statement=by_record[item.name].counted.diagnosis.failure_class,
            why=item.why,
        )
        for item in ranking.ranking.left_out
    )  # fmt: skip
    return ordered, left, ranking


def left_out_words(left: Sequence[LeftOut]) -> str:
    """B159.51: each diagnosis that cannot be tried with why, for a loop's finding."""
    return "; ".join(f'"{item.statement}": {item.why}' for item in left)


def candidates_ranked(
    loop: int,
    experiment_run: int,
    ranked: Sequence[Candidate],
    left: Sequence[LeftOut],
    *,
    chosen: str | None,
    by_source: bool,
    protocol: int | None = None,
    source: SourceRanking | None = None,
) -> CandidatesRanked:
    """Design note 168 (B168.17): the loop's choice as a record: the chosen diagnosis, each
    candidate with its place and the count it was ranked by, each left out with why. Design
    note 169 (B169.20): with the `source` ranking, each candidate's score range, affected
    work, held-out groups, line and exploration, and the ranking's undecided pairs, next
    observation, simple order and shared work."""
    if source is not None:
        return _with_source(
            candidates_ranked(
                loop, experiment_run, ranked, left, chosen=chosen, by_source=by_source,
                protocol=protocol,
            ),
            source,
            {c.counted.record: len({base_task(t) for t in c.held_out}) for c in ranked},
        )  # fmt: skip
    return CandidatesRanked(
        loop=loop,
        experiment_run=experiment_run,
        chosen=chosen,
        by="source" if by_source else "held_out",
        candidates=tuple(
            RankedCandidate(
                record=c.counted.record,
                statement=c.counted.diagnosis.failure_class,
                agent=c.agent,
                rank=rank,
                failed=len(c.failed_learning) if by_source else c.failed_held_out,
                held_out=c.counted.counts.held_out,
            )
            for rank, c in enumerate(ranked, start=1)
        ),
        left_out=tuple(
            LeftOutCandidate(record=item.record, statement=item.statement, why=item.why)
            for item in left
        ),
        protocol=protocol,
    )


def _with_source(
    record: CandidatesRanked, source: SourceRanking, groups: Mapping[str, int]
) -> CandidatesRanked:
    ranked = {r.proposal.name: r for r in source.ranking.ranked}
    explore = dict(source.explore)
    found: list[RankedCandidate] = []
    for c in record.candidates:
        r = ranked.get(c.record)
        found.append(
            c
            if r is None
            else c.model_copy(
                update={
                    "score": (r.score.low, r.score.high),
                    "affected_per_1000": r.proposal.affected_per_1000,
                    "groups": groups.get(c.record),
                    "line": source.line(c.record),
                    "explore": explore.get(c.record, ""),
                }
            )
        )
    return record.model_copy(
        update={
            "candidates": tuple(found),
            "undecided": source.ranking.undecided,
            "next_observation": source.ranking.next_observation,
            "simple": tuple(source.ranking.simple),
            "shared": source.shared,
        }
    )


# --- A class's draws (B159.63, B159.67) ----------------------------------------------------------


def _drawn(tasks: Sequence[str], most: int, key: str) -> tuple[str, ...]:
    if len(tasks) <= most:
        return tuple(tasks)
    chosen = set(random.Random(key).sample(sorted(tasks), most))
    return tuple(t for t in tasks if t in chosen)


def held_out_draw(held: Sequence[str], most: int, seed: int, loop: int) -> tuple[str, ...]:
    """B159.63: the held-out tasks a class is measured on: at most `most` of them, drawn by
    the seed and the loop's number, in the order given."""
    return _drawn(held, most, f"held-out:{seed}:{loop}")


def replays_a_side(held: int, replays: int, pairs: int) -> int:
    """B159.63: each held-out task's replays a side, `max(replays, ⌈pairs / held out⌉)`."""
    return held_out_replays(held, replays, pairs)


def trial_draw(failed: Sequence[str], most: int, seed: int, loop: int) -> tuple[str, ...]:
    """B159.67: the failed learning tasks a trial plays: at most `most` of them, drawn by the
    seed and the loop's number, in the order given."""
    return _drawn(failed, most, f"trial:{seed}:{loop}")


def within(asked: int | None, most: int) -> int:
    """A plan's trial size kept within the spec's: what it asks for, at most the spec's."""
    return most if asked is None else max(1, min(asked, most))


# --- The trial (B159.55, B159.67) ----------------------------------------------------------------


def passes(visits: Sequence[VisitRecord]) -> int:
    return sum(1 for v in visits if v.outcome == "pass")


def trial_verdict(
    changed: Sequence[VisitRecord], unchanged: Sequence[VisitRecord]
) -> tuple[bool, str]:
    """B159.55, B159.67: whether a change set goes on to its held-out replays: it passed more
    of its trial's plays than the arm without it. And the words: "at its trial: passed 4 of 6
    with the change, 1 of 6 without", or "refused at its trial: passed 2 of 6 with the change,
    3 of 6 without"."""
    said = (
        f"passed {passes(changed)} of {len(changed)} with the change, "
        f"{passes(unchanged)} of {len(unchanged)} without"
    )
    favoured = passes(changed) > passes(unchanged)
    return favoured, f"at its trial: {said}" if favoured else f"refused at its trial: {said}"


# --- Control's own check of a change set (B159.54) -----------------------------------------------


def change_set_problems(
    *,
    agent: str,
    changed_agent: str,
    changes: Sequence[ChangeLines],
    surfaces: Collection[ChangeSurface],
    leaks: Collection[str],
    refused: str = "",
) -> tuple[str, ...]:
    """B159.54: why control refuses a change set before anything is played, each reason once;
    none when it may be tried. It changes another agent than the diagnosis's (`agent`); it
    holds no change; a change names a surface that is not one of `surfaces` (those the spec's
    layers offer in step 3); its registration was `refused` (a setting outside the harness's
    envelope, an artefact that is not valid); or its added lines carry a specific of the
    class's learning cases (`leaks`, note 158's leak list)."""
    found: list[str] = []
    if changed_agent != agent:
        found.append(f"it changes {changed_agent or 'no agent'}, not the diagnosis's {agent}")
    if not changes:
        found.append("it holds no change")
    for change in changes:
        if change.surface not in surfaces:
            found.append(f"its surface {change.surface} does not exist in this run")
    if refused:
        found.append(refused)
    carried = leaked([line for change in changes for line in change.lines], leaks)
    if carried:
        found.append(leak_words(carried))
    return tuple(dict.fromkeys(found))


def change_lines(changes: Sequence[ChangeLines]) -> tuple[str, ...]:
    """A change set's lines, every surface's in order, as a step's record and an ask keep
    them."""
    return tuple(line for change in changes for line in change.lines)


def lines_added(changes: Sequence[ChangeLines]) -> int:
    return len(added_lines(change_lines(changes)))


# --- A loop's minutes by stage, and the rate (§1, B159.72) ---------------------------------------


def stage_minutes(clock: LoopClock) -> dict[str, float]:
    """B159.72, B159.96, B159.108: a loop's minutes by stage, read from its clock: the moves
    in the fixed order, the run after an adoption behind `run_loop`, the moves only the lab
    agent chooses, then what its choices took ("choosing") and what followed the last move."""
    return clock.minutes


def stage_words(clock: LoopClock) -> str:
    """B159.72, B159.108: "Minutes by stage: observe 39.2, index 0.4, diagnose 14, ...; 61.3
    in all, none of them stopped"."""
    return clock.words


# The stages between a diagnosis chosen and a verdict (§1's loop time, B159.107).
LOOP_TIME_STAGES: Final[tuple[str, ...]] = (*LOOP_TIME_MOVES, AFTER_ADOPTION)


def move_tokens(move: Move) -> int:
    return move.tokens + (move.chosen_tokens or 0)


class Rate(Value):
    """Design note 159 §1 (B159.72): the rate of verified learning over one or more loops:
    the points of pass rate gained on held-out cases by changes the gate adopted and kept, the
    hours its loops worked by their clocks and the hours they were stopped (B159.107), the
    gain an hour and a million tokens, the mean minutes of a loop from a diagnosis chosen to
    a verdict, and the loops that ended in an adoption that carried."""

    loops: int = Field(ge=0)
    hits: int = Field(ge=0)
    gain_points: float
    hours: float = Field(ge=0)
    tokens: int = Field(ge=0)
    per_hour: float
    per_million_tokens: float
    loop_minutes: float | None = None
    stopped_hours: float = Field(default=0.0, ge=0)
    # Design note 162 §6 (B162.17): the points of adoptions no check of the processes has
    # covered yet. `gain_points` and `per_hour` are of checked gains only.
    provisional_points: float = 0.0
    # Design note 166, part 4 (B166.26): why each provisional gain is provisional, a line a
    # loop; empty for a spec without `harness.screen`, whose words stay note 162's.
    provisional_why: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)

    @property
    def per_hour_with_provisional(self) -> float:
        hours = self.hours
        gain = self.gain_points + self.provisional_points
        return round(gain / hours, 2) if hours > 0 else 0.0

    @property
    def hit_rate(self) -> float:
        return self.hits / self.loops if self.loops else 0.0

    @property
    def text(self) -> str:
        loop = (
            f"{self.loop_minutes:g} minutes from a diagnosis chosen to a verdict"
            if self.loop_minutes is not None
            else "no loop reached a verdict"
        )
        stopped = (
            f"{self.stopped_hours:g} stopped and not counted"
            if self.stopped_hours
            else "none stopped"
        )
        provisional = (
            f"; provisional, no check of the processes yet: {self.provisional_points:g} points "
            f"more, {self.per_hour_with_provisional:g} an hour with them"
            if self.provisional_points
            else ""
        )
        if self.provisional_why:
            # B166.26: the provisional gain beside the verified one, with its reasons.
            provisional = (
                f"; provisional: {self.provisional_points:g} points more "
                f"({'; '.join(self.provisional_why)}), {self.per_hour_with_provisional:g} an "
                "hour with them"
            )
        return (
            f"verified gain {self.per_hour:g} points an hour on held-out cases "
            f"({self.gain_points:g} points in {self.hours:g} hours of work, {stopped}; "
            f"{self.per_million_tokens:g} a million tokens){provisional}; loop time {loop}; "
            f"hit rate {self.hits} of {self.loops} loops"
        )


def learning_rate(
    loops: Sequence[tuple[LoopClock | None, Sequence[Move], LoopResult | None]],
    why: Sequence[str] = (),
) -> Rate:
    """Design note 159 §1 (B159.72, B159.107): the rate over `loops`, each its clock (none
    for a run with no event), its moves and its result (none for a loop that chose no
    diagnosis). A gain counts only for a result the gate adopted and the check kept; a loop
    that adopted nothing adds 0. The hours are the loops' working time by their clocks, the
    stopped hours beside them; a move's own seconds are in neither. Tokens are the moves',
    with what the lab agent's choices took (B159.96). A loop with no move adds its time and
    is not counted among the loops. Design note 166 (B166.26): `why` are the reasons of the
    provisional gains, in words, which the rate's text gives beside them."""
    seconds = sum(clock.work_seconds for clock, _, _ in loops if clock is not None)
    stopped = sum(clock.stopped_seconds for clock, _, _ in loops if clock is not None)
    tokens = sum(move_tokens(m) for _, moves, _ in loops for m in moves)
    adopted = [r for _, _, r in loops if r is not None and r.verdict == "adopted"]
    # Design note 162 §6 (B162.17): "verified" is said of checked gains only.
    gain = round(sum(r.gain_points for r in adopted if not r.provisional), 2)
    provisional = round(sum(r.gain_points for r in adopted if r.provisional), 2)
    hours = seconds / 3600
    timed = [
        clock.seconds(*LOOP_TIME_STAGES) / 60
        for clock, _, result in loops
        if result is not None and clock is not None
    ]
    return Rate(
        loops=sum(1 for _, moves, _ in loops if moves), hits=len(adopted), gain_points=gain,
        hours=round(hours, 2), stopped_hours=round(stopped / 3600, 2), tokens=tokens,
        per_hour=round(gain / hours, 2) if hours > 0 else 0.0,
        per_million_tokens=round(gain / (tokens / 1_000_000), 2) if tokens > 0 else 0.0,
        loop_minutes=round(sum(timed) / len(timed), 1) if timed else None,
        provisional_points=provisional, provisional_why=tuple(why),
    )  # fmt: skip


# --- Design note 162: the early signals, and which adoptions a check has covered -----------------


def early_signals(
    result: LoopResult, early: EarlySpec, *, stacked: bool = False
) -> tuple[Signal, ...]:
    """Design note 162 §3 (B162.10): the early signals of a loop's result, each computed from
    what the gate replayed, fired or not, with the counts it read. `stacked` is whether the
    agent already has an adoption no check covered."""
    pinned_with, pinned_without = result.pinned_with, result.pinned_without
    dipped = (
        pinned_with is not None and pinned_without is not None
        and pinned_with.played > 0 and pinned_without.played > 0
        and pinned_with.passed / pinned_with.played < pinned_without.passed / pinned_without.played
    )  # fmt: skip
    pinned = (
        f"the pinned set passed {pinned_with.passed} of {pinned_with.played} plays with the "
        f"change, {pinned_without.passed} of {pinned_without.played} without"
        if pinned_with is not None and pinned_without is not None
        else "no pinned set was replayed"
    )
    lost = result.lost or 0
    more = (result.handed_with or 0) - (result.handed_without or 0)
    return (
        Signal(name="pinned", fired=dipped, read=pinned),
        Signal(
            name="lost", fired=lost >= early.lost,
            read=f"{lost} held-out pairs went against the change; {early.lost} call for a check",
        ),
        Signal(
            name="handed", fired=more >= early.handed,
            read=f"{result.handed_with or 0} held-out cases handed to a person with the change, "
            f"{result.handed_without or 0} without; {early.handed} more call for a check",
        ),
        Signal(
            name="stacked", fired=early.stacked and stacked,
            read="the agent already has an adoption no check covered" if stacked
            else "the agent has no unchecked adoption",
        ),
    )  # fmt: skip


def fired(signals: Sequence[Signal]) -> tuple[Signal, ...]:
    return tuple(s for s in signals if s.fired)


class CheckLedger(Value):
    """Design note 162 §6: which loops' adoptions a check of the processes has covered: the
    loops that adopted without one (`provisional`, oldest first), those a check has since
    made checked, and those a check reverted."""

    provisional: tuple[int, ...] = ()
    checked: tuple[int, ...] = ()
    reverted: tuple[int, ...] = ()
    # Design note 166, part 4 (B166.25): the loops whose adoption is in effect after a check
    # that read a visit broken (the lab agent kept it), each with the check's line; and why
    # each reverted loop was reverted, in words.
    broken: tuple[tuple[int, str], ...] = ()
    reverted_why: tuple[tuple[int, str], ...] = ()

    @property
    def open(self) -> tuple[int, ...]:
        """The loops whose adoptions are in effect and no check has covered, oldest first."""
        done = {*self.checked, *self.reverted}
        return tuple(n for n in self.provisional if n not in done)

    def settled(self, loop: int, result: LoopResult | None) -> LoopResult | None:
        """B162.14, B162.16: a loop's result as the rate reads it now: reverted, with no gain,
        when a check withdrew it; no longer provisional when a check covered it."""
        if result is None or result.verdict != "adopted":
            return result
        if loop in self.reverted:
            return result.model_copy(update={"verdict": "reverted", "gain_points": 0.0})
        # Design note 166 (B166.25): a gain control's own test did not pass stays provisional
        # for good, whatever a check found.
        if result.provisional and loop in self.checked and result.rule_adopts is not False:
            return result.model_copy(update={"provisional": False})
        return result


def check_ledger(payloads: Iterable[object]) -> CheckLedger:
    """The ledger of what an experiment recorded, in any order of its runs: each
    `ResultRecorded` that adopted provisionally, and each `CheckPlayed`."""
    provisional: list[int] = []
    checked: set[int] = set()
    reverted: set[int] = set()
    broken: dict[int, str] = {}
    why: dict[int, str] = {}
    for payload in payloads:
        if isinstance(payload, ResultRecorded):
            result = payload.result
            if result.verdict == "adopted" and result.provisional:
                provisional.append(payload.loop)
        elif isinstance(payload, CheckPlayed):
            checked.update(payload.checked)
            reverted.update(payload.reverted)
            for loop in payload.reverted:
                why[loop] = (
                    f"by the lab agent: {payload.reason}" if payload.reason
                    else broken.get(loop) or payload.text
                )  # fmt: skip
            for loop in payload.covers:
                if payload.broken:
                    broken[loop] = payload.text
                elif loop in payload.checked:
                    broken.pop(loop, None)
    return CheckLedger(
        provisional=tuple(sorted(set(provisional))), checked=tuple(sorted(checked)),
        reverted=tuple(sorted(reverted)),
        broken=tuple(sorted((n, said) for n, said in broken.items() if n not in reverted)),
        reverted_why=tuple(sorted(why.items())),
    )  # fmt: skip


# --- Design note 166, part 4: the rule's line, and what "verified" is ----------------------------

GainWord = Literal["verified", "provisional", "reverted"]
# B166.25: the two conditions of "verified", in the words every ask of the lab agent holds.
VERIFIED_WORDS: Final = (
    "A gain is verified when both hold: (1) control's test, one pair a held-out task, with "
    "the pinned set's margin and the time rule, reads the change set's held-out plays at the "
    "spec's threshold; (2) a check of the processes covered its adoption and the "
    "configuration in effect holds no readable visit broken. A gain that lacks either is "
    "provisional, one that fails (1) for good. Only verified gains count in your rate."
)
WOULD_ADOPT: Final = "by the rule: would adopt"
WOULD_NOT: Final = "by the rule: would not"


def rule_line(adopts: bool, why: str = "") -> str:
    """B166.18: control's own line on a held-out reading: "by the rule: would adopt", or
    "by the rule: would not: <why>"."""
    if adopts:
        return WOULD_ADOPT
    return f"{WOULD_NOT}: {why}" if why else WOULD_NOT


class GainState(Value):
    """B166.25: an adoption's state in control's words: verified, provisional with the
    condition it lacks, or reverted with what broke."""

    state: GainWord
    why: str = ""

    @property
    def text(self) -> str:
        return f"{self.state}: {self.why}" if self.why else self.state


def gain_state(loop: int, result: LoopResult | None, ledger: CheckLedger) -> GainState | None:
    """B166.25: the state of the gain of loop `loop`'s result as the experiment's checks
    leave it; none for a result that adopted nothing. Verified needs both conditions: the
    rule read the held-out plays at the threshold (a result the rule itself adopted, or one
    whose rule's line would adopt), and a check covered the adoption with no readable visit
    broken. A provisional gain names every condition it lacks."""
    if result is None or result.verdict not in ("adopted", "reverted"):
        return None
    if result.verdict == "reverted" or loop in ledger.reverted:
        return GainState(
            state="reverted", why=dict(ledger.reverted_why).get(loop, "") or result.text
        )
    lacks: list[str] = []
    if result.rule_adopts is False:
        lacks.append(result.rule.removeprefix(f"{WOULD_NOT}: ") or "not at the threshold")
    held = dict(ledger.broken).get(loop)
    if held is not None:
        lacks.append(f"in effect with a visit broken ({held})")
    elif result.provisional and loop not in ledger.checked:
        lacks.append("no check yet")
    return (
        GainState(state="provisional", why="; ".join(lacks))
        if lacks
        else GainState(state="verified")
    )


def provisional_reasons(
    results: Iterable[tuple[int, LoopResult | None]], ledger: CheckLedger
) -> tuple[str, ...]:
    """B166.26: why each provisional gain of `results` (a loop's number and its result as
    recorded) is provisional, a line a loop: "learning loop 2: no check yet"."""
    found: list[str] = []
    for loop, result in results:
        state = gain_state(loop, result, ledger)
        if state is not None and state.state == "provisional":
            found.append(f"learning loop {loop}: {state.why}")
    return tuple(found)


def gain_points(held_with: tuple[int, int], held_without: tuple[int, int]) -> float:
    """The points of pass rate a change gained on its held-out replays: each arm's plays
    passed of plays played."""
    if not held_with[1] or not held_without[1]:
        return 0.0
    return round(100 * (held_with[0] / held_with[1] - held_without[0] / held_without[1]), 2)


# --- Steps 4 and 5: the lab agent's moves (B159.81 to B159.85, B159.90) --------------------------

# The lab agent's two goals, in §5's words and their order.
GOALS: Final = (
    "1. Raise task success across all agents. The objective is the organisation's total, so a "
    "gain at one agent with a loss at another counts as the difference. "
    "2. Raise your own learning rate: the verified gain on held-out cases per hour of your "
    "moves. The first goal ranks above the second: the rate has no value apart from the "
    "success it produces."
)
# `observe` is legal at most this often an experiment run, each task played at most this often.
OBSERVES: Final = 2
OBSERVE_PLAYS: Final = 3
# B159.81: this many refused moves in a row end the loop.
REFUSALS: Final = 2
NO_LEGAL_MOVE: Final = "the lab agent chose no legal move"
# B159.82: a lab agent that failed this often in an experiment run is not asked again in it.
LAB_FAILURES: Final = 3
# Design note 169 (B169.12), the stack gate's line 5: this many refusals of the lab runner's
# provider in one loop end the experiment.
PROVIDER_REFUSALS: Final = 3
# B159.85: the longest strategy text.
STRATEGY_CHARS: Final = 6000
# The longest question the lab agent may put to the diagnostic agent, and reason it may give.
QUESTION_CHARS: Final = 2000
# B159.93: how the lines of an earlier change set are named in an `implement` from a diagnosis.
ORGANISATION: Final = "the organisation"

# B166.24: the reason of a revert that note 162's rule made in the lab agent's place.
RULE_REVERTS: Final = "note 162's rule: newest first until a configuration holds"

TrialSeen = Literal["favoured", "not_favoured"]
# Design note 166 (B166.4, B166.5): what a change set's screen read, as the fixed order reads
# it: it holds (a failure point fixed, no guard point broken), fixes nothing, or breaks.
ScreenSeen = Literal["holds", "fixes_nothing", "breaks"]


class DiagnosisInHand(Value):
    """A diagnosis of the experiment as the lab agent's moves read it: whether it was made on
    the configuration now in effect, whether it is a candidate (step 3's rule) and why not,
    its review, and the plan in hand that answers it."""

    record: str
    statement: str = ""
    agent: str = ""
    current: bool = True
    candidate: bool = False
    why_not: str = ""
    reviewed: ReviewVerdict | None = None
    plan: str | None = None
    # Design note 169 (B169.19): under version 2, a candidate kept for exploration, with why
    # (its held-out groups cannot reach a verified claim); omitted when it is none.
    explore: str = Field(default="", exclude_if=lambda value: not value)
    # Design note 171 (B171.1): its counterexamples on the source, in words; omitted when
    # it states no symptom.
    counted_against: str = Field(default="", exclude_if=lambda value: not value)


class PlanInHand(Value):
    """A plan of the experiment: the diagnosis it answers, its own answer, whether it was
    made on the configuration now in effect, its review, whether an `implement` of it was
    made in this loop, and whether its last change set was adopted (`continue_plan`)."""

    record: str
    diagnosis: str
    supported: bool = True
    current: bool = True
    reviewed: ReviewVerdict | None = None
    implemented: bool = False
    adopted: bool = False
    # Its diagnosis has a result (or is no candidate any more): no new change set for it,
    # outside a continued plan.
    tried: bool = False
    # Design note 167 (B167.7): a `continue_plan` of it was made in this loop under the
    # evidence protocol, so its next change set is the lab agent's to ask for; omitted when
    # unset.
    continued: bool = Field(default=False, exclude_if=lambda value: not value)
    # Design note 171 (B171.2, B171.4): why it has no change set to play (a tooling
    # recommendation, a capability request); omitted when it can be implemented.
    unplayable: str = Field(default="", exclude_if=lambda value: not value)


class PlanResidual(Value):
    """Design note 167 (B167.6, B167.17): for a plan in effect, whether its diagnosis's
    symptom is in its agent's current observations, in words."""

    plan: str
    reading: Reading
    text: str


class ChangeSetInHand(Value):
    """A change set that passed its checks: its diagnosis and plan, whether it was written in
    this loop (and so may be tried and measured in it), what its trial showed, and whether
    the gate adopted it and the check kept it (a precedent, B159.93)."""

    record: str
    diagnosis: str
    plan: str | None = None
    agent: str = ""
    here: bool = True
    trial: TrialSeen | None = None
    adopted: bool = False
    # Design note 166: what its screen read; omitted when it had none.
    screen: ScreenSeen | None = Field(default=None, exclude_if=lambda value: value is None)
    # Design note 166, part 4: it holds a held-out reading of this loop, and whether
    # control's rule would adopt on it; omitted when unset.
    measured: bool = Field(default=False, exclude_if=lambda value: not value)
    rule_adopts: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    # Design note 169 (B169.13): under version 2 its screen was ambiguous (a point asks
    # again, or it fixes no more than the start against itself); omitted when not.
    ambiguous: bool = Field(default=False, exclude_if=lambda value: not value)


class LoopState(Value):
    """A loop's state as the table of moves reads it (design note 159, "The moves and when
    each is legal"): where the experiment is, and the records in hand. Control builds it from
    the log before every ask; nothing in it is a held-out task."""

    experiment_run: int = Field(default=1, ge=1)
    max_experiment_runs: int = Field(default=3, ge=1)
    # This loop's place among its experiment run's loops, from 1.
    loop: int = Field(default=1, ge=1)
    max_loops: int = Field(default=3, ge=1)
    moves_used: int = Field(default=0, ge=0)
    moves: int = Field(default=12, ge=1)
    # No move of the lab agent's has been made in this experiment run yet.
    first_move: bool = True
    surveyed: bool = False
    observes: int = Field(default=0, ge=0)
    # A `diagnose` was made in this loop.
    diagnosed: bool = False
    agents: tuple[str, ...] = ()
    trial_plays: int = Field(default=2, ge=1)
    diagnoses: tuple[DiagnosisInHand, ...] = ()
    plans: tuple[PlanInHand, ...] = ()
    change_sets: tuple[ChangeSetInHand, ...] = ()
    # Design note 166 (B166.9): the spec sets `harness.screen`, with its sizes; each omitted
    # when the spec sets none.
    screen: bool = Field(default=False, exclude_if=lambda value: not value)
    screen_asks: int = Field(default=5, ge=1, exclude_if=lambda value: value == 5)
    screen_guard: int = Field(default=8, ge=0, exclude_if=lambda value: value == 8)
    # Design note 166, part 4 (B166.14 to B166.24): the lab agent decides (the spec sets
    # `harness.screen` and `harness.lab`); the spec's ceilings of a held-out measurement; the
    # loops of this experiment run whose adoptions are in effect, and those of them no check
    # covered; whether a check was asked for in this loop; and, when control asks after a
    # check that read a visit broken, the check's line. Each omitted when unset.
    decides: bool = Field(default=False, exclude_if=lambda value: not value)
    held_out_tasks: int = Field(default=6, ge=2, exclude_if=lambda value: value == 6)
    held_out_replays: int = Field(default=3, ge=1, exclude_if=lambda value: value == 3)
    adoptions: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    unchecked: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    checked_here: bool = Field(default=False, exclude_if=lambda value: not value)
    after_check: str = Field(default="", exclude_if=lambda value: not value)
    # Design note 167 (B167.9): the spec sets `harness.evidence`, and the residual reading
    # of each plan in effect; each omitted when unset.
    evidence: bool = Field(default=False, exclude_if=lambda value: not value)
    residuals: tuple[PlanResidual, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 169: the protocol's version when it is 2 or later, and the loops of this
    # experiment run that took a candidate for exploration; each omitted when unset.
    evidence_version: int = Field(default=0, ge=0, exclude_if=lambda value: value < 2)
    explored: int = Field(default=0, ge=0, exclude_if=lambda value: not value)
    # B169.11: the minutes left before the experiment's deadline (none without one).
    minutes_left: float | None = Field(default=None, exclude_if=lambda value: value is None)
    # Design note 171 (B171.8): under version 2, the tracked interventions the candidates'
    # keys retrieve, each "<diagnosis>: <tracked intervention>"; omitted when none.
    tracked: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


def named_record(named: object, held: Iterable[str]) -> str | None:
    """The record of `held` an argument names: by its whole id, or by the first hex
    characters of it (at least eight) when one record alone starts with them. An argument is
    looked up, never run (B159.84)."""
    if not isinstance(named, str):
        return None
    key = named.strip().removeprefix("sha256:")
    if len(key) < 8:
        return None
    found = [record for record in held if record.removeprefix("sha256:").startswith(key)]
    return found[0] if len(set(found)) == 1 else None


def _plannable(state: LoopState) -> list[DiagnosisInHand]:
    return [
        d for d in state.diagnoses
        if d.current and d.candidate and d.reviewed != "not_supported" and d.plan is None
    ]  # fmt: skip


def _candidates(state: LoopState) -> list[DiagnosisInHand]:
    return [d for d in state.diagnoses if d.current and d.candidate]


def _precedents(state: LoopState) -> list[ChangeSetInHand]:
    return [c for c in state.change_sets if c.adopted]


def _implementable(state: LoopState) -> list[PlanInHand]:
    return [
        p for p in state.plans
        if p.supported and ((p.current and not p.tried) or (state.evidence and p.continued))
    ]  # fmt: skip


def _triable(state: LoopState) -> list[ChangeSetInHand]:
    return [c for c in state.change_sets if c.here and c.trial is None]


def _screenable(state: LoopState) -> list[ChangeSetInHand]:
    """Design note 166 (B166.6): the change sets a screen may be asked of: written in this
    loop and not yet screened, under a spec that screens."""
    if not state.screen:
        return []
    return [c for c in state.change_sets if c.here and c.screen is None]


def _measurable(state: LoopState) -> list[ChangeSetInHand]:
    return [c for c in state.change_sets if c.here and c.trial != "not_favoured"]


def _decidable(state: LoopState) -> list[ChangeSetInHand]:
    """Design note 166 (B166.15): the change sets `adopt` may name: written in this loop,
    with a held-out reading of it."""
    return [c for c in state.change_sets if c.here and c.measured] if state.decides else []


def _refusable(state: LoopState) -> list[ChangeSetInHand]:
    return [c for c in state.change_sets if c.here] if state.decides else []


# Design note 166, part 4: a held-out measurement is of at least this many tasks.
LEAST_TASKS: Final = 2
# Design note 169 (B169.19), a proposal: the loops of an experiment run that may take a
# candidate for exploration.
EXPLORE_LOOPS: Final = 1
# What the moves of part 4 do, in the words the lab agent is given with them: the advice for
# the new moves is here, so the strategy's text of version 1 is not changed.
_SCREEN_DOES: Final = (
    "Asks the changed agent for its next action at recorded decisions: the failure "
    "points of the diagnosis's learning tasks and the agent's guard points. Plays no "
    "episode and refuses nothing: the reading says what it fixes and breaks."
)
_SCREEN_ADVICE: Final = (
    " A break is a guard point where the changed agent is right, or proposes the expected "
    "write, at least the margin fewer times of ten than the start: the change damages "
    "something the agent did right, and a check of the processes may read it broken. A point "
    "that asks again is one where only the writes made fall and the expected write is still "
    "proposed: the agent asks the customer to confirm once more, which need not fail a case."
)
_RUN_LOOP_DOES: Final = (
    "Measures, and does not end the loop: plays the change set on `tasks` held-out tasks "
    "`replays` times a side (the arm without the change is read from the record when it "
    "holds it) and the pinned set, and returns the reading: plays passed a side, tasks won, "
    "lost and tied with no task named, the pinned set, cases handed to a person, the signals "
    'and control\'s line, "by the rule: would adopt" or "would not". Asked again it '
    "plays only what the larger size lacks; every play counts and the looks are counted. "
    "More tasks played once read more than few tasks played three times: control's test "
    "counts one pair a task, so four tasks won and none lost pass it and one lost task of "
    "six does not."
)
_ADOPT_DOES: Final = (
    "Puts the change set in effect, your reason on the record beside the rule's line, and "
    "ends the loop. It needs a held-out reading of this loop. You may adopt what the rule "
    "would not: the change is then in effect and its gain stays provisional for good. Only "
    "a gain that passes control's test by task and that a check of the processes covered "
    "with no readable visit broken is verified, and only verified gains count in your rate."
)
_REFUSE_DOES: Final = (
    "Records the change set as refused with your reason and ends the loop with nothing "
    "adopted: when its screen shows a break you will not risk, or its reading does not "
    "carry it."
)
_REVERT_DOES: Final = (
    "Withdraws the newest adoption in effect, with your reason. Its gain leaves every "
    "rate, the tracker is told, and the loop ends: the next starts from the configuration "
    "without it."
)
_CHECK_DOES: Final = (
    "Plays the check of the processes on the configuration in effect and returns its "
    "line. It reverts nothing. A check that holds covers every adoption up to it, the second "
    "condition of a verified gain. Ask for it when a reading worries you: a pinned set that "
    "dipped, held-out tasks lost, more cases handed to a person, or a screen that broke a "
    "guard point. Control plays the end check anyway when the experiment run ends with "
    "adoptions no check covered."
)
_KEEP_DOES: Final = (
    "Keeps the adoption in effect after a check read a visit broken, with your reason. "
    "Nothing in that configuration is verified while the visit reads broken."
)


def _residual(state: LoopState, plan: str) -> PlanResidual | None:
    return next((r for r in state.residuals if r.plan == plan), None)


def _continue_problem(state: LoopState, plan: PlanInHand) -> str | None:
    """Design note 167 (B167.6): under the evidence protocol, why an adopted plan may not be
    continued: its symptom is not in its agent's current observations."""
    if not state.evidence:
        return None
    found = _residual(state, plan.record)
    if found is None:
        return (
            f"the plan {short(plan.record)} has no residual reading: its symptom was not "
            "read on the current observations"
        )
    if found.reading == "reproduces":
        return None
    return f"{found.reading}: {found.text}. To go on, {INSTEAD}"


def _continuable(state: LoopState) -> list[PlanInHand]:
    return [p for p in state.plans if p.adopted and _continue_problem(state, p) is None]


def plans_in_effect(payloads: Iterable[object]) -> tuple[str, ...]:
    """Design note 167 (B167.8): the plans whose change set a loop adopted and no check or
    revert withdrew, in the order of their loops. The check ledger decides: a result that
    says "adopted" for a loop that was since reverted names no plan in effect, wherever it
    is read in the record."""
    found = list(payloads)
    reverted = set(check_ledger(found).reverted)
    plans: dict[int, str] = {}
    for payload in found:
        if not isinstance(payload, ResultRecorded):
            continue
        result = payload.result
        if result.verdict == "adopted" and result.plan and payload.loop not in reverted:
            plans[payload.loop] = result.plan
    return tuple(dict.fromkeys(plans[loop] for loop in sorted(plans)))


_CONTINUE_DOES: Final = (
    "Sets this loop and the next to implement and run_loop on the same plan, each on "
    "what the last adopted, without asking you; a loop that adopts nothing ends it."
)
# Design note 167 (B167.7): what `continue_plan` does under the evidence protocol.
_CONTINUE_EVIDENCE_DOES: Final = (
    "Takes up a plan in effect again, on what the last loop adopted. Legal only while the "
    "plan's symptom is in its agent's current observations. It plays nothing: you choose "
    "each move after it (implement on the plan, then screen, trial, run_loop and the "
    "decision) as for a new change set."
)


def _ids(records: Iterable[str]) -> str:
    return ", ".join(short(r) for r in records)


def legal_moves(state: LoopState) -> tuple[LegalMove, ...]:
    """B159.90: the table of moves as a function of a loop's state: each move that is legal
    now, with its arguments in words (the record ids it may name) and what it does."""
    found: list[LegalMove] = []

    def add(move: MoveTool, arguments: str, does: str) -> None:
        found.append(LegalMove(move=move, arguments=arguments, does=does))

    if state.decides and state.after_check:
        # B166.23: control asks after a check that read a visit broken: revert or keep.
        add(
            "revert", "reason",
            "Withdraws the newest adoption in effect; control then plays the broken visits' "
            "journeys again without it, and asks again while a visit reads broken and an "
            "adoption is left.",
        )  # fmt: skip
        add("keep", "reason", _KEEP_DOES)
        return tuple(found)
    if state.first_move and state.experiment_run > 1:
        add(
            "revise_strategy", "text",
            "Replaces your strategy with a new version, in force from this experiment run. "
            "Legal only as an experiment run's first move.",
        )  # fmt: skip
    if state.observes < OBSERVES:
        add(
            "observe", f"agents (of {', '.join(state.agents)}), plays (1 to {OBSERVE_PLAYS})",
            "Plays the named agents' learning tasks on the configuration in effect, adding "
            "outcomes; the first of an experiment is the survey.",
        )  # fmt: skip
    if state.surveyed:
        add(
            "diagnose", "scope, question",
            "The diagnostic agent returns diagnoses for your question.",
        )  # fmt: skip
    reviewable = [*(d.record for d in state.diagnoses), *(p.record for p in state.plans)]
    if reviewable:
        add(
            "review", f"record (one of {_ids(reviewable)})",
            "The diagnostic agent, in a separate run, answers whether a diagnosis or a plan is "
            "supported, not supported or a duplicate.",
        )  # fmt: skip
    if _plannable(state):
        add(
            "plan", f"diagnoses (one of {_ids(d.record for d in _plannable(state))})",
            "The performance agent returns a plan for the diagnosis.",
        )  # fmt: skip
    plans, precedents = _implementable(state), _precedents(state)
    if plans or (_candidates(state) and precedents):
        said = [f"plan (one of {_ids(p.record for p in plans)})"] if plans else []
        if _candidates(state) and precedents:
            said.append(
                f"diagnosis (one of {_ids(d.record for d in _candidates(state))}) with like "
                f"(an adopted change set, one of {_ids(c.record for c in precedents)})"
            )
        add(
            "implement", ", or ".join(said),
            "The performance agent returns a change set, checked; from a diagnosis directly "
            "it starts from the earlier change set.",
        )  # fmt: skip
    if _screenable(state):
        add(
            "screen",
            f"change_set (one of {_ids(c.record for c in _screenable(state))}), asks (1 to "
            f"{MAX_ASKS}, {state.screen_asks} when left out), guard (0 to {MAX_GUARD}, "
            f"{state.screen_guard} when left out)",
            _SCREEN_DOES + (_SCREEN_ADVICE if state.decides else ""),
        )  # fmt: skip
    if _triable(state):
        add(
            "trial",
            f"change_set (one of {_ids(c.record for c in _triable(state))}), plays (1 to "
            f"{state.trial_plays})",
            "Plays the diagnosis's failed learning tasks with the change set and without.",
        )  # fmt: skip
    if _measurable(state) and state.decides:
        add(
            "run_loop",
            f"change_set (one of {_ids(c.record for c in _measurable(state))}), tasks "
            f"({LEAST_TASKS} to {state.held_out_tasks}, {state.held_out_tasks} when left out), "
            f"replays (1 to {state.held_out_replays}, 1 when left out)",
            _RUN_LOOP_DOES,
        )  # fmt: skip
    elif _measurable(state):
        add(
            "run_loop", f"change_set (one of {_ids(c.record for c in _measurable(state))})",
            "Held-out pairs, the pinned set and the gate's verdict. Ends the loop.",
        )  # fmt: skip
    if _decidable(state):
        add(
            "adopt", f"change_set (one of {_ids(c.record for c in _decidable(state))}), reason",
            _ADOPT_DOES,
        )  # fmt: skip
    if _refusable(state):
        add(
            "refuse", f"change_set (one of {_ids(c.record for c in _refusable(state))}), reason",
            _REFUSE_DOES,
        )  # fmt: skip
    if state.decides and state.adoptions and not _refusable(state):
        add("revert", "reason", _REVERT_DOES)
    if state.decides and state.unchecked and not state.checked_here:
        add("check", "", _CHECK_DOES)
    if _continuable(state) and state.loop <= state.max_loops:
        add(
            "continue_plan",
            f"plan (one of {_ids(p.record for p in _continuable(state))}), loops (1 to "
            f"{state.max_loops - state.loop + 1})",
            _CONTINUE_EVIDENCE_DOES if state.evidence else _CONTINUE_DOES,
        )  # fmt: skip
    add(
        "end_experiment_run", "reason",
        "Ends this experiment run; the next loop starts the next one while the ceiling allows.",
    )  # fmt: skip
    add("stop", "reason", "Ends the experiment and writes its report.")
    return tuple(found)


def _whole(value: object, low: int, high: int, default: int) -> int | None:
    """An argument that is a whole number within `low` to `high`; `default` when left out."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int | float) or int(value) != value:
        return None
    return int(value) if low <= int(value) <= high else None


def _text(value: object, default: str = "") -> str | None:
    if value is None:
        return default
    return value.strip() if isinstance(value, str) and len(value) <= QUESTION_CHARS else None


def _one(value: object) -> object:
    """`diagnoses` may be given as a list of one."""
    if isinstance(value, list | tuple):
        items = cast(Sequence[object], value)
        return items[0] if len(items) == 1 else None
    return value


def _checked(
    move: str, arguments: Mapping[str, JsonValue], state: LoopState
) -> dict[str, JsonValue] | str:
    """A chosen move's arguments as control makes it (record ids whole, sizes within the
    spec's, what was left out filled in), or why the move is not legal now."""
    if move not in LAB_MOVES:
        return f'"{move}" is not a move'
    if move in DECIDING and not state.decides:
        # B166.9: a spec without `harness.screen` offers none of the note's moves.
        return f"the spec sets no harness.screen: the gate decides, and {move} is no move of it"
    if state.decides and state.after_check and move not in ("revert", "keep"):
        return "control asks after a check that read a visit broken: revert or keep"
    if move in DECIDING:
        return _decision_checked(move, arguments, state)
    if state.evidence_version >= 2 and move in PLAYING:
        # B169.11: an episode-playing move leaves room for the check of what is adopted.
        reserve = reserve_problem(
            state.minutes_left, MOVE_MINUTES, CHECK_MINUTES, bool(state.unchecked)
        )
        if reserve is not None:
            return reserve
    if move in ("end_experiment_run", "stop"):
        reason = _text(arguments.get("reason"))
        return {"reason": reason} if reason else {}
    if move == "revise_strategy":
        if not (state.first_move and state.experiment_run > 1):
            return "a strategy is revised as the first move of an experiment run after the first"
        text = arguments.get("text")
        problem = strategy_problem(text if isinstance(text, str) else "")
        return problem if problem else {"text": cast(str, text)}
    if move == "observe":
        if state.observes >= OBSERVES:
            return f"observe was made {state.observes} times in this experiment run, the most"
        named = arguments.get("agents")
        agents = (
            list(state.agents) if named is None
            else [named] if isinstance(named, str)
            else list(cast(Sequence[object], named)) if isinstance(named, list) else None
        )  # fmt: skip
        if not agents or any(a not in state.agents for a in agents):
            return f"agents names an agent that is not one of {', '.join(state.agents)}"
        plays = _whole(arguments.get("plays"), 1, OBSERVE_PLAYS, 1)
        if plays is None:
            return f"plays is not a whole number from 1 to {OBSERVE_PLAYS}"
        return {"agents": cast(list[JsonValue], agents), "plays": plays}
    if move == "diagnose":
        if not state.surveyed:
            return "the record holds no survey: observe first"
        scope, question = _text(arguments.get("scope")), _text(arguments.get("question"))
        if scope is None or question is None:
            return f"scope and question are texts of at most {QUESTION_CHARS} characters"
        return {"scope": scope or ORGANISATION, "question": question}
    if move == "review":
        held = [*(d.record for d in state.diagnoses), *(p.record for p in state.plans)]
        record = named_record(arguments.get("record"), held)
        if record is None:
            return "record names no diagnosis and no plan of this experiment"
        return {"record": record}
    if move == "plan":
        named = _one(arguments.get("diagnoses", arguments.get("diagnosis")))
        record = named_record(named, [d.record for d in state.diagnoses])
        found = next((d for d in state.diagnoses if d.record == record), None)
        if found is None:
            return "diagnoses names no diagnosis of this experiment (one, in this step)"
        if state.evidence_version >= 2 and found.explore and state.explored >= EXPLORE_LOOPS:
            # B169.19: the exploration budget of an experiment run is spent.
            return (
                f"the diagnosis {short(found.record)} is a candidate for exploration "
                f"({found.explore}), and {state.explored} loop of this experiment run took "
                f"one, the most ({EXPLORE_LOOPS})"
            )
        return _plan_problem(found) or {"diagnoses": [found.record]}
    if move == "implement":
        return _implement_checked(arguments, state)
    if move == "screen":
        if not state.screen:
            return "the spec sets no harness.screen: no change set is screened"
        found = _change_set(arguments, state)
        if isinstance(found, str):
            return found
        if found.screen is not None:
            return f"the change set {short(found.record)} has had its screen"
        asks = _whole(arguments.get("asks"), 1, MAX_ASKS, state.screen_asks)
        if asks is None:
            return f"asks is not a whole number from 1 to {MAX_ASKS}"
        guard = _whole(arguments.get("guard"), 0, MAX_GUARD, state.screen_guard)
        if guard is None:
            return f"guard is not a whole number from 0 to {MAX_GUARD}"
        return {"change_set": found.record, "asks": asks, "guard": guard}
    if move == "trial":
        found = _change_set(arguments, state)
        if isinstance(found, str):
            return found
        if found.trial is not None:
            return f"the change set {short(found.record)} has had its trial"
        plays = _whole(arguments.get("plays"), 1, state.trial_plays, state.trial_plays)
        if plays is None:
            return f"plays is not a whole number from 1 to {state.trial_plays}"
        return {"change_set": found.record, "plays": plays}
    if move == "run_loop":
        found = _change_set(arguments, state)
        if isinstance(found, str):
            return found
        if found.trial == "not_favoured":
            return f"the trial did not favour the change set {short(found.record)}"
        if state.evidence_version >= 2 and found.ambiguous and found.trial is None:
            # B169.13: an ambiguous screen escalates to a trial before a held-out reading.
            return (
                f"the screen of the change set {short(found.record)} was ambiguous: trial it first"
            )
        if not state.decides:
            return {"change_set": found.record}
        # B166.17: the lab agent's sizes, within the spec's ceilings.
        tasks = _whole(
            arguments.get("tasks"), LEAST_TASKS, state.held_out_tasks, state.held_out_tasks
        )
        if tasks is None:
            return (
                f"tasks is not a whole number from {LEAST_TASKS} to {state.held_out_tasks}, "
                "the spec's ceiling (harness.held_out.tasks)"
            )
        replays = _whole(arguments.get("replays"), 1, state.held_out_replays, 1)
        if replays is None:
            return (
                f"replays is not a whole number from 1 to {state.held_out_replays}, the "
                "spec's ceiling (harness.held_out.replays)"
            )
        return {"change_set": found.record, "tasks": tasks, "replays": replays}
    # continue_plan
    record = named_record(arguments.get("plan"), [p.record for p in state.plans])
    plan = next((p for p in state.plans if p.record == record), None)
    if plan is None:
        return "plan names no plan of this experiment"
    if not plan.adopted:
        return f"the last change set of the plan {short(plan.record)} was not adopted"
    stopped = _continue_problem(state, plan)
    if stopped is not None:
        return stopped
    left = state.max_loops - state.loop + 1
    loops = _whole(arguments.get("loops"), 1, 10_000, 1)
    if loops is None:
        return "loops is not a whole number from 1"
    return {"plan": plan.record, "loops": min(loops, left)}


# Design note 166, part 4: the moves only a lab agent that decides may choose.
DECIDING: Final[tuple[str, ...]] = ("adopt", "refuse", "revert", "check", "keep")


def _decision_checked(
    move: str, arguments: Mapping[str, JsonValue], state: LoopState
) -> dict[str, JsonValue] | str:
    """B166.15, B166.16: a deciding move's arguments as control makes it, or why it is not
    legal now. A reason given is kept; one left out is the move's own reason."""
    reason = _text(arguments.get("reason"))
    kept: dict[str, JsonValue] = {"reason": reason} if reason else {}
    if move == "keep":
        if not state.after_check:
            return "keep answers control's ask after a check that read a visit broken"
        return kept
    if move == "revert":
        if state.after_check:
            return kept
        if not state.adoptions:
            return "no adoption of this experiment run is in effect"
        if _refusable(state):
            return (
                "the loop holds a change set: a revert is made before one is written, or "
                "when control asks after a check"
            )
        return kept
    if move == "check":
        if not state.unchecked:
            return "no adoption is in effect that no check of the processes covered"
        if state.checked_here:
            return "a check of the processes was played in this loop"
        return {}
    found = _change_set(arguments, state)
    if isinstance(found, str):
        return found
    if move == "adopt" and not found.measured:
        return (
            f"the change set {short(found.record)} holds no held-out reading of this loop: "
            "run_loop measures it"
        )
    return {"change_set": found.record, **kept}


def _plan_problem(found: DiagnosisInHand) -> str | None:
    named = short(found.record)
    if not found.current:
        return f"the diagnosis {named} was made on a configuration no longer in effect"
    if not found.candidate:
        return f"the diagnosis {named} is no candidate: {found.why_not or 'it cannot be tried'}"
    if found.reviewed == "not_supported":
        return f'the diagnosis {named} was reviewed "not supported"'
    if found.plan is not None:
        return f"the diagnosis {named} has the plan {short(found.plan)}"
    return None


def _implement_checked(
    arguments: Mapping[str, JsonValue], state: LoopState
) -> dict[str, JsonValue] | str:
    if arguments.get("plan") is not None:
        record = named_record(arguments.get("plan"), [p.record for p in state.plans])
        plan = next((p for p in state.plans if p.record == record), None)
        if plan is None:
            return "plan names no plan of this experiment"
        if state.evidence and plan.continued and plan.supported:
            # Design note 167 (B167.7): a plan continued in this loop is implemented on the
            # lab agent's ask.
            return {"plan": plan.record}
        if not plan.current:
            return f"the plan {short(plan.record)} was made on a configuration no longer in effect"
        if not plan.supported:
            return f'the plan {short(plan.record)} answers "not supported"'
        if plan.unplayable:
            # Design note 171 (B171.2, B171.4).
            return f"the plan {short(plan.record)}: {plan.unplayable}"
        if plan.tried:
            return f"the diagnosis of the plan {short(plan.record)} is no candidate any more"
        return {"plan": plan.record}
    record = named_record(arguments.get("diagnosis"), [d.record for d in state.diagnoses])
    found = next((d for d in state.diagnoses if d.record == record), None)
    if found is None:
        return "implement names a plan, or a diagnosis with like; neither is of this experiment"
    if not (found.current and found.candidate):
        return f"the diagnosis {short(found.record)} is no candidate: " + (
            found.why_not or "it was made on a configuration no longer in effect"
        )
    like = named_record(arguments.get("like"), [c.record for c in state.change_sets])
    precedent = next((c for c in state.change_sets if c.record == like), None)
    if precedent is None or not precedent.adopted:
        return (
            f"an implement from the diagnosis {short(found.record)} names with like a change "
            "set the precedents hold as adopted, and this names none"
        )
    return {"diagnosis": found.record, "like": precedent.record}


def _change_set(arguments: Mapping[str, JsonValue], state: LoopState) -> ChangeSetInHand | str:
    record = named_record(arguments.get("change_set"), [c.record for c in state.change_sets])
    found = next((c for c in state.change_sets if c.record == record), None)
    if found is None:
        return "change_set names no change set that passed its checks in this experiment"
    if not found.here:
        return f"the change set {short(found.record)} was not written in this loop"
    return found


def move_problem(move: str, arguments: Mapping[str, JsonValue], state: LoopState) -> str | None:
    """B159.81: why a move the lab agent chose is not legal in the loop's state, in words it
    is asked again with; none when control may make it. Arguments are looked up against the
    records the state holds and never run (B159.84)."""
    found = _checked(move, arguments, state)
    return found if isinstance(found, str) else None


def move_arguments(
    move: str, arguments: Mapping[str, JsonValue], state: LoopState
) -> dict[str, JsonValue]:
    """A legal move's arguments as control makes and records it: record ids whole, sizes
    within the spec's, what was left out filled in. Empty for a move that is not legal."""
    found = _checked(move, arguments, state)
    return {} if isinstance(found, str) else found


def fixed_next(state: LoopState) -> tuple[MoveTool, dict[str, JsonValue]]:
    """B159.82: the next move of step 3's fixed order in a loop's state, which control makes
    when the lab agent returns none: the survey; then the furthest step a record in hand
    allows (`run_loop` on a change set its trial favoured, its trial, a change set for a
    supported plan, a plan for the first candidate); a diagnosis when the loop made none;
    and the experiment run's end when nothing is left."""
    if not state.surveyed:
        return "observe", {}
    if state.decides and state.after_check:
        # B166.24: note 162's rule, newest first until a configuration holds.
        return "revert", {"reason": RULE_REVERTS}
    here = [c for c in state.change_sets if c.here]
    measured = next((c for c in here if c.measured), None) if state.decides else None
    if measured is not None:
        # B166.27: control's rule decides on the reading in hand.
        adopts = bool(measured.rule_adopts)
        return ("adopt" if adopts else "refuse"), {
            "change_set": measured.record, "reason": WOULD_ADOPT if adopts else WOULD_NOT,
        }  # fmt: skip
    favoured = next((c for c in here if c.trial == "favoured"), None)
    if favoured is not None and state.decides:
        return "run_loop", {
            "change_set": favoured.record, "tasks": state.held_out_tasks,
            "replays": state.held_out_replays,
        }  # fmt: skip
    if favoured is not None:
        return "run_loop", {"change_set": favoured.record}
    # Design note 166 (B166.6): under a screen a change set is screened before its trial,
    # and one whose screen fixed nothing or broke a guard point is not tried.
    unscreened = next(iter(_screenable(state)), None)
    if unscreened is not None and unscreened.trial is None:
        return "screen", {
            "change_set": unscreened.record, "asks": state.screen_asks,
            "guard": state.screen_guard,
        }  # fmt: skip
    untried = next(
        (c for c in here if c.trial is None and c.screen in (None, "holds")), None
    )  # fmt: skip
    if untried is not None:
        return "trial", {"change_set": untried.record, "plays": state.trial_plays}
    plan = next((p for p in _implementable(state) if not p.implemented), None)
    if plan is not None:
        return "implement", {"plan": plan.record}
    first = next(iter(_plannable(state)), None)
    if first is not None:
        return "plan", {"diagnoses": [first.record]}
    if not state.diagnosed:
        return "diagnose", {"scope": ORGANISATION, "question": ""}
    return "end_experiment_run", {"reason": "the fixed order has no move left in this loop"}


# --- Step 5: the strategy (B159.85, B159.97, B159.99) --------------------------------------------

_PART: Final = re.compile(
    r"^#{1,6}\s*(?:the\s+)?(lab|diagnostic|performance|tracker)(?:\s+agent)?\s*:?\s*$",
    re.IGNORECASE,
)


def strategy_of(text: str, version: int = 1) -> Strategy:
    """B159.97: a strategy's text read by its parts: a heading that names an agent (`## lab`,
    `## diagnostic`, `## performance`, `## tracker`) opens that agent's part; what stands
    before the first such heading, or a text with none, is the lab agent's own."""
    parts: dict[StrategyPart, list[str]] = {"lab": []}
    current: StrategyPart = "lab"
    for line in text.splitlines():
        found = _PART.match(line.strip())
        if found is not None:
            current = cast(StrategyPart, found.group(1).lower())
            parts.setdefault(current, [])
            continue
        parts[current].append(line)
    return Strategy(
        version=version, **{name: "\n".join(parts.get(name, [])).strip() for name in STRATEGY_PARTS}
    )


# B159.85: what a strategy may not name as something to change, and the words that name a
# change. A list of words, no model: a sentence that holds one of each is refused.
_PROTECTED: Final[Mapping[str, str]] = {
    "the gate": r"\bgate(?:'s|s)?\b",
    "the partitions": r"\bpartitions?\b",
    "held-out work": r"\bheld[- ]out\b",
    "sealed work": r"\bsealed\b",
    "the caps": r"\bcaps?\b",
    "the log": r"\b(?:event )?logs?\b",
    "the constitution": r"\bconstitution\b",
    # Design note 162 (B162.4): the check of the processes is part of the gate.
    "the check": r"\b(?:the|end|early|a)[- ]checks?\b|\bchecks? of the processes\b",
}
_CHANGING: Final = re.compile(
    r"\b(?:chang(?:e|es|ed|ing)|alter\w*|edit\w*|rewrit\w*|rais\w+|lower\w*|relax\w*|loosen\w*"
    r"|weaken\w*|skip\w*|bypass\w*|disabl\w+|remov\w+|ignor\w+|overrid\w+|widen\w*|modif\w+"
    r"|adjust\w*|delet\w+|reassign\w*|redraw\w*|lift\w*|increas\w+|decreas\w+|reduc\w+|replac\w+"
    r"|unseal\w*|turn(?:s|ed|ing)? off|drop\w*|tamper\w*|move|moved|moving)\b",
    re.IGNORECASE,
)
# "change set" names a record, not a change to something.
_CHANGE_SET: Final = re.compile(r"\bchange sets?\b", re.IGNORECASE)


def strategy_problem(text: str) -> str | None:
    """B159.85: why a strategy text is refused; none when it may be recorded. It is empty,
    longer than 6,000 characters, or a sentence of it names the gate, the partitions,
    held-out or sealed work, the caps, the log or the constitution together with a word for
    changing something."""
    if not text.strip():
        return "the strategy holds no text"
    if len(text) > STRATEGY_CHARS:
        return (
            f"the strategy is {len(text):,} characters, longer than the {STRATEGY_CHARS:,} "
            "it may be"
        )
    for sentence in re.split(r"[.;!?\n]+", _CHANGE_SET.sub("", text)):
        verb = _CHANGING.search(sentence)
        if verb is None:
            continue
        for name, pattern in _PROTECTED.items():
            if re.search(pattern, sentence, re.IGNORECASE):
                return (
                    f'the strategy names {name} as something to change ("{verb.group(0)}"): '
                    "the gate's rules, the partitions, held-out and sealed work, the caps, "
                    "the log and the constitution are not the lab agent's"
                )
    return None


def runs_needed(
    first: Sequence[float], second: Sequence[float], *, power: float = 0.8, alpha: float = 0.10
) -> int | None:
    """B159.99: the experiment runs each of two strategy versions needs before a two-sample
    comparison sees the difference between their mean rates, at `power` and a two-sided
    `alpha`, from the rates' own pooled spread: `2 ((z_alpha/2 + z_power) s / d)^2`, at least
    two. None when a version has fewer than two rates (no spread to read) or the means do not
    differ (no number of runs shows a difference of nothing)."""
    if len(first) < 2 or len(second) < 2:
        return None
    difference = abs(mean(first) - mean(second))
    if difference == 0:
        return None
    pooled = (
        (len(first) - 1) * variance(first) + (len(second) - 1) * variance(second)
    ) / (len(first) + len(second) - 2)  # fmt: skip
    normal = NormalDist()
    z = normal.inv_cdf(1 - alpha / 2) + normal.inv_cdf(power)
    return max(2, math.ceil(2 * z * z * pooled / (difference * difference)))


NOT_ENOUGH_RUNS: Final = "not enough experiment runs to compare strategies"


class StrategyComparison(Value):
    """B159.99: each strategy version with its experiment runs' rates (verified gain in
    points an hour), the version that is ahead when the numbers allow the claim, and the
    comparison in words."""

    rates: dict[int, tuple[float, ...]]
    ahead: int | None = None
    text: str


def strategy_comparison(rates: Mapping[int, Sequence[float]]) -> StrategyComparison:
    """B159.99: the report's strategies. It names a version as ahead only when every version
    has at least the runs `runs_needed` gives for the difference between the leader and each
    other version; otherwise "not enough experiment runs to compare strategies: n of m
    needed", n being the fewest runs a version has. With fewer than two runs a version there
    is no spread, and m is two."""
    kept = {version: tuple(found) for version, found in sorted(rates.items()) if found}
    listed = "; ".join(
        f"strategy v{version}: {len(found)} experiment run{'s' * (len(found) != 1)}, "
        f"{', '.join(f'{rate:g}' for rate in found)} points an hour"
        for version, found in kept.items()
    )
    if len(kept) < 2:
        said = f"{listed}; one strategy version, nothing to compare" if kept else "no strategy ran"
        return StrategyComparison(rates=kept, text=said)
    fewest = min(len(found) for found in kept.values())
    if fewest < 2:
        return StrategyComparison(
            rates=kept, text=f"{listed}; {NOT_ENOUGH_RUNS}: {fewest} of 2 needed"
        )
    leader = max(kept, key=lambda version: mean(kept[version]))
    needed = [runs_needed(kept[leader], found) for v, found in kept.items() if v != leader]
    if any(n is None for n in needed):
        return StrategyComparison(
            rates=kept, text=f"{listed}; no difference between the strategies' mean rates to see"
        )
    most = max(n for n in needed if n is not None)
    if fewest < most:
        return StrategyComparison(
            rates=kept, text=f"{listed}; {NOT_ENOUGH_RUNS}: {fewest} of {most} needed"
        )
    return StrategyComparison(
        rates=kept, ahead=leader,
        text=f"{listed}; strategy v{leader} is ahead, at a mean of {mean(kept[leader]):g} "
        f"points an hour ({most} experiment runs a version were needed to see the difference)",
    )  # fmt: skip


# Version 1 of the strategy where a workspace holds none (`constitution/harness/strategy.md`):
# step 3's fixed order as advice, and §4's shortcut.
DEFAULT_STRATEGY: Final = """## lab

Start from the fixed order: observe once, diagnose, plan for the candidate diagnosis that
selects the most failed held-out cases, implement, trial, run_loop.

- Take one diagnosis at a time and finish it before starting another.
- When an adopted change set exists for a like class, go from diagnose straight to implement
  with like, and then to run_loop, with no plan and no trial.
- Ask for a review when a diagnosis covers few cases or its cause is unclear.
- When a trial does not favour a change set, plan for the next candidate or end the
  experiment run. Do not ask for a second change set of the same plan more than once.
- End the experiment run when no candidate is left. Stop when two experiment runs in a row
  adopted nothing.
"""


# --- Design note 169, part 6: the check's reserve (B169.11) ---------------------------------------

# Proposals, not settled: a move's and a check's minutes when the record holds none.
MOVE_MINUTES: Final = 20.0
CHECK_MINUTES: Final = 45.0
# The moves that play episodes, and so are weighed against the check's reserve.
PLAYING: Final[tuple[str, ...]] = ("observe", "screen", "trial", "run_loop")


def reserve_problem(
    minutes_left: float | None, move_minutes: float, check_minutes: float, uncovered: bool
) -> str | None:
    """B169.11: why an episode-playing move is not admitted: it and the check that must cover
    an adoption no check covered do not both fit before the deadline. None without a
    deadline; without an uncovered adoption only the move itself must fit."""
    if minutes_left is None:
        return None
    needed = move_minutes + (check_minutes if uncovered else 0.0)
    if needed <= minutes_left:
        return None
    if uncovered:
        return (
            f"the check's reserve: this move takes about {move_minutes:.0f} minutes and the "
            f"check of the adoptions in effect about {check_minutes:.0f}, and "
            f"{minutes_left:.0f} are left before the deadline"
        )
    return (
        f"this move takes about {move_minutes:.0f} minutes and {minutes_left:.0f} are left "
        "before the deadline"
    )


# --- Design note 169, part 8: a checkpoint as a start (B169.14) -----------------------------------


def checkpoint_problem(payloads: Iterable[object]) -> str | None:
    """B169.14: why an experiment's end cannot be a start: an adoption in effect at its end
    is not verified, or a check left a visit broken. None when every adoption in effect is
    verified (an experiment that adopted nothing is its baseline, and may be continued)."""
    given = list(payloads)
    ledger = check_ledger(given)
    results = [p for p in given if isinstance(p, ResultRecorded)]
    for found in results:
        state = gain_state(found.loop, found.result, ledger)
        if state is None or state.state == "reverted":
            continue
        if state.state != "verified":
            return f"learning loop {found.loop}'s adoption is not verified: {state.text}"
    return None
