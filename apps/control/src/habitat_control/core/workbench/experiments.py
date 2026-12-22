"""The experiments and the Experiment page's projection (design note 150 §6). Pure.

An experiment is a baseline condition and the learning loops and proof runs after it; a loop
is the position of a run in it. A loop's marks are the cases its record holds: a loop that
adopted has the old way (its `start`) and the new way (its `after`) over the same cases,
paired by journey id and step index; one that adopted nothing has the cases as it found them.
Each case is addressed by the run that played it (B150.18): a loop's start cites the run
before it. Counts are of steps with the cases beside them, and an outcome not verified is
counted as right nowhere.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from habitat_core.events import CheckPlayed, LabStepped
from habitat_core.lab import PROMOTED
from habitat_core.lab_types import JourneyRecord, PointAnswers, ScreenPoint, VisitPasses
from habitat_core.plays import Plays, learning_shows, visit_passes, visit_verdicts
from habitat_core.record import ExperimentRun
from habitat_core.study_types import ComparisonPair
from habitat_core.verification_types import VerificationMap

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.loop_card import Earlier, harness_changes, loop_card
from habitat_control.core.workbench.reading import (
    LoopFact,
    RunReading,
    case_outcome,
    journey_steps,
)
from habitat_control.core.workbench.types import (
    BaselineRow,
    CaseMarks,
    ChangeOutcome,
    ChartPoint,
    CheckpointVisit,
    ExperimentRow,
    ExperimentsView,
    ExperimentView,
    Headline,
    Honesty,
    LoopChange,
    LoopReason,
    LoopRow,
    LoopVerdict,
    Marks,
    Outcome,
    OutOfReach,
    PeopleChange,
    ProofRow,
    ProofVerdict,
    Tally,
    VisitRate,
)
from habitat_control.core.workbench.words import WHAT, change_sentence, process_title

# Design note 154 §5 (B154.9): the outcome of a change the efficiency rule adopted, and how
# every page ends its sentence.
EFFICIENCY = "promoted_efficiency"
AS_RIGHT_AND_FASTER = ", as right and faster"
# Design note 155 §5 (B155.9).
AT_A_CANARY = ", better at a canary, no failure point"
# The map's honesty labels (`web/src/map/honesty.ts`, B146.3), by the same rule.
SAMPLE_LABEL = "Sample run. Its verdicts are made up."
SYNTHETIC_LABEL = "Synthetic run. Its verdicts are made up."
MATRIX_LABEL = "Simulated day. Outcomes come from a table of scores."
PERSON_CHECKS = ("person", "person_not_enough_evidence")
_PROOF: Mapping[str, ProofVerdict] = {
    "graduated": "graduated",
    "futile": "no_better",
    "inconclusive": "not_settled",
}


@dataclass(frozen=True)
class Record:
    """What the projections read of the record: the experiments' rows, every run's reading
    that was asked for, and which runs are running."""

    rows: tuple[ExperimentRun, ...]
    readings: Mapping[str, RunReading]
    running: frozenset[str] = frozenset()

    def of(self, experiment: str) -> tuple[ExperimentRun, ...]:
        return tuple(r for r in self.rows if r.experiment == experiment)

    def names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(r.experiment for r in self.rows))

    def loops(self, experiment: str) -> tuple[ExperimentRun, ...]:
        found = [r for r in self.of(experiment) if r.part == "loop"]
        return tuple(sorted(found, key=lambda r: (r.position, r.run)))

    def baseline(self, experiment: str) -> str | None:
        return next((r.run for r in self.of(experiment) if r.part == "baseline"), None)


def default_experiment(newest_first: Sequence[str], record: Record) -> str | None:
    """The experiment shown when none is named (B150.37, as note 156's D13 amends it): of the
    experiments whose runs hold an episode, the newest with a learning loop (a run whose loop
    ranked an agent), else the newest with a baseline condition, else the one that changed
    last; none when no experiment's run holds one. A fixed-configuration experiment learns
    nothing, so it is never the default while one that learns is on record."""
    of_run: dict[str, str] = {}
    for row in record.rows:
        of_run.setdefault(row.run, row.experiment)
    held: list[str] = []
    for run in newest_first:
        reading = record.readings.get(run)
        if run in of_run and reading is not None and (reading.episodes or reading.sealed):
            held.append(of_run[run])
    newest = tuple(dict.fromkeys(held))

    def looped(experiment: str) -> bool:
        return any(
            reading.loop.agent is not None
            for row in record.of(experiment)
            if (reading := record.readings.get(row.run)) is not None
        )

    return (
        next((e for e in newest if looped(e)), None)
        or next((e for e in newest if record.baseline(e) is not None), None)
        or next(iter(newest), None)
    )


def tally_of(cases: Sequence[CaseMarks]) -> Tally:
    steps = [step for case in cases for step in case.steps]
    return Tally(
        right=sum(step == "right" for step in steps),
        of=len(steps),
        cases_right=sum(case.outcome == "right" for case in cases),
        cases=len(cases),
    )


def marks_of(
    journeys: Sequence[JourneyRecord],
    readings: Mapping[str, RunReading],
    *,
    order: Sequence[str] = (),
) -> Marks:
    """A run of the processes as a row of marks: a case per journey, a mark per visit, each
    case addressed by the run that played it. `order` puts the journeys it names first, in
    its order, so a loop's two ways line up case by case (B150.19)."""
    ranked = {journey: index for index, journey in enumerate(order)}
    held = sorted(journeys, key=lambda j: ranked.get(j.journey, len(ranked)))
    cases: list[CaseMarks] = []
    for journey in held:
        first = journey.visits[0]
        reading = readings.get(first.run)
        if reading is not None and any(v.episode in reading.sealed for v in journey.visits):
            continue
        case = reading.case_of(first.episode) if reading is not None else None
        steps = journey_steps(journey)
        cases.append(
            CaseMarks(
                run=first.run,
                case=case or first.episode,
                outcome=case_outcome(steps),
                steps=steps,
            )
        )
    return Marks(tally=tally_of(cases), cases=tuple(cases))


def own_marks(reading: RunReading) -> Marks:
    """A run's own journeys as marks, where it recorded no run of the processes."""
    cases = tuple(
        CaseMarks(
            run=case.run,
            case=case.case,
            outcome=case.outcome,
            steps=tuple(s.outcome or "not_verified" for s in case.steps),
        )
        for case in reading.cases
        if case.journey is not None and case.outcome is not None
    )
    return Marks(tally=tally_of(cases), cases=cases)


def _failure_answers(
    points: Sequence[ScreenPoint], answers: Sequence[PointAnswers]
) -> LoopReason | None:
    if not answers:
        return None
    failures = {index for index, point in enumerate(points) if point.failure}
    asked = [a for a in answers if a.point in failures] or list(answers)
    return LoopReason(
        asks=sum(a.asks for a in asked),
        right_before=sum(a.start_right for a in asked),
        right_after=sum(a.candidate_right for a in asked),
    )


def reason_of(loop: LoopFact, adopted: Sequence[int]) -> LoopReason | None:
    """The screen that decided the loop (note 143 §4): the last adopted step's, or, when
    nothing was adopted, the last step's that was screened; counted at the points where the
    agent had failed. None when no screen decided."""
    screened = [s for s in loop.steps if s.screen is not None and s.screen.answers]
    chosen = [s for s in screened if s.step in adopted] if adopted else screened
    if chosen:
        verdict = chosen[-1].screen
        assert verdict is not None
        return _failure_answers(verdict.points, verdict.answers)
    ran = [s for s in loop.screens if not adopted or s.step in adopted]
    picked = [s for s in ran if s.chosen] or ran
    return _failure_answers(picked[-1].points, picked[-1].answers) if picked else None


def changes_of(
    loop: LoopFact, name: str, department: str, declared: Declared
) -> tuple[LoopChange, ...]:
    """A loop's changes, one per layer it tried, in the loop's order: the step it adopted (or
    withdrew), else the last one it tried."""
    finished = loop.finished
    adopted = set(finished.adopted) if finished is not None else None
    withdrawn = set(finished.withdrawn) if finished is not None else set[int]()
    by_what: dict[str, list[LabStepped]] = {}
    for step in loop.steps:
        what = WHAT.get(step.layer)
        if what is None or step.candidate is None:
            continue
        if step.agent is not None and loop.agent is not None and step.agent != loop.agent:
            continue
        by_what.setdefault(what, []).append(step)
    found: list[LoopChange] = []
    for what, steps in by_what.items():

        def taken(step: LabStepped) -> bool:
            if adopted is None:
                return step.outcome in PROMOTED
            return step.step in adopted or step.step in withdrawn

        winner = next((s for s in steps if taken(s)), None)
        shown = winner or steps[-1]
        outcome: ChangeOutcome = "not_adopted"
        if winner is not None:
            outcome = "withdrawn" if winner.step in withdrawn else "adopted"
        # B154.9: a change the efficiency rule adopted is as right and faster, never learned.
        faster = outcome == "adopted" and winner is not None and winner.outcome == EFFICIENCY
        # B155.9: a quality adoption with no win at a failure point says so.
        canary = (
            outcome == "adopted" and winner is not None and not faster
            and winner.screen is not None and winner.screen.canary_only
        )  # fmt: skip
        label = None
        if what == "model" and (winner is not None or len(steps) == 1):
            candidate = shown.candidate
            option = candidate.pieces(loop.agent).option if candidate and loop.agent else None
            label = declared.options.get(option or "") or shown.label
        found.append(
            LoopChange(
                step=shown.step,
                what=WHAT[shown.layer],
                sentence=change_sentence(WHAT[shown.layer], name, department, label, len(steps))
                + (AS_RIGHT_AND_FASTER if faster else "")
                + (AT_A_CANARY if canary else ""),
                outcome=outcome,
                faster=faster,
                at_canaries=True if canary else None,
            )
        )
    return tuple(sorted(found, key=lambda change: change.step))


def _protocol_of(loops: Sequence[LoopFact]) -> int | None:
    """Design note 168 (B168.16): the evidence protocol an experiment's loops ran under, from
    the marks its log holds: the version its choice recorded, else 1 when a later observe was
    recorded as a batch of its own (only the protocol records one); none otherwise."""
    for loop in loops:
        ranked = loop.harness.ranked
        if ranked is not None and ranked.protocol is not None:
            return ranked.protocol
    return 1 if any(loop.harness.observations for loop in loops) else None


def loop_row(
    row: ExperimentRun,
    reading: RunReading,
    readings: Mapping[str, RunReading],
    running: bool,
    declared: Declared,
    *,
    earlier: Sequence[Earlier] = (),
    baseline_run: str | None = None,
    checks: Sequence[CheckPlayed] = (),
    protocol: int | None = None,
) -> LoopRow:
    loop = reading.loop
    agent = loop.agent or ""
    name = reading.agents.get(agent, agent)
    store = loop.store or ""
    department = reading.departments.get(store, store)
    finished = loop.finished
    kept = finished.adopted if finished is not None else ()
    verdict: LoopVerdict | None = None
    harness = loop.harness
    result = harness.results[-1] if harness.held and harness.results else None
    if result is not None:
        # Design note 169, part 9 (B169.31): a harness loop's verdict is its result's: adopted
        # only when the result adopted and no check withdrew it.
        withdrawn = any(result.loop in c.reverted for c in checks)
        verdict = "adopted" if result.result.verdict == "adopted" and not withdrawn else "no_better"
    elif finished is not None:
        verdict = "adopted" if kept else "no_better"
    elif not running and not loop.stopped:
        # Design note 154 §1 (B154.18): the final checkpoint's run decides nothing.
        verdict = "not_settled"
    old = marks_of(loop.start.journeys, readings) if loop.start is not None else None
    if old is not None:
        old = with_plays(old, loop.plays.get("start", ()), readings)
    new = None
    if loop.after is not None and loop.start is not None:
        order = [journey.journey for journey in loop.start.journeys]
        new = marks_of(loop.after.journeys, readings, order=order)
        new = with_plays(new, loop.plays.get(loop.after.purpose, ()), readings)
    adopted = verdict == "adopted"
    both = adopted and old is not None and new is not None
    card = loop_card(
        loop, number=max(row.position, 1), names=reading.agents,
        departments=reading.departments, earlier=earlier, baseline_run=baseline_run,
        checks=checks, declared=declared, protocol=protocol, running=running,
    )  # fmt: skip
    return LoopRow(
        loop=max(row.position, 1),
        run=row.run,
        running=running,
        agent=agent,
        agent_name=name,
        department=store,
        changes=harness_changes(loop, name) or changes_of(loop, name, department, declared),
        verdict=verdict,
        adopted_by=finished.adopted_by if finished is not None and adopted else None,
        # B169.31: a harness loop's reason is its decision, never its screen's count.
        reason=None if harness.held else reason_of(loop, kept),
        disagrees=(
            adopted and old is not None and new is not None and new.tally.right <= old.tally.right
        ),
        old_way=old if both else None,
        new_way=new if both else None,
        as_found=old if verdict is not None and not adopted else None,
        # B168.5: the final checkpoint recorded the chain's stop and finished no loop of its
        # own; a loop of the harness records the stop after its own end.
        final=loop.stopped and finished is None,
        finding=finished.finding if finished is not None else None,
        checkpoint=(
            with_plays(
                marks_of(loop.checkpoint.journeys, readings),
                loop.plays.get("checkpoint", ()), readings,
            )
            if loop.checkpoint is not None
            else None
        ),
        card=card,
        decision=(
            card.decision.words.rstrip(".") if card is not None and card.decision else None
        ),
    )  # fmt: skip


def with_plays(
    marks: Marks, plays: Sequence[Sequence[JourneyRecord]], readings: Mapping[str, RunReading]
) -> Marks:
    """B154.3: the marks of a run's first play, carrying every play's steps ending right."""
    if not plays:
        return marks
    counts = (marks.tally.right, *(marks_of(play, readings).tally.right for play in plays))
    return marks.model_copy(update={"plays": counts})


def play_range(marks: Marks) -> tuple[int, int]:
    """The lowest and highest steps ending right over a run's plays (one play: its count)."""
    counts = marks.plays or (marks.tally.right,)
    return min(counts), max(counts)


def overlapping(now: Marks, before: Marks) -> bool:
    """B154.4: whether two runs' plays overlap, so no page says one is better; with one play
    each, never."""
    if not now.plays and not before.plays:
        return False
    low, high = play_range(now)
    first, last = play_range(before)
    return low <= last and first <= high


def honesty_of(readings: Sequence[RunReading], live: bool) -> Honesty:
    profiles = {reading.profile for reading in readings}
    executors = {executor for reading in readings for executor in reading.executors}
    label = None
    if "sample" in profiles:
        label = SAMPLE_LABEL
    elif "synthetic" in profiles or "synthetic" in executors:
        label = SYNTHETIC_LABEL
    elif "matrix" in executors:
        label = MATRIX_LABEL
    return Honesty(mode="live" if live else "replay", label=label)


def _asked(found: VerificationMap) -> int:
    return sum(row.recommendation in PERSON_CHECKS for row in found.rows)


def people_change(
    baseline: VerificationMap | None, now: VerificationMap | None
) -> PeopleChange | None:
    """Where a person is asked now against the baseline condition; none without two maps."""
    if baseline is None or now is None:
        return None
    before = {(r.department, r.kind, r.tool): r for r in baseline.rows}
    changed = tuple(
        row.title or row.tool or row.kind.replace("_", " ")
        for row in now.rows
        if (key := (row.department, row.kind, row.tool)) in before
        and before[key].recommendation != row.recommendation
    )
    return PeopleChange(asked_baseline=_asked(baseline), asked_now=_asked(now), changed=changed)


def proof_rows(run: str, reading: RunReading) -> tuple[ProofRow, ...]:
    """A proof run's rows, one per layer it compared: the old way and the new way over its
    held-out cases, which are fresh (note 145 §1)."""
    proof = reading.proof
    rows: list[ProofRow] = []
    for layer in dict.fromkeys(pair.layer for pair in proof.pairs):
        pairs = [pair for pair in proof.pairs if pair.layer == layer]

        def marks(candidate: bool, held: Sequence[ComparisonPair] = pairs) -> Marks:
            cases: list[CaseMarks] = []
            for pair in held:
                episode = pair.candidate_episode if candidate else pair.condition_episode
                if episode in reading.sealed:
                    continue
                passed = pair.candidate_passed if candidate else pair.condition_passed
                found = reading.step_of(episode)
                outcome: Outcome = "right" if passed else "wrong"
                if found is not None and found[1].outcome == "not_verified":
                    outcome = "not_verified"
                cases.append(
                    CaseMarks(
                        run=run,
                        case=reading.case_of(episode) or episode,
                        outcome=outcome,
                        steps=(outcome,),
                    )
                )
            return Marks(tally=tally_of(cases), fresh=True, cases=tuple(cases))

        decision = proof.decisions.get(layer)
        rows.append(
            ProofRow(
                run=run,
                agent=proof.agents.get(layer, ""),
                what=WHAT.get(layer, "instructions"),
                verdict=_PROOF.get(decision) if decision is not None else None,
                old_way=marks(False),
                new_way=marks(True),
            )
        )
    return tuple(rows)


def _last(readings: Sequence[RunReading]) -> datetime | None:
    times = [reading.last_at for reading in readings if reading.last_at is not None]
    return max(times) if times else None


def title_of(experiment: str, declared: Declared) -> str:
    """An experiment's title: its spec's, else its name with its words spaced and the first
    capitalised (note 151 §2, B151.14)."""
    given = declared.experiments.get(experiment)
    if given:
        return given
    words = " ".join(part for part in experiment.replace("_", "-").split("-") if part)
    return words[:1].upper() + words[1:] if words else experiment


def experiments_view(
    record: Record, newest_first: Sequence[str], declared: Declared
) -> ExperimentsView:
    """`/api/experiments`: every experiment, the one that changed last first."""
    rows: list[ExperimentRow] = []
    for experiment in record.names():
        runs = record.of(experiment)
        held = [record.readings[r.run] for r in runs if r.run in record.readings]
        rows.append(
            ExperimentRow(
                experiment=experiment,
                title=title_of(experiment, declared),
                loops=len(record.loops(experiment)),
                running=any(r.run in record.running for r in runs),
                last=_last(held),
            )
        )
    rows.sort(key=lambda row: (row.last is None, -(row.last.timestamp() if row.last else 0)))
    return ExperimentsView(
        default=default_experiment(newest_first, record), experiments=tuple(rows)
    )


def loop_rows(experiment: str, record: Record, declared: Declared) -> tuple[LoopRow, ...]:
    """The experiment's learning loops in order, oldest first. A loop's card reads the loops
    before it and the experiment's checks, wherever they were recorded (note 168)."""
    held = [row for row in record.loops(experiment) if row.run in record.readings]
    facts = [record.readings[row.run].loop for row in held]
    checks = tuple(c for fact in facts for c in fact.harness.checks)
    protocol = _protocol_of(facts)
    baseline = record.baseline(experiment)
    rows: list[LoopRow] = []
    for index, row in enumerate(held):
        earlier = tuple(
            Earlier(number=max(before.position, 1), run=before.run, loop=facts[n])
            for n, before in enumerate(held[:index])
        )
        rows.append(
            loop_row(
                row, record.readings[row.run], record.readings, row.run in record.running,
                declared, earlier=earlier, baseline_run=baseline, checks=checks,
                protocol=protocol,
            )
        )  # fmt: skip
    return tuple(rows)


def baseline_marks(experiment: str, record: Record) -> Marks | None:
    """The baseline condition's marks: the first loop's start, which cites the baseline
    condition's cases; else the baseline run's own journeys."""
    for row in record.loops(experiment):
        reading = record.readings.get(row.run)
        if reading is not None and reading.loop.start is not None:
            return with_plays(
                marks_of(reading.loop.start.journeys, record.readings),
                reading.loop.plays.get("start", ()), record.readings,
            )  # fmt: skip
        break
    baseline = record.baseline(experiment)
    reading = record.readings.get(baseline) if baseline is not None else None
    if reading is None:
        return None
    if reading.loop.start is not None:
        return marks_of(reading.loop.start.journeys, record.readings)
    return own_marks(reading)


def experiment_view(
    experiment: str,
    record: Record,
    declared: Declared,
    *,
    live: bool = False,
    maps: Mapping[str, VerificationMap] | None = None,
) -> ExperimentView | None:
    """`/api/experiments/{experiment}`: everything the Experiment page shows; none for a
    name that is no experiment."""
    runs = record.of(experiment)
    if not runs:
        return None
    loops = loop_rows(experiment, record, declared)
    base = baseline_marks(experiment, record)
    empty = Tally(right=0, of=0, cases_right=0, cases=0)
    start = base.tally if base is not None else empty
    now = start
    now_marks = base
    chart = [ChartPoint(label="baseline", tally=start)]
    adopted = 0
    for loop in loops:
        standing = loop.new_way or loop.as_found or loop.old_way
        if loop.verdict == "adopted":
            adopted += sum(change.outcome == "adopted" for change in loop.changes) or 1
            if loop.new_way is not None:
                now = loop.new_way.tally
                now_marks = loop.new_way
        if standing is not None and loop.verdict is not None:
            chart.append(
                ChartPoint(
                    label=str(loop.loop), tally=standing.tally, adopted=loop.verdict == "adopted"
                )
            )
    # B154.4: overlapping plays are never read as better.
    within = (
        base is not None and now_marks is not None and now_marks is not base
        and overlapping(now_marks, base)
    )  # fmt: skip
    taken = [c for loop in loops if loop.verdict == "adopted" for c in loop.changes]
    faster = sum(c.outcome == "adopted" and c.faster for c in taken)
    at_canaries = sum(c.outcome == "adopted" and bool(c.at_canaries) for c in taken)
    more_right = max(adopted - faster - at_canaries, 0)
    baseline_run = record.baseline(experiment)
    baseline_reading = record.readings.get(baseline_run) if baseline_run is not None else None
    baseline_row = None
    if baseline_run is not None and base is not None:
        processes = tuple(
            dict.fromkeys(
                process_title(declared, case.process, case.title)
                for case in (baseline_reading.cases if baseline_reading is not None else ())
                if case.process is not None
            )
        )
        kept = next(
            (
                found
                for row in reversed(record.loops(experiment))
                if row.run in record.readings
                and (found := record.readings[row.run].loop.kept) is not None
            ),
            None,
        )
        baseline_row = BaselineRow(
            run=baseline_run, processes=processes, marks=base,
            kept_version=kept.version if kept is not None else None,
            changed=kept.changed if kept is not None else (),
        )  # fmt: skip
    held = [record.readings[r.run] for r in runs if r.run in record.readings]
    starting, ending = checkpoints(experiment, record)
    visits = checkpoint_visits(*checkpoint_plays(experiment, record))
    found = maps or {}
    latest = next((loop.run for loop in reversed(loops) if loop.run in found), None)
    return ExperimentView(
        experiment=experiment,
        title=title_of(experiment, declared),
        honesty=honesty_of(held, live),
        headline=Headline(
            changes_adopted=adopted,
            now=now,
            baseline=start,
            learned=learned(more_right, now, start, visits) and not within,
            more_right=more_right,
            faster=faster,
            within_range=within,
            checkpoint_start=starting.tally if starting is not None else None,
            checkpoint_end=ending.tally if ending is not None else None,
            checkpoint_start_plays=starting.plays if starting is not None else None,
            # B155.8: overlapping checkpoint plays are never read as better or worse.
            checkpoint_within=(
                overlapping(ending, starting)
                if starting is not None and ending is not None
                else None
            ),
            at_canaries=at_canaries or None,
            checkpoint_end_plays=ending.plays if ending is not None else None,
        ),
        chart=tuple(chart),
        loops=tuple(reversed(loops)),
        proofs=tuple(
            proof
            for row in runs
            if row.part == "proof" and row.run in record.readings
            for proof in proof_rows(row.run, record.readings[row.run])
        ),
        baseline=baseline_row,
        people=people_change(
            found.get(baseline_run) if baseline_run is not None else None,
            found.get(latest) if latest is not None else None,
        ),
        starting_checkpoint=starting,
        out_of_reach=out_of_reach(experiment, record),
        checkpoint_visits=visits,
    )


def out_of_reach(experiment: str, record: Record) -> tuple[OutOfReach, ...]:
    """Design note 156 §1 (B156.1): the visits the experiment's latest planned loop held out of
    reach, in the plan's order."""
    readings = [
        record.readings[row.run] for row in record.loops(experiment) if row.run in record.readings
    ]
    empty: Mapping[str, str] = {}
    held = next((r.loop.out_of_reach for r in reversed(readings) if r.loop.out_of_reach), empty)
    return tuple(
        OutOfReach(scenario=visit.partition("/")[0], store=visit.partition("/")[2], reason=why)
        for visit, why in held.items()
    )


def learned(
    more_right: int, now: Tally, baseline: Tally, visits: Sequence[CheckpointVisit] = ()
) -> bool:
    """B154.20: the experiment learned when a change made an agent more right (the quality
    rule) and more steps end right now than at the baseline condition; B157.21: and, when both
    checkpoints were played, learning shows at one of their visits (fixed, none broken)."""
    shows = not visits or any(visit.shows for visit in visits)
    return more_right > 0 and now.right > baseline.right and shows


def checkpoints(experiment: str, record: Record) -> tuple[Marks | None, Marks | None]:
    """Design note 154 §1 (B154.2): the starting checkpoint's marks (the first loop that
    played one) and the latest checkpoint's (the final one, when the chain has stopped)."""
    readings = [
        record.readings[row.run] for row in record.loops(experiment) if row.run in record.readings
    ]
    first = next((r for r in readings if r.loop.starting is not None), None)
    last = next((r for r in reversed(readings) if r.loop.checkpoint is not None), None)
    # Design note 155 §4 (B155.7): each checkpoint's marks carry its plays.
    starting = (
        with_plays(
            marks_of(first.loop.starting.journeys, record.readings),
            first.loop.plays.get("starting_checkpoint", ()), record.readings,
        )
        if first is not None and first.loop.starting is not None
        else None
    )  # fmt: skip
    ending = (
        with_plays(
            marks_of(last.loop.checkpoint.journeys, record.readings),
            last.loop.plays.get("checkpoint", ()), record.readings,
        )
        if last is not None and last.loop.checkpoint is not None
        else None
    )  # fmt: skip
    return starting, ending


def checkpoint_plays(experiment: str, record: Record) -> tuple[Plays, Plays]:
    """Design note 157 §5: every play of the starting checkpoint (the first loop that played
    one) and of the latest checkpoint, the first first; none where it was not played."""
    readings = [
        record.readings[row.run] for row in record.loops(experiment) if row.run in record.readings
    ]
    first = next((r for r in readings if r.loop.starting is not None), None)
    last = next((r for r in reversed(readings) if r.loop.checkpoint is not None), None)
    starting: Plays = (
        (first.loop.starting.journeys, *first.loop.plays.get("starting_checkpoint", ()))
        if first is not None and first.loop.starting is not None
        else ()
    )
    ending: Plays = (
        (last.loop.checkpoint.journeys, *last.loop.plays.get("checkpoint", ()))
        if last is not None and last.loop.checkpoint is not None
        else ()
    )
    return starting, ending


def checkpoint_visits(starting: Plays, ending: Plays) -> tuple[CheckpointVisit, ...]:
    """Design note 157 §5 (B157.20, B157.21): each visit both checkpoints played, its passes in
    each with a Wilson 95% interval and its word, read by the rule the loops' check reads;
    learning shows at a visit fixed only when none is broken. None without both."""
    if not starting or not ending:
        return ()
    verdicts = visit_verdicts(starting, ending)
    shows = set(learning_shows(verdicts))
    before = {passes.visit: passes for passes in visit_passes(starting)}
    after = {passes.visit: passes for passes in visit_passes(ending)}

    def rate(visit: str, found: Mapping[str, VisitPasses]) -> VisitRate:
        held = found[visit]
        return VisitRate(passes=held.passes, plays=held.plays, low=held.low, high=held.high)

    return tuple(
        CheckpointVisit(
            scenario=verdict.visit.partition("/")[0],
            store=verdict.visit.partition("/")[2],
            before=rate(verdict.visit, before),
            after=rate(verdict.visit, after),
            verdict=verdict.verdict,
            p_lower=verdict.p_lower,
            p_higher=verdict.p_higher,
            shows=verdict.visit in shows,
        )
        for verdict in verdicts
    )
