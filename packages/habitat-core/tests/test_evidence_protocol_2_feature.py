"""Step definitions for features/evidence_protocol_2.feature (design note 169: candidates
ranked on the source snapshot, a measurement as its assignments, the screen read against
itself, the check's reserve, the start of a version 2 experiment). Pure rules."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.assignments import (
    Assignment,
    HeldPlay,
    Hit,
    Measurement,
    Miss,
    PlayIdentity,
    assignment_work,
    by_replicate,
    measurement,
    read_record,
)
from habitat_core.change_screen import against_itself, ambiguous, screen_reading
from habitat_core.evidence import (
    Evidence,
    EvidenceRow,
    ObservationKey,
    WorkKey,
    reduce_evidence,
    tally,
)
from habitat_core.evidence_rank import (
    RevertedWork,
    SourceCandidate,
    SourceRanking,
    rank_on_source,
    selected_by,
    source_candidate,
)
from habitat_core.harness_loop import (
    EXPLORE_LOOPS,
    ChangeSetInHand,
    DiagnosisInHand,
    LoopState,
    checkpoint_problem,
    move_problem,
    reserve_problem,
)
from habitat_core.lab_types import ActionClass, LocatedTurn, ScreenPoint

scenarios("../features/evidence_protocol_2.feature")

PREFIX = "held-out-1-abc"


@dataclass
class Ctx:
    candidates: list[SourceCandidate] = field(default_factory=list[SourceCandidate])
    reverted: list[RevertedWork] = field(default_factory=list[RevertedWork])
    rows: list[EvidenceRow] = field(default_factory=list[EvidenceRow])
    selected: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])
    ranking: SourceRanking | None = None
    targets: tuple[str, ...] = ()
    done: list[Assignment] = field(default_factory=list[Assignment])
    measured: Measurement | None = None
    held: list[HeldPlay] = field(default_factory=list[HeldPlay])
    identity: PlayIdentity | None = None
    read: tuple[tuple[Hit, ...], tuple[Miss, ...]] | None = None
    state: LoopState | None = None
    problem: str | None = None
    points: list[tuple[ScreenPoint, list[ActionClass], list[ActionClass]]] = field(
        default_factory=list[tuple[ScreenPoint, list[ActionClass], list[ActionClass]]]
    )
    extra: dict[str, Any] = field(default_factory=dict[str, Any])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- Candidates on the source ------------------------------------------------------------------


def _work(name: str, count: int) -> tuple[str, ...]:
    return tuple(f"{name}-{n}" for n in range(1, count + 1))


def _candidate(name: str, agent: str, failed: tuple[str, ...], **given: Any) -> SourceCandidate:
    return SourceCandidate.model_validate(
        {"name": name, "agent": agent, "lever": "context", "failed_work": failed,
         "held_out_groups": 6, **given}
    )  # fmt: skip


def _source_rows(name: str, agent: str, failed: tuple[str, ...]) -> list[EvidenceRow]:
    return [
        EvidenceRow(
            origin="source", key=ObservationKey(run="s0", case_id=f"{work}", episode=f"e-{work}"),
            work=WorkKey(department=agent, family=work), part="learning", agent=agent,
            outcome="fail", symptoms=(name,), failure=name,
        )
        for work in failed
    ]  # fmt: skip


@given(
    parsers.parse(
        'source candidates "{one}" failing {a:d} work keys of Dev and "{two}" failing {b:d}'
    )
)
def two_dev(ctx: Ctx, one: str, a: int, two: str, b: int) -> None:
    for name, count in ((one, a), (two, b)):
        failed = _work(name, count)
        ctx.rows += _source_rows(name, "dev", failed)
        ctx.candidates.append(_candidate(name, "dev", failed))


@given(
    parsers.parse(
        'source candidates "{one}" failing {a:d} work keys of Dev and "{two}" failing the '
        "same {b:d}"
    )
)
def same_work(ctx: Ctx, one: str, a: int, two: str, b: int) -> None:
    assert a == b
    failed = _work(one, a)
    ctx.candidates += [_candidate(one, "dev", failed), _candidate(two, "dev", failed)]


@given(
    parsers.parse(
        'a source candidate "{name}" failing {count:d} work keys of Kai with {groups:d} '
        "held-out groups"
    )
)
def kai(ctx: Ctx, name: str, count: int, groups: int) -> None:
    ctx.candidates.append(_candidate(name, "kai", _work(name, count), held_out_groups=groups))


@given(parsers.parse('the experiment history replays one "{name}" failure {times:d} times'))
def replays(ctx: Ctx, name: str, times: int) -> None:
    first = next(r for r in ctx.rows if name in r.symptoms)
    ctx.rows += [
        first.model_copy(
            update={
                "origin": "experiment", "key": first.key.model_copy(
                    update={"run": "exp-1", "replicate": n}
                ), "experiment": "exp", "purpose": "held_out", "arm": "unchanged",
            }
        )
        for n in range(1, times + 1)
    ]  # fmt: skip


@given(
    parsers.parse('a reverted result of Dev\'s context on the same {count:d} work keys as "{name}"')
)
def reverted(ctx: Ctx, count: int, name: str) -> None:
    ctx.reverted.append(RevertedWork(agent="dev", lever="context", failed_work=_work(name, count)))


def _evidence(ctx: Ctx) -> Evidence:
    return reduce_evidence(ctx.rows)


@when("the source candidates are ranked")
def ranked(ctx: Ctx) -> None:
    if ctx.rows:
        snapshot = _evidence(ctx).source
        ctx.candidates = [
            source_candidate(
                snapshot, name=c.name, agent=c.agent, lever=c.lever,
                chosen=lambda case, c=c: c.name in case.symptoms,
                held_out_groups=c.held_out_groups,
            )
            if any(c.name in r.symptoms for r in ctx.rows) else c
            for c in ctx.candidates
        ]  # fmt: skip
    ctx.ranking = rank_on_source(ctx.candidates, work_total=40, reverted=ctx.reverted)


def _ranking(ctx: Ctx) -> SourceRanking:
    assert ctx.ranking is not None
    return ctx.ranking


@then(parsers.parse('"{name}" ranks first'))
def first(ctx: Ctx, name: str) -> None:
    assert _ranking(ctx).ranking.ranked[0].proposal.name == name


@then(parsers.parse('"{name}" fails {count:d} work keys'))
def fails(ctx: Ctx, name: str, count: int) -> None:
    found = next(c for c in ctx.candidates if c.name == name)
    assert len(found.failed_work) == count


@then("the order of the three is not decided")
def three_undecided(ctx: Ctx) -> None:
    found = _ranking(ctx)
    assert len(found.ranking.undecided) == 2
    assert all("order not decided" in found.line(c.name) for c in ctx.candidates)


@then(parsers.parse('the next observation names an observe of "{agents}"'))
def next_observation(ctx: Ctx, agents: str) -> None:
    assert f"an observe of {agents}" in _ranking(ctx).ranking.next_observation


@then(parsers.parse('"{name}" is left out, saying "{words}"'))
def left_out(ctx: Ctx, name: str, words: str) -> None:
    found = {item.name: item.why for item in _ranking(ctx).ranking.left_out}
    assert words in found[name], found


@then(parsers.parse('the line of "{name}" says "{words}"'))
def line_says(ctx: Ctx, name: str, words: str) -> None:
    assert words in _ranking(ctx).line(name), _ranking(ctx).line(name)


@then(parsers.parse('"{name}" is a candidate for exploration, saying "{words}"'))
def exploration(ctx: Ctx, name: str, words: str) -> None:
    found = dict(_ranking(ctx).explore)
    assert words in found[name], found


# --- Membership at one grain (B169.2) ------------------------------------------------------------


@given(
    parsers.parse(
        'Dev\'s survey played task "{task}" in runs "{one}" and "{two}", and only the case of '
        'run "{failed}" failed'
    )
)
def two_runs(ctx: Ctx, task: str, one: str, two: str, failed: str) -> None:
    for run in (one, two):
        ctx.rows.append(
            EvidenceRow(
                origin="source", key=ObservationKey(run=run, case_id=task, episode=f"{run}-e1"),
                work=WorkKey(department="airline", family=task), part="learning", agent="dev",
                outcome="fail" if run == failed else "pass",
            )
        )  # fmt: skip


@given(parsers.parse('the class query selects the case of task "{task}" in run "{run}" only'))
def selects(ctx: Ctx, task: str, run: str) -> None:
    ctx.selected = {(run, f"{run}-e1")}


@when("the class is counted on the survey")
def counted(ctx: Ctx) -> None:
    snapshot = _evidence(ctx).source
    chosen = selected_by(ctx.selected)
    ctx.extra["tally"] = tally(snapshot.select(chosen))
    ctx.extra["candidate"] = source_candidate(
        snapshot, name="c", agent="dev", lever="context", chosen=chosen
    )


@then(parsers.parse("it selects {selected:d} case of which {failed:d} failed"))
def selected_count(ctx: Ctx, selected: int, failed: int) -> None:
    found = ctx.extra["tally"]
    assert (found.selected, found.failed) == (selected, failed)


@then(parsers.parse("it fails {count:d} work keys"))
def fails_work(ctx: Ctx, count: int) -> None:
    assert len(ctx.extra["candidate"].failed_work) == count


# --- Assignments (B169.5 to B169.9) --------------------------------------------------------------


@given(parsers.parse("a class with {count:d} held-out targets"))
def targets(ctx: Ctx, count: int) -> None:
    ctx.targets = tuple(f"h{n}" for n in range(1, count + 1))


@given(parsers.parse("{tasks:d} tasks at {replays:d} replay were assigned and played"))
def played(ctx: Ctx, tasks: int, replays: int) -> None:
    ctx.done += list(measurement(ctx.targets, tasks, replays).assignments)


@when(parsers.parse("{tasks:d} tasks at {replays:d} replay are assigned"))
@when(parsers.parse("{tasks:d} tasks at {replays:d} replays are assigned"))
def assigned(ctx: Ctx, tasks: int, replays: int) -> None:
    ctx.measured = measurement(ctx.targets, tasks, replays, ctx.done)


def _measured(ctx: Ctx) -> Measurement:
    assert ctx.measured is not None
    return ctx.measured


@then(parsers.parse('{count:d} targets are assigned, and the sizing says "{words}"'))
def sized(ctx: Ctx, count: int, words: str) -> None:
    assert len(_measured(ctx).targets) == count
    assert words in _measured(ctx).text


@then("the measurement adds nothing")
def adds_nothing(ctx: Ctx) -> None:
    assert _measured(ctx).adds_nothing


@then("the missing assignments are replicates 2 and 3 of each target, on both arms")
def missing_two_three(ctx: Ctx) -> None:
    found = _measured(ctx).missing
    assert {a.replicate for a in found} == {2, 3}
    assert len(found) == len(ctx.targets) * 2 * 2


@then("each missing replicate is played under its own work name, the same on a resume")
def work_names(ctx: Ctx) -> None:
    groups = by_replicate(_measured(ctx).missing)
    names = [assignment_work(PREFIX, "cohort-a", replicate) for replicate, _ in groups]
    assert [r for r, _ in groups] == [2, 3]
    assert len(set(names)) == 2
    again = measurement(ctx.targets, 4, 3, ctx.done)
    assert [assignment_work(PREFIX, "cohort-a", r) for r, _ in by_replicate(again.missing)] == (
        names
    )


def _identity(**changed: str) -> PlayIdentity:
    known = {name: f"{name}-1" for name in PlayIdentity.model_fields}
    return PlayIdentity.model_validate({**known, **changed})


@given(
    parsers.parse(
        "{held:d} targets held in the record with a known identity, and {lacking:d} target the "
        "record lacks"
    )
)
def held_and_lacking(ctx: Ctx, held: int, lacking: int) -> None:
    ctx.targets = tuple(f"h{n}" for n in range(1, held + lacking + 1))
    ctx.held = [
        HeldPlay(
            assignment=Assignment(target=t, replicate=1, arm="unchanged"), identity=_identity(),
            run="r0", passed=True,
        )
        for t in ctx.targets[:held]
    ]  # fmt: skip


@given(parsers.parse("{held:d} targets held in the record for one cohort"))
def held_cohort(ctx: Ctx, held: int) -> None:
    held_and_lacking(ctx, held, 0)


def _wanted(ctx: Ctx) -> list[Assignment]:
    return [Assignment(target=t, replicate=1, arm="unchanged") for t in ctx.targets]


@when("the arm without the change is read per assignment")
def read_arm(ctx: Ctx) -> None:
    ctx.read = read_record(_wanted(ctx), _identity(), ctx.held)


@when("the same artefacts are read per assignment for another cohort")
def read_other_cohort(ctx: Ctx) -> None:
    ctx.read = read_record(_wanted(ctx), _identity(cohort="cohort-2"), ctx.held)


@then(parsers.parse("{hits:d} assignments are read from the record and {misses:d} is played"))
def hits_and_misses(ctx: Ctx, hits: int, misses: int) -> None:
    assert ctx.read is not None
    assert (len(ctx.read[0]), len(ctx.read[1])) == (hits, misses)


@then(
    parsers.parse(
        'when the tool schema\'s digest changes, all {count:d} are played, saying "{why}"'
    )
)
def tools_changed(ctx: Ctx, count: int, why: str) -> None:
    hits, misses = read_record(_wanted(ctx), _identity(tools="tools-2"), ctx.held)
    assert not hits
    assert len(misses) == count
    assert all(m.why == why or m.why.startswith("no recorded") for m in misses)
    assert any(m.why == why for m in misses)


@then(
    parsers.parse('when the grader\'s version is unknown, all {count:d} are played, saying "{why}"')
)
def grader_unknown(ctx: Ctx, count: int, why: str) -> None:
    hits, misses = read_record(_wanted(ctx), _identity(grader=""), ctx.held)
    assert not hits
    assert len(misses) == count
    assert all(m.why == why for m in misses)


@then(parsers.parse('all {count:d} are played, saying "{why}"'))
def all_played(ctx: Ctx, count: int, why: str) -> None:
    assert ctx.read is not None
    hits, misses = ctx.read
    assert not hits
    assert len(misses) == count
    assert all(m.why == why for m in misses)


# --- The check's reserve (B169.11) --------------------------------------------------------------


@given(
    parsers.parse("{minutes:d} minutes left before the deadline and an adoption no check covered")
)
def minutes_left(ctx: Ctx, minutes: int) -> None:
    ctx.extra["left"] = float(minutes)


@when(
    parsers.parse(
        "a screen of about {move:d} minutes is weighed against a check of about {check:d}"
    )
)
def weighed(ctx: Ctx, move: int, check: int) -> None:
    ctx.extra["move"], ctx.extra["check"] = float(move), float(check)
    ctx.problem = reserve_problem(ctx.extra["left"], ctx.extra["move"], ctx.extra["check"], True)


@then(parsers.parse('the move is refused, saying "{words}"'))
def reserve_refused(ctx: Ctx, words: str) -> None:
    assert ctx.problem is not None
    assert words in ctx.problem, ctx.problem


@then(parsers.parse("with {minutes:d} minutes left it is admitted"))
def admitted(ctx: Ctx, minutes: int) -> None:
    assert reserve_problem(float(minutes), ctx.extra["move"], ctx.extra["check"], True) is None


# --- Legality under version 2 (B169.13, B169.19) ------------------------------------------------


def _deciding(**given: Any) -> LoopState:
    return LoopState.model_validate(
        {
            "surveyed": True, "diagnosed": True, "agents": ("kai",), "screen": True,
            "decides": True, "evidence": True, "evidence_version": 2, **given,
        }
    )  # fmt: skip


@given("an evidence spec of version 2 whose lab agent decides")
def deciding(ctx: Ctx) -> None:
    ctx.state = _deciding()


@given("a change set whose screen was ambiguous and which has no trial")
def ambiguous_change_set(ctx: Ctx) -> None:
    ctx.state = _deciding(
        change_sets=(
            ChangeSetInHand(
                record="sha256:" + "c" * 64, diagnosis="d", agent="kai", ambiguous=True
            ),
        )
    )


@then(parsers.parse('"{move}" of it is refused, saying "{words}"'))
def refused_move(ctx: Ctx, move: str, words: str) -> None:
    assert ctx.state is not None
    record = (ctx.state.change_sets or ctx.state.diagnoses)[0].record
    argument = "change_set" if move == "run_loop" else "diagnoses"
    found = move_problem(move, {argument: record if move == "run_loop" else [record]}, ctx.state)
    assert found is not None
    assert words in found, found


@then(parsers.parse('after its trial "{move}" of it is legal'))
def legal_after_trial(ctx: Ctx, move: str) -> None:
    assert ctx.state is not None
    tried = ctx.state.change_sets[0].model_copy(update={"trial": "favoured"})
    state = ctx.state.model_copy(update={"change_sets": (tried,)})
    assert move_problem(move, {"change_set": tried.record}, state) is None


@given(
    "a diagnosis that is a candidate for exploration, and one loop of the experiment run took one"
)
def explored(ctx: Ctx) -> None:
    ctx.state = _deciding(
        explored=EXPLORE_LOOPS,
        diagnoses=(
            DiagnosisInHand(
                record="sha256:" + "d" * 64, statement="small class", agent="kai",
                candidate=True, explore="cannot reach a verified claim with 3 held-out groups",
            ),
        ),
    )  # fmt: skip


# --- The start (B169.14, B169.15) ---------------------------------------------------------------


def _spec(**harness: Any) -> dict[str, Any]:
    return {
        "version": 0, "kind": "layers", "subject": "scenarios", "chain": True,
        "seeds": [0, 1, 2], "lab_runner": "claude-code", "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "reference_plays": 10,
        "harness": {"agents": ["kai"], "check": {"plays": 5}, "screen": {},
                    "lab": {"max_loops": 1}, **harness},
    }  # fmt: skip


@when("a spec sets the evidence protocol 2 without a start")
def no_start(ctx: Ctx) -> None:
    from habitat_core.lab import LabSpec

    try:
        LabSpec.model_validate(_spec(evidence=2))
    except ValidationError as error:
        ctx.problem = str(error)


@then(parsers.parse('it is refused, saying "{words}"'))
def spec_refused(ctx: Ctx, words: str) -> None:
    assert ctx.problem is not None
    assert words in ctx.problem, ctx.problem


@then(parsers.parse('with the start "{start}" it is accepted'))
def accepted(ctx: Ctx, start: str) -> None:
    from habitat_core.lab import LabSpec

    LabSpec.model_validate(_spec(evidence=2, start=start))


@given("an experiment whose last loop adopted a change no check covered")
def unverified(ctx: Ctx) -> None:
    from habitat_core.events import ResultRecorded
    from habitat_core.harness_records import LoopResult

    ctx.extra["payloads"] = [
        ResultRecorded(
            record="sha256:" + "e" * 64, experiment="exp", experiment_run=1,
            loop=1, result=LoopResult.model_validate(
                {"diagnosis": "d", "verdict": "adopted", "text": "adopted",
                 "held_with": {"passed": 9, "played": 12},
                 "held_without": {"passed": 3, "played": 12}, "provisional": True}
            ),
        )
    ]  # fmt: skip


@when("it is weighed as a checkpoint")
def weighed_checkpoint(ctx: Ctx) -> None:
    ctx.problem = checkpoint_problem(ctx.extra["payloads"])


@then("a spec of evidence protocol 1 has the digest it had before version 2")
def digest_kept(ctx: Ctx) -> None:
    from habitat_core.canonical import canonical_json
    from habitat_core.lab import LabSpec

    spec = LabSpec.model_validate(_spec(evidence=1))
    dumped = spec.model_dump(mode="json")
    assert "start" not in dumped["harness"]
    assert dumped["harness"]["evidence"] == 1
    assert canonical_json(dumped) == canonical_json(
        LabSpec.model_validate(_spec(evidence=1)).model_dump(mode="json")
    )


# --- The screen against itself (B169.26) --------------------------------------------------------


def _point(failure: bool, n: int) -> ScreenPoint:
    return ScreenPoint(
        episode=f"e{n}", department="telecom", task_id=f"t{n}", seed=0, failure=failure,
        turn=LocatedTurn(kind="transfer" if failure else "kept", action=4, turn=7, text=""),
    )  # fmt: skip


def _classes(right: int, kind: str) -> list[ActionClass]:
    good: ActionClass = "message" if kind == "transfer" else "expected_write"
    bad: ActionClass = "unwarranted_transfer" if kind == "transfer" else "message"
    found: list[ActionClass] = [good] * right
    rest: list[ActionClass] = [bad] * (10 - right)
    return found + rest


@given(
    parsers.parse(
        "a failure point where the start was right {first:d} of 10 times, and {second:d} of 10 "
        "when asked again"
    )
)
def failure_point(ctx: Ctx, first: int, second: int) -> None:
    ctx.points.append((_point(True, 1), _classes(first, "transfer"), _classes(second, "transfer")))


@given(
    parsers.parse(
        "a guard point where the start was right {first:d} of 10 times, and {second:d} of 10 "
        "when asked again"
    )
)
def guard_point(ctx: Ctx, first: int, second: int) -> None:
    ctx.points.append((_point(False, 2), _classes(first, "kept"), _classes(second, "kept")))


@when("the start is read against itself")
def read_itself(ctx: Ctx) -> None:
    ctx.extra["itself"] = against_itself(ctx.points, margin=3)


@then(
    parsers.parse(
        "{fixes:d} of {failures:d} failure points reads fixed, and {breaks:d} of {guards:d} guard "
        "points broken"
    )
)
def itself_reads(ctx: Ctx, fixes: int, failures: int, breaks: int, guards: int) -> None:
    found = ctx.extra["itself"]
    assert (found.fixes, found.failure_points, found.breaks, found.guard_points) == (
        fixes, failures, breaks, guards,
    )  # fmt: skip


@then(parsers.parse("a change that fixes {fixes:d} failure point is ambiguous"))
def is_ambiguous(ctx: Ctx, fixes: int) -> None:
    itself = ctx.extra["itself"]
    change = screen_reading(
        [p.model_copy(update={"state": "fix" if not p.guard else "holds"}) for p in itself.points],
        ("playbook",),
    )
    assert change.fixes == fixes
    assert ambiguous(change, itself)
