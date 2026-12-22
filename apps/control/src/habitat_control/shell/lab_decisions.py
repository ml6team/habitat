"""The lab agent decides what is in effect; control measures and says what is verified
(design note 166, parts 4 and 5).

Under a spec's `harness.screen` and `harness.lab`:

- **`run_loop` measures and ends nothing** (`measure`). It plays the held-out tasks asked
  for, at the replays asked for, and the pinned set once a change set. Asked again it plays
  only the plays the larger size lacks; every play of the change set counts in its reading
  (`reading_of`), which gives its looks and control's own line, "by the rule: would adopt" or
  "would not" with the reason.
- **`adopt` and `refuse` decide** (`decide`): the result holds who decided, the reason and
  the rule's line. **`revert`** withdraws the newest adoption in effect (`revert`), and
  **`check`** plays the check of the processes on the configuration in effect and reverts
  nothing (`asked_check`).
- **The asks hold what control already has** (part 5): the precedents of an agent with their
  state, the agent's guard points by tool, the visits it takes part in with their pass
  counts, and control's own entry for each result, which leads with its state.

Everything is a function of the run's log and its chain's logs: a look, a decision or an
entry recorded is not made again. Nothing here names a held-out task or case in an ask.
"""
# pyright: reportPrivateUsage=false

from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Final, Literal, cast

from habitat_core.arm_record import target_key
from habitat_core.assignments import (
    IDENTITY,
    Assignment,
    HeldPlay,
    Measurement,
    PlayIdentity,
    assignment_work,
    by_replicate,
    cohort_of,
    measurement,
    read_record,
)
from habitat_core.canonical import sha256_hex
from habitat_core.classes import (
    base_task,
    candidate_digest,
    class_targets,
    pinned_verdict,
    task_part,
)
from habitat_core.events import (
    AttemptProposed,
    ChangeSetRecorded,
    CheckPlayed,
    ClassNamed,
    LabStepped,
    MemoryWritten,
    MoveMade,
    PinnedSetRecorded,
    ResultRecorded,
    VisitsReplayed,
)
from habitat_core.harness_loop import (
    WOULD_NOT,
    CheckLedger,
    check_ledger,
    early_signals,
    gain_points,
    gain_state,
    rule_line,
    short,
)
from habitat_core.harness_records import ArmCount, DecidedBy, Move, Signal
from habitat_core.lab_types import (
    JourneyRecord,
    LabConfig,
    ReplayVerdict,
    SpendTotal,
    VisitRecord,
    VisitTarget,
)
from habitat_core.scenarios import REPLAY_ALPHA, SCENARIO_WORDS, replay_verdict, store_word
from pydantic import JsonValue

from habitat_control.shell.lab_change_screen import DecisionsExecutor
from habitat_control.shell.lab_checks import (
    _play,
    _started,
    check_spec,
    history,
    ledger,
    stacked,
    start_config,
    track_withdrawal,
)
from habitat_control.shell.lab_harness import (
    RememberAsk,
    _agents,
    _arms,
    _candidate,
    _Class,
    _flat,
    _Loop,
    _made,
    _record_result,
    _step_of,
    _visit_tokens,
)
from habitat_control.shell.lab_scenarios import (
    Precedent,
    _clipped,
    _in_effect,
    _pinned,
    _pinned_of,
    _recorded,
    _scenarios,
    _start_plays,
    precedents_of,
    recorded_replays,
    reference_of,
    replay_arms,
    screens,
)

# B166.31: the most precedents of one agent an ask holds.
PRECEDENTS: Final = 5
# B166.34: control's own entry of the precedents bank for a loop's result, and how it marks it.
RESULT_ENTRY: Final = "result"
BY_CONTROL: Final = "control"
ENTRY_CHARS: Final = 4000

Arm = tuple[tuple[VisitRecord, ...], ...]
Decision = Literal["adopt", "refuse"]


def decides(loop: _Loop) -> bool:
    """B166.9: whether the lab agent decides: the spec sets `harness.screen` and
    `harness.lab`."""
    return loop.lab and screens(loop.spec)


# --- The reading of a change set's held-out plays (B166.18) --------------------------------------


@dataclass(frozen=True, slots=True)
class Reading:
    """Every held-out play of one change set in this loop, pooled: how often it was looked
    at, the tasks, control's test over them, the pinned set beside it, note 162's signals,
    whether control's rule would adopt, its line, and the reading in words. No task is named."""

    looks: int
    tasks: int
    verdict: ReplayVerdict
    held: tuple[VisitsReplayed, ...]
    pinned: VisitsReplayed | None
    signals: tuple[Signal, ...]
    adopts: bool
    rule: str
    text: str


def _looks(loop: _Loop, candidate: LabConfig) -> list[VisitsReplayed]:
    return [
        r for r in _recorded(loop.runner, VisitsReplayed)
        if r.purpose == "held_out" and r.candidate == candidate
    ]  # fmt: skip


def _pinned_replay(loop: _Loop, candidate: LabConfig) -> VisitsReplayed | None:
    return next(
        (
            r for r in _recorded(loop.runner, VisitsReplayed)
            if r.purpose == "pinned" and r.candidate == candidate
        ),
        None,
    )  # fmt: skip


def _why_not(verdict: ReplayVerdict, pinned_said: str) -> str:
    """Why control's rule would not adopt, in the words a provisional gain's line keeps."""
    won, lost, tied = verdict.tasks_won or 0, verdict.tasks_lost or 0, verdict.tasks_tied or 0
    if verdict.p is not None and verdict.p >= REPLAY_ALPHA:
        return (
            f"{won} tasks won, {lost} lost of {won + lost + tied}, p {verdict.p:.3g}, not at "
            f"{REPLAY_ALPHA:.2f}"
        )
    if not verdict.adopted:
        return "slower by more than the margin over the pairs both passed"
    return pinned_said.removesuffix(": not adopted")


def reading_of(loop: _Loop, candidate: LabConfig, agent: str) -> Reading | None:
    """B166.18: the reading of a change set's held-out plays in this loop, every look pooled;
    none before its first. Control's rule is part 3's test by task, with the pinned set's
    margin and the time rule; note 162's signals are read and call for nothing."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    held = _looks(loop, candidate)
    if not held:
        return None
    with_change = [v for r in held for v in _flat(r.changed)]
    without = [v for r in held for v in _flat(r.unchanged)]
    verdict = replay_verdict(
        with_change, without, "quality", margin=runner.spec.policy.efficiency.min_saving,
        by_task=True,
    )  # fmt: skip
    pinned = _pinned_replay(loop, candidate)
    refused, said = pinned_verdict(
        _flat(pinned.changed) if pinned is not None else (),
        _flat(pinned.unchanged) if pinned is not None else (),
        harness.pinned.margin,
    )
    adopts = verdict.adopted and not refused
    rule = rule_line(adopts, "" if adopts else _why_not(verdict, said))
    signals: tuple[Signal, ...] = ()
    check = check_spec(loop)
    if check is not None:
        from habitat_core.harness_records import LoopResult

        signals = early_signals(
            LoopResult.model_validate(
                {
                    "diagnosis": "", "verdict": "adopted", "text": "",
                    **_arms("pinned", pinned), "lost": verdict.losses,
                    "handed_with": verdict.to_person_with or 0,
                    "handed_without": verdict.to_person_without or 0,
                }
            ),
            check.early, stacked=stacked(loop, agent),
        )  # fmt: skip
    looks = max((r.look or 1 for r in held), default=1)
    tasks = len({target_key(t) for r in held for t in r.targets})
    head = verdict.text.replace("on its visits:", "on its held-out tasks:", 1).rpartition(": ")[0]
    parts = [f"look {looks}: {head}", said.removesuffix(": not adopted")]
    if signals:
        parts.append(
            "signals: "
            + ", ".join(f"{s.name} {'fired' if s.fired else 'quiet'} ({s.read})" for s in signals)
        )
    parts.append(rule)
    return Reading(
        looks=looks, tasks=tasks, verdict=verdict, held=tuple(held), pinned=pinned,
        signals=signals, adopts=adopts, rule=rule, text="; ".join(parts),
    )  # fmt: skip


def measure(
    loop: _Loop, chosen: _Class, changed: ChangeSetRecorded, tasks: int, replays: int
) -> Move:
    """B166.18: one look at a change set: its first `tasks` held-out tasks at `replays`
    replays a side, less the plays this loop already holds of it, and the pinned set when
    this loop has not replayed it for the change set. A task measured before plays both arms
    again, so that no recorded play is counted twice; a task new to the change set may read
    its arm without the change from the record (part 2). The move's words are the reading,
    and its record the change set's: it ends nothing."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    if (harness.evidence or 1) >= 2:
        return _by_assignments(loop, chosen, changed, tasks, replays)
    began = runner.clock()
    agent, layer = chosen.agent, chosen.layer
    index = _step_of(loop, chosen)
    candidate, incumbent = _candidate(loop, chosen, changed), loop.start.config
    digest = candidate_digest(candidate)
    margin = runner.spec.policy.efficiency.min_saving
    look = 1 + sum(
        1 for m in loop.moves()
        if m.tool == "run_loop" and m.refused is None and m.record == changed.record
    )  # fmt: skip
    _pinned(runner, loop.plan, loop.number, loop.start, agents=(agent,))
    held = _looks(loop, candidate)
    have: dict[tuple[str, ...], int] = {}
    for record in held:
        if (record.look or 1) >= look:
            continue
        for target, plays in zip(record.targets, record.changed, strict=True):
            have[target_key(target)] = have.get(target_key(target), 0) + len(plays)
    groups: dict[tuple[int, bool], list[VisitTarget]] = {}
    for target in class_targets(chosen.visits(chosen.found.held_out))[:tasks]:
        lacks = replays - have.get(target_key(target), 0)
        if lacks > 0:
            groups.setdefault((lacks, target_key(target) in have), []).append(target)
    done = {tuple(target_key(t) for t in r.targets) for r in held if (r.look or 1) == look}
    jobs: list[tuple[str, tuple[VisitTarget, ...], int, str, bool]] = [
        (
            "held_out", tuple(targets), lacks,
            f"held-out-{index}-{digest}-look{look}-{'more' if again else 'new'}{lacks}", again,
        )
        for (lacks, again), targets in sorted(groups.items())
        if tuple(target_key(t) for t in targets) not in done
    ]  # fmt: skip
    pinned = class_targets(chosen.visits(_pinned_of(runner, agent)))
    if pinned and _pinned_replay(loop, candidate) is None:
        jobs.append(("pinned", pinned, harness.pinned.replays, f"pinned-{index}-{digest}", False))
    played: list[VisitRecord] = []
    if jobs:
        runner.progress(
            f"learning loop {loop.number}, look {look}: replaying "
            + " and ".join(
                f"{len(targets)} {purpose.replace('_', '-')} tasks {count} times a side"
                for purpose, targets, count, _, _ in jobs
            )
            + ", at once"
        )
        recorded = recorded_replays(runner, incumbent)

        def replay(
            job: tuple[str, tuple[VisitTarget, ...], int, str, bool],
        ) -> tuple[Arm, Arm, tuple[str, ...]]:
            _, targets, count, work, again = job
            return replay_arms(
                runner, candidate, incumbent, targets, count, work, [] if again else recorded
            )

        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            results = list(pool.map(replay, jobs))
        for (purpose, targets, _, _, _), (with_change, without, runs) in zip(
            jobs, results, strict=True
        ):
            runner.append(
                VisitsReplayed(
                    step=index, layer=layer, agent=agent, candidate=candidate, targets=targets,
                    changed=with_change, unchanged=without, unchanged_from=runs,
                    verdict=replay_verdict(
                        _flat(with_change), _flat(without), "quality", margin=margin,
                        by_task=purpose == "held_out",
                    ),
                    purpose=cast(Literal["held_out", "pinned"], purpose),
                    look=look if purpose == "held_out" else None,
                )
            )  # fmt: skip
            played.extend([*_flat(with_change), *_flat(without)])
    reading = reading_of(loop, candidate, agent)
    return _made(
        loop, "run_loop", began, record=changed.record, episodes=len(played),
        tokens=_visit_tokens(played),
        text=reading.text if reading is not None
        else "the class holds no held-out task to replay: no reading",
        error=None if reading is not None else "no held-out task was replayed",
    )  # fmt: skip


# --- Design note 169, part 3: a measurement by its assignments (B169.5 to B169.9, B169.21) --------


def assignment_target(target: VisitTarget) -> str:
    """An assignment's target: the target's key (`target_key`) as one name."""
    return "|".join(target_key(target))


def play_identity(loop: _Loop, config: LabConfig, agent: str, cohort: str) -> PlayIdentity:
    """B169.8, B169.21: what a play of `agent` with `config` depends on: the parts the
    environment's services report, the agent's model, prompt and harness from the
    configuration, and the cohort it is assigned for. A part not reported stays empty: it is
    unknown, and an unknown part never matches."""
    pieces = config.pieces(agent)
    reported = _scenarios(loop.runner).identity_parts()
    return PlayIdentity.model_validate(
        {
            **{name: value for name, value in reported.items() if name in IDENTITY},
            "model": pieces.option or config.routes or f"routes of {pieces.harness or 'default'}",
            "prompt": sha256_hex("\n".join((pieces.context, *pieces.curriculum)))[:16],
            "harness": pieces.harness or "default",
            "cohort": cohort,
        }
    )


def _assigned(held: Sequence[VisitsReplayed]) -> tuple[Assignment, ...]:
    """B169.7: the assignments a change set's recorded replays of one cohort already made:
    both arms of each target's recorded replicates."""
    return tuple(
        Assignment(target=assignment_target(target), replicate=replicate, arm=arm)
        for record in held
        for target, numbers in zip(record.targets, record.assigned, strict=False)
        for replicate in numbers
        for arm in ("changed", "unchanged")
    )  # fmt: skip


def _held_plays(
    records: Sequence[VisitsReplayed],
) -> tuple[tuple[HeldPlay, ...], dict[str, VisitRecord]]:
    """B169.8: the plays of the arm without the change that recorded replays hold with their
    assignment and identity (replays of version 2 only: an older replay records neither),
    and each play's visit by its episode."""
    plays: list[HeldPlay] = []
    visits: dict[str, VisitRecord] = {}
    for record in records:
        if record.identity is None or not record.assigned or record.unchanged_from:
            continue
        for target, numbers, arm in zip(
            record.targets, record.assigned, record.unchanged, strict=False
        ):
            for replicate, visit in zip(numbers, arm, strict=False):
                plays.append(
                    HeldPlay(
                        assignment=Assignment(
                            target=assignment_target(target), replicate=replicate,
                            arm="unchanged",
                        ),
                        identity=record.identity, run=visit.run, archive=visit.episode,
                        passed=visit.outcome == "pass", tokens=visit.tokens,
                    )
                )  # fmt: skip
                visits.setdefault(visit.episode, visit)
    return tuple(plays), visits


@dataclass(frozen=True, slots=True)
class _Batch:
    """One replicate's plays of a measurement: its targets, whether the arm without the
    change is played (else read from the record), the visits read, and its work name."""

    replicate: int
    targets: tuple[VisitTarget, ...]
    both: bool
    read: tuple[tuple[VisitRecord, ...], ...]
    work: str


def _batches(
    loop: _Loop,
    measured: Measurement,
    by_key: Mapping[str, VisitTarget],
    prefix: str,
    cohort: str,
    identity: PlayIdentity,
) -> tuple[list[_Batch], tuple[str, ...]]:
    """B169.7, B169.8: the measurement's missing assignments as batches, one replicate each,
    the arm without the change read from the record per assignment where its whole identity
    matches; and why the others missed, each once."""
    wanted = [a for a in measured.missing if a.arm == "unchanged"]
    plays, visits = _held_plays(recorded_replays(loop.runner, loop.start.config))
    hits, misses = read_record(wanted, identity, plays)
    read = {(h.assignment.target, h.assignment.replicate): visits[h.archive] for h in hits}
    changed = {(a.target, a.replicate) for a in measured.missing if a.arm == "changed"}
    found: list[_Batch] = []
    for replicate, keys in by_replicate(measured.missing):
        keys = tuple(k for k in keys if (k, replicate) in changed)
        alone = tuple(k for k in keys if (k, replicate) in read)
        both = tuple(k for k in keys if (k, replicate) not in read)
        if both:
            found.append(
                _Batch(
                    replicate, tuple(by_key[k] for k in both), True, (),
                    assignment_work(prefix, cohort, replicate),
                )
            )  # fmt: skip
        if alone:
            found.append(
                _Batch(
                    replicate, tuple(by_key[k] for k in alone), False,
                    tuple((read[k, replicate],) for k in alone),
                    assignment_work(f"{prefix}-a", cohort, replicate),
                )
            )  # fmt: skip
    return found, tuple(dict.fromkeys(m.why for m in misses))


def _by_assignments(
    loop: _Loop, chosen: _Class, changed: ChangeSetRecorded, tasks: int, replays: int
) -> Move:
    """Design note 169, part 3: one look at a change set by its assignments. The ask is sized
    to the class's held-out targets (B169.5); the list of `(target, replicate, arm)` is built
    before any play from what this loop holds of the change set on the same cohort; a look
    that adds no assignment plays nothing, takes no look number and is a memo (B169.6); each
    missing replicate is played as its own batch under its own work name, its seed the
    replicate (B169.7); the arm without the change is read from the record per assignment
    only where every part of its identity is known and equal (B169.8); a cohort shares no
    play with another (B169.9); every replay records its assignments, its cohort and its
    identity (B169.21). The pinned set is replayed once a change set, as before."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    began = runner.clock()
    agent, layer = chosen.agent, chosen.layer
    index = _step_of(loop, chosen)
    candidate, incumbent = _candidate(loop, chosen, changed), loop.start.config
    digest = candidate_digest(candidate)
    margin = runner.spec.policy.efficiency.min_saving
    available = class_targets(chosen.visits(chosen.found.held_out))
    by_key = {assignment_target(t): t for t in available}
    if not by_key:
        return _made(
            loop, "run_loop", began, record=changed.record, seconds=0.0,
            text="the class holds no held-out task to replay: no reading",
            error="no held-out task was replayed",
        )  # fmt: skip
    cohort = cohort_of(tuple(by_key))
    held = [r for r in _looks(loop, candidate) if r.cohort == cohort]
    measured = measurement(tuple(by_key), tasks, replays, _assigned(held))
    if measured.adds_nothing:
        reading = reading_of(loop, candidate, agent)
        return _made(
            loop, "run_loop", began, record=changed.record, seconds=0.0, memo=True,
            text=f"adds no assignment ({measured.text}): the reading in hand, "
            + (reading.text if reading is not None else "none"),
        )  # fmt: skip
    look = 1 + sum(
        1 for m in loop.moves()
        if m.tool == "run_loop" and m.refused is None and m.record == changed.record
        and not m.memo
    )  # fmt: skip
    _pinned(runner, loop.plan, loop.number, loop.start, agents=(agent,))
    identity = play_identity(loop, incumbent, agent, cohort)
    batches, missed = _batches(
        loop, measured, by_key, f"held-out-{index}-{digest}", cohort, identity
    )
    pinned = class_targets(chosen.visits(_pinned_of(runner, agent)))
    pinned_due = bool(pinned) and _pinned_replay(loop, candidate) is None
    executor = _scenarios(runner)
    runner.progress(
        f"learning loop {loop.number}, look {look}: {measured.text}; replaying "
        + ", ".join(
            f"replicate {b.replicate} of {len(b.targets)} held-out tasks"
            + ("" if b.both else ", the arm without the change read from the record")
            for b in batches
        )
        + (f" and {len(pinned)} pinned tasks" if pinned_due else "")
        + (f"; the record stands in for no play: {'; '.join(missed)}" if missed else "")
    )

    def play(batch: _Batch) -> tuple[Arm, ...]:
        configs = [candidate, incumbent] if batch.both else [candidate]
        return executor.replay_visits(configs, batch.targets, 1, batch.work, batch.replicate)

    def play_pinned() -> tuple[Arm, ...]:
        return executor.replay_visits(
            [candidate, incumbent], pinned, harness.pinned.replays, f"pinned-{index}-{digest}"
        )

    with ThreadPoolExecutor(max_workers=len(batches) + 1) as pool:
        future = pool.submit(play_pinned) if pinned_due else None
        results = list(pool.map(play, batches))
        pinned_arms = future.result() if future is not None else None
    played: list[VisitRecord] = []
    for batch, arms in zip(batches, results, strict=True):
        with_change, without = (arms[0], arms[1]) if batch.both else (arms[0], batch.read)
        runner.append(
            VisitsReplayed(
                step=index, layer=layer, agent=agent, candidate=candidate,
                targets=batch.targets, changed=with_change, unchanged=without,
                unchanged_from=() if batch.both
                else tuple(dict.fromkeys(v.run for arm in batch.read for v in arm)),
                verdict=replay_verdict(
                    _flat(with_change), _flat(without), "quality", margin=margin, by_task=True
                ),
                purpose="held_out", look=look,
                assigned=tuple((batch.replicate,) for _ in batch.targets),
                cohort=cohort, identity=identity,
            )
        )  # fmt: skip
        played.extend(_flat(with_change))
        if batch.both:
            played.extend(_flat(without))
    if pinned_arms is not None:
        with_change, without = pinned_arms
        runner.append(
            VisitsReplayed(
                step=index, layer=layer, agent=agent, candidate=candidate, targets=pinned,
                changed=with_change, unchanged=without,
                verdict=replay_verdict(
                    _flat(with_change), _flat(without), "quality", margin=margin
                ),
                purpose="pinned",
            )
        )  # fmt: skip
        played.extend([*_flat(with_change), *_flat(without)])
    reading = reading_of(loop, candidate, agent)
    return _made(
        loop, "run_loop", began, record=changed.record, episodes=len(played),
        tokens=_visit_tokens(played),
        text=f"{measured.text}; "
        + (reading.text if reading is not None else "no reading"),
        error=None if reading is not None else "no held-out task was replayed",
    )  # fmt: skip


# --- adopt, refuse (B166.19, B166.20, B166.27) ---------------------------------------------------


def decide(
    loop: _Loop,
    chosen: _Class,
    changed: ChangeSetRecorded,
    decision: Decision,
    reason: str,
    by: DecidedBy,
    trial: VisitsReplayed | None,
) -> ResultRecorded:
    """B166.19, B166.20: the loop's result, decided: "adopted" (the change set is in effect,
    its gain provisional until control verifies it) or "refused", with who decided, the lab
    agent's reason and the rule's line beside it. B166.27: `by` is the rule where control
    decided in the lab agent's place, on the same reading. Recorded once, with its move."""
    runner = loop.runner
    began = runner.clock()
    agent, layer = chosen.agent, chosen.layer
    candidate = _candidate(loop, chosen, changed)
    reading = reading_of(loop, candidate, agent)
    adopted = decision == "adopt"
    who = "the lab agent" if by == "lab_agent" else "control's rule, in the lab agent's place"
    said = f"{'adopted' if adopted else 'refused'} by {who}"
    if by == "lab_agent":
        said += f": {reason}"
    more: dict[str, object] = {
        **_arms("trial", trial), "decided_by": by, "reason": reason if by == "lab_agent" else "",
    }  # fmt: skip
    if reading is None:
        said += "; no held-out reading"
    else:
        said += f"; {reading.rule}; {reading.text.removesuffix(f'; {reading.rule}')}"
        index = _step_of(loop, chosen)
        steps = [
            s for s in runner.state().steps
            if s.step == index and s.phase == "planned" and s.candidate == candidate
        ]  # fmt: skip
        if not steps:
            proposed = next(
                (
                    p for p in reversed(_recorded(runner, AttemptProposed))
                    if p.step == index and p.candidate == changed.candidate
                ),
                None,
            )  # fmt: skip
            label = (
                f"the change set {short(changed.record)}: "
                f"{_clipped(changed.change_set.summary) or 'no summary'}"
            )
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=loop.start.config,
                    candidate=candidate, paired=None,
                    outcome="promoted" if adopted else "not_confirmed",
                    reasons=(label, said), spend=SpendTotal(), seconds=0.0, round=None,
                    episodes=0, attempt=proposed.attempt if proposed is not None else 1,
                    label=label, agent=agent, screen=None,
                )
            )  # fmt: skip
        verdict = reading.verdict
        with_change = [v for r in reading.held for v in _flat(r.changed)]
        without = [v for r in reading.held for v in _flat(r.unchanged)]
        passed = (
            sum(1 for v in with_change if v.outcome == "pass"),
            sum(1 for v in without if v.outcome == "pass"),
        )
        more |= {
            "held_with": ArmCount(passed=passed[0], played=len(with_change)),
            "held_without": ArmCount(passed=passed[1], played=len(without)),
            **_arms("pinned", reading.pinned),
            "gain_points": gain_points((passed[0], len(with_change)), (passed[1], len(without)))
            if adopted else 0.0,
            "won": verdict.wins, "lost": verdict.losses, "p": verdict.p,
            "tasks_won": verdict.tasks_won, "tasks_lost": verdict.tasks_lost,
            "tasks_tied": verdict.tasks_tied,
            "handed_with": verdict.to_person_with or 0,
            "handed_without": verdict.to_person_without or 0,
            "signals": reading.signals, "rule": reading.rule, "rule_adopts": reading.adopts,
            "looks": reading.looks,
        }  # fmt: skip
    if adopted:
        more["provisional"] = True
    result = _record_result(
        loop, chosen, "adopted" if adopted else "refused", said,
        plan=changed.change_set.plan, change_set=changed.record, more=more,
    )  # fmt: skip
    if decision not in loop.made():
        _made(loop, decision, began, record=result.record, seconds=0.0, text=said)
    return result


# --- revert, check (B166.21, B166.22) ------------------------------------------------------------


def in_effect(loop: _Loop, payloads: Sequence[object] | None = None) -> tuple[int, ...]:
    """The loops whose adoptions are in effect, oldest first: those the experiment recorded
    as adopted and no check or revert withdrew."""
    found = history(loop) if payloads is None else payloads
    reverted = set(check_ledger(found).reverted)
    return tuple(
        sorted(
            {
                p.loop for p in found
                if isinstance(p, ResultRecorded) and p.result.verdict == "adopted"
                and p.loop not in reverted
            }
        )
    )  # fmt: skip


def revert(loop: _Loop, newest: int, reason: str) -> Move:
    """B166.21: the newest adoption in effect withdrawn on the lab agent's word: recorded
    with the reason (`CheckPlayed` of the kind `revert`, which played nothing), so that the
    loop's start is no longer handed on and every rate leaves its gain out; the tracker asked
    with it; and the move."""
    runner = loop.runner
    began = runner.clock()
    recorded = next((c for c in _recorded(runner, CheckPlayed) if c.kind == "revert"), None)
    if recorded is None:
        before = start_config(loop, newest)
        recorded = CheckPlayed(
            loop=loop.number, experiment=loop.experiment, experiment_run=loop.experiment_run,
            kind="revert", covers=(), config=before,
            reference_plays=len(reference_of(runner.store.read())), withdrawn=newest,
            reverted=(newest,), in_effect=before, reason=reason,
            text=f"learning loop {newest} adopted, then reverted by the lab agent: {reason}",
        )  # fmt: skip
        runner.append(recorded)
    track_withdrawal(loop, recorded.text, (newest,), (recorded.text,))
    return _made(
        loop, "revert", began, seconds=0.0,
        text=f"the adoption of learning loop {newest} is withdrawn; the configuration in "
        f"effect is the one that loop started from: {reason}",
    )  # fmt: skip


def asked_check(loop: _Loop) -> Move:
    """B166.22: the check of the processes the lab agent asks for: the configuration in
    effect against the reference, as an early check is played. A check that holds covers
    every adoption up to it; one that reads a visit broken reverts nothing and says so."""
    runner, number = loop.runner, loop.number
    began = runner.clock()
    played = next((c for c in _recorded(runner, CheckPlayed) if c.kind == "asked"), None)
    if played is None:
        covers = ledger(loop).open
        _started(loop, "asked", covers)
        runner.progress(
            f"learning loop {number}: a check of the processes the lab agent asked for, "
            f"covering the adoptions of learning loops {', '.join(str(n) for n in covers)}"
        )
        played = _play(loop, "asked", f"asked-{number}", _in_effect(runner, loop.start), covers)
        runner.append(played)
    covered = ", ".join(str(n) for n in played.covers)
    tail = (
        f"; the adoptions of learning loops {covered} are covered" if played.checked
        else f"; nothing is reverted: the adoptions of learning loops {covered} stay in effect "
        "and provisional, and a revert is yours to choose"
        if played.broken
        else "; it could read no visit, and covers nothing"
    )  # fmt: skip
    return _made(loop, "check", began, text=f"{played.text}{tail}")


# --- What "verified" is, in the report (B166.25, B166.26, B166.29) -------------------------------


def _agent_of(payloads: Sequence[object], loop: int) -> str:
    return next(
        (p.failure_class.agent for p in payloads if isinstance(p, ClassNamed) and p.loop == loop),
        "",
    )


def adoption_lines(payloads: Sequence[object]) -> tuple[tuple[int, str, str], ...]:
    """B166.28, B166.34: each adoption the experiment recorded, oldest first: its loop, its
    agent and its state in control's words."""
    ledger_now = check_ledger(payloads)
    found: list[tuple[int, str, str]] = []
    for payload in payloads:
        if not isinstance(payload, ResultRecorded):
            continue
        state = gain_state(payload.loop, payload.result, ledger_now)
        if state is not None:
            found.append((payload.loop, _agent_of(payloads, payload.loop), state.text))
    return tuple(sorted(found))


def decision_lines(
    payloads: Sequence[object], ledger_now: CheckLedger
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """B166.29: every decision of `payloads` (an experiment run's loops), in order, each with
    the lab agent's reason, the rule's line and what the checks found; and those where the
    lab agent and the rule differed."""
    decisions: list[str] = []
    differed: list[str] = []
    for payload in payloads:
        if isinstance(payload, ResultRecorded) and payload.result.decided_by is not None:
            result = payload.result
            adopted = result.verdict in ("adopted", "reverted")
            who = "the lab agent" if result.decided_by == "lab_agent" else "control's rule"
            state = gain_state(payload.loop, result, ledger_now)
            line = (
                f"learning loop {payload.loop}: {'adopt' if adopted else 'refuse'} by {who}"
                + (f": {result.reason}" if result.reason else "")
                + f"; {result.rule or 'no held-out reading'}; "
                + (state.text if state is not None else "nothing adopted")
            )
            decisions.append(line)
            if result.decided_by == "lab_agent" and result.rule_adopts is not None and (
                adopted != result.rule_adopts
            ):  # fmt: skip
                differed.append(
                    line
                    + (
                        "; the verified figure counts none of its gain, as the rule has it"
                        if adopted
                        else "; nothing was adopted, so no figure bears it out"
                    )
                )
        elif isinstance(payload, CheckPlayed) and payload.kind == "revert":
            decisions.append(
                f"learning loop {payload.loop}: revert of learning loop {payload.withdrawn} by "
                f"the lab agent: {payload.reason}"
            )
        elif isinstance(payload, MoveMade) and payload.move.arguments.get("after_check"):
            move = payload.move
            who = "note 162's rule, in the lab agent's place" if move.fallback else "the lab agent"
            decisions.append(
                f"learning loop {payload.loop}: {move.tool} after a check read a visit broken, "
                f"by {who}: {move.fallback or move.reason}"
            )
    return tuple(decisions), tuple(differed)


# --- Part 5: what the agents are told (B166.30 to B166.34) ---------------------------------------


def _experiment_payloads(loop: _Loop) -> list[object]:
    return history(loop)


def _precedent_line(agent: str, where: str, found: Precedent) -> str:
    return (
        f'precedent, {agent.title()}: {where} learning loop {found.loop}, the class "'
        f'{found.statement}": {found.state}; {_clipped(found.text, 240)}'
    )


def precedent_lines(loop: _Loop, agents: Sequence[str]) -> tuple[str, ...]:
    """B166.31: the environment's precedents for `agents`: at most five an agent, newest
    first (this experiment's loops, then the record's other experiments, the run that changed
    last first), each with its state in control's words. An agent with none says so. B166.30:
    a precedent holds a class in words, a state and a result's counts, and no task."""
    own = precedents_of(_experiment_payloads(loop))
    record = [
        (m.experiment or m.run, p)
        for m in _scenarios(loop.runner).recorded_measurements()
        if m.experiment != loop.experiment
        for p in m.precedents
    ]
    found: list[str] = []
    for agent in agents:
        mine = [
            *(("this experiment's", p) for p in own if p.agent == agent),
            *((f"{where}'s", p) for where, p in record if p.agent == agent),
        ][:PRECEDENTS]
        if not mine:
            found.append(f"no precedent of {agent.title()} in the record")
        found.extend(_precedent_line(agent, where, p) for where, p in mine)
    return tuple(found)


def _visit_words(scenario: str, store: str) -> str:
    process = SCENARIO_WORDS.get(scenario, scenario).removeprefix("the ")
    return f"the {process}'s {store_word(store)} visit"


def _start_plays_of(loop: _Loop) -> tuple[tuple[JourneyRecord, ...], ...]:
    """The plays of the start the record holds: the reference when the run recorded it, else
    the start's own plays."""
    return reference_of(loop.runner.store.read()) or _start_plays(loop.runner, loop.start)


def reference_line(loop: _Loop, agent: str) -> str:
    """B166.32, B166.33: each visit of the processes `agent` takes part in, with how many of
    the start's plays on record it passed. Visits of the processes are no held-out work."""
    plays = _start_plays_of(loop)
    counts: dict[tuple[str, str], list[int]] = {}
    for play in plays:
        for journey in play:
            for visit in journey.visits:
                if agent in visit.agents:
                    seen = counts.setdefault((journey.scenario, visit.store), [0, 0])
                    seen[0] += 1 if visit.outcome == "pass" else 0
                    seen[1] += 1
    head = (
        f"{agent.title()}'s visits of the processes, in the {len(plays)} "
        f"play{'' if len(plays) == 1 else 's'} of the start on record: "
    )
    if not counts:
        return head + "none"
    return head + "; ".join(
        f"{_visit_words(scenario, store)} passed {passed} of {played}"
        for (scenario, store), (passed, played) in counts.items()
    )


def guard_line(loop: _Loop, chosen: _Class) -> str:
    """B166.32: the agent's guard points as a table by tool: each write tool it used right,
    and in how many passed episodes. B166.30: an episode of a held-out or a sealed task, or of
    a task the class holds out, is not counted."""
    runner, agent, store = loop.runner, chosen.agent, chosen.store
    head = f"what {agent.title()} does right, by tool: "
    plays = (*_start_plays(runner, loop.start), *reference_of(runner.store.read()))
    parts = _scenarios(runner).partitions(agent, store)
    held = {base_task(t) for t in chosen.found.held_out}
    seen: set[str] = set()
    passed: list[VisitRecord] = []
    for visit in (*chosen.survey.visits, *(v for play in plays for j in play for v in j.visits)):
        if visit.outcome != "pass" or agent not in visit.agents or visit.episode in seen:
            continue
        seen.add(visit.episode)
        if base_task(visit.task) in held or task_part(visit.task, parts) in ("held_out", "sealed"):
            continue
        passed.append(visit)
    try:
        scoped = cast(DecisionsExecutor, _scenarios(runner).for_agent(agent, store))
        points = scoped.guard_candidates(passed)
    except Exception as error:  # the table is advice: a record that cannot be read fails no ask
        return head + f"not read ({error})"
    episodes: dict[str, set[str]] = {}
    for point in points:
        if point.failure or point.turn.kind != "decisive_write" or not point.turn.tool:
            continue
        episodes.setdefault(point.turn.tool, set()).add(point.episode)
    if not episodes:
        return head + "no write it made right in a passed episode is on record"
    return head + "; ".join(
        f"{tool} right in {len(found)} passed episode{'' if len(found) == 1 else 's'}"
        for tool, found in sorted(episodes.items(), key=lambda item: (-len(item[1]), item[0]))
    )


def class_lines(loop: _Loop, chosen: _Class) -> tuple[str, ...]:
    """B166.31, B166.32: what the plan's and the change set's asks hold beside the earlier
    results: the precedents of the diagnosis's agent, its guard table by tool, and its visits
    of the processes with the reference's counts."""
    return (
        *precedent_lines(loop, (chosen.agent,)),
        guard_line(loop, chosen),
        reference_line(loop, chosen.agent),
    )


def pinned_lines(loop: _Loop, agents: Sequence[str]) -> tuple[str, ...]:
    """B166.33: each agent's pinned set's size, where the experiment recorded one."""
    sets: dict[str, int] = {}
    for payload in history(loop):
        if isinstance(payload, PinnedSetRecorded):
            sets[payload.agent] = len(payload.pinned)
    return tuple(
        f"{agent.title()}'s pinned set: {sets[agent]} tasks" for agent in agents if agent in sets
    )


def write_precedents(loop: _Loop) -> None:
    """B166.34: control's own entry of the precedents bank for each result of the experiment
    that named a class, which leads with the result's state; a new version when a check or a
    revert changed the state. An entry that is not written fails nothing."""
    runner = loop.runner
    payloads = _experiment_payloads(loop)
    written: dict[str, tuple[int, str]] = {}
    for payload in payloads:
        if isinstance(payload, MemoryWritten) and payload.entry.about.get("by") == BY_CONTROL:
            state = payload.entry.about.get("state")
            written[payload.entry.entry] = (payload.entry.version, str(state))
    for found in reversed(precedents_of(payloads)):
        entry = f"{RESULT_ENTRY}-{loop.experiment}-{found.loop}"[-120:]
        version, state = written.get(entry, (0, ""))
        if state == found.state:
            continue
        about: Mapping[str, JsonValue] = {
            "by": BY_CONTROL, "experiment": loop.experiment, "loop": found.loop,
            "agent": found.agent, "state": found.state, "version": version + 1,
        }  # fmt: skip
        content = (
            f'{found.state[:1].upper()}{found.state[1:]}. {found.agent.title()}, the class "'
            f'{found.statement}", learning loop {found.loop} of {loop.experiment}: '
            f"{found.text}"
        )
        answer = _agents(runner).remember(
            RememberAsk(
                loop=loop.number, entry=entry, content=content[:ENTRY_CHARS], about=about,
                bank="precedents",
            )
        )  # fmt: skip
        if answer.entry is None:
            runner.progress(
                f"learning loop {loop.number}: control's precedent {entry} was not written: "
                f"{answer.error}"
            )
            continue
        runner.append(MemoryWritten(loop=loop.number, entry=answer.entry))


__all__ = [
    "BY_CONTROL",
    "WOULD_NOT",
    "Reading",
    "adoption_lines",
    "asked_check",
    "class_lines",
    "decide",
    "decides",
    "decision_lines",
    "in_effect",
    "measure",
    "pinned_lines",
    "precedent_lines",
    "reading_of",
    "reference_line",
    "revert",
    "write_precedents",
]
