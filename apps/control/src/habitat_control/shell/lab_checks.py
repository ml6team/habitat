"""The check of the processes, once an experiment run (design note 162).

Under a spec's `harness.check` a loop that adopts plays no run of the processes. The
processes are played against the reference in two places only:

- **An early check** inside a loop whose own measurements fired a signal (B162.11): the
  loop's configuration, `check.plays` plays in two batches. A broken visit reverts the loop;
  none makes every adoption up to it checked.
- **The end check** when an experiment run ends with adoptions no check covered (B162.13 to
  B162.15): the configuration in effect; on a broken visit the covered adoptions are
  withdrawn newest first, the broken visits' journeys played again after each, until a
  configuration holds.

Everything is a function of the run's log and its chain's logs: a check or a withdrawal
recorded is not made again, and a run of the processes cut short keeps the journeys it
completed (B162.18). No agent's ask, tool or move reaches a function of this module (B162.4).
"""
# pyright: reportPrivateUsage=false

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Final

from habitat_core.events import (
    AgentLoopFinished,
    CheckKind,
    CheckPlayed,
    CheckStarted,
    ExperimentRunStarted,
    MemoryWritten,
    MoveMade,
    ResultRecorded,
    ScenariosRan,
)
from habitat_core.harness_loop import CheckLedger, check_ledger
from habitat_core.harness_records import LoopResult, Move, Signal
from habitat_core.lab import CheckSpec
from habitat_core.lab_types import JourneyRecord, LabConfig, VisitVerdict
from habitat_core.plays import (
    broken_visits,
    check_line,
    check_verdicts,
    could_change,
    readable_scenarios,
    visit_verdicts,
)
from pydantic import JsonValue

from habitat_control.shell.lab_harness import (
    TrackQuery,
    _agents,
    _chain,
    _Loop,
    tokens_of,
)
from habitat_control.shell.lab_scenarios import (
    SCENARIOS,
    ProcessesPlayed,
    StartRecord,
    _broken_words,
    _in_effect,
    _recorded,
    _scenarios,
    _start_plays,
    record_reference,
    reference_of,
    reference_works,
    screens,
)

# B162.12: the plays of a check's first batch; the others are played only for the journeys
# that hold a visit whose verdict could still change.
FIRST_BATCH: Final = 3
# How a check's works are named: `processes-check-<tag>-play<n>`.
WORK: Final = "processes-check"


def check_spec(loop: _Loop) -> CheckSpec | None:
    harness = loop.spec.harness
    return harness.check if harness is not None else None


def history(loop: _Loop) -> list[object]:
    """Everything the experiment recorded, oldest first: the chain's earlier runs, then this
    run."""
    earlier = [p for _, payloads in reversed(_chain(loop)) for p in payloads]
    return [*earlier, *(e.payload for e in loop.runner.store.read())]


def ledger(loop: _Loop) -> CheckLedger:
    """Which of the experiment's adoptions a check has covered, as its logs say now."""
    return check_ledger(history(loop))


def _loop_of(payloads: Sequence[object]) -> int | None:
    for payload in payloads:
        if isinstance(payload, MoveMade | AgentLoopFinished | ExperimentRunStarted):
            return payload.loop
    return None


def start_config(loop: _Loop, number: int) -> LabConfig:
    """The configuration loop `number` started from: what is in effect once its adoption is
    withdrawn."""
    if number == loop.number:
        return loop.start.config
    for _, payloads in _chain(loop):
        if _loop_of(payloads) != number:
            continue
        first = next(
            (p for p in payloads if isinstance(p, ScenariosRan) and p.purpose == "start"), None
        )
        if first is not None:
            return first.config
    return loop.start.config


def origin(loop: _Loop) -> StartRecord:
    """The experiment's start, which the reference is played on: its first loop's start. A
    later loop's start carries the same plays (`source_record`)."""
    for _, payloads in reversed(_chain(loop)):
        first = next(
            (p for p in payloads if isinstance(p, ScenariosRan) and p.purpose == "start"), None
        )
        if first is not None:
            return StartRecord(
                journeys=first.journeys, config=first.config, source=first.source or ""
            )
    return loop.start


def stacked(loop: _Loop, agent: str) -> bool:
    """Whether `agent` already has an adoption in effect that no check covered (§3)."""
    open_loops = set(ledger(loop).open)
    return any(
        isinstance(p, AgentLoopFinished) and p.loop in open_loops and p.agent == agent
        for p in history(loop)
    )


def _scenarios_of(visits: Sequence[VisitVerdict]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v.visit.partition("/")[0] for v in visits))


def _play(
    loop: _Loop,
    kind: CheckKind,
    tag: str,
    config: LabConfig,
    covers: tuple[int, ...],
    *,
    only: tuple[str, ...] | None = None,
    signals: Sequence[Signal] = (),
    withdrawn: int | None = None,
    falls_back: LabConfig | None = None,
) -> CheckPlayed:
    """One configuration played and read against the reference (B162.11, B162.12, B162.15):
    the reference's missing plays at once with the first batch; the later plays only for the
    journeys that hold a visit whose verdict could still change; with `only`, those
    scenarios' journeys, every play at once, as under the spec's `check.at_once` (B162.27).
    Without `only`, the reference names the
    scenarios to play before any play (B162.21 to B162.23): those that hold a readable
    visit, or could once the reference's missing plays are played; with none, nothing is
    played and nothing is made checked. Recorded once (`CheckPlayed`)."""
    runner = loop.runner
    check = check_spec(loop)
    assert check is not None
    executor = _scenarios(runner)
    began = origin(loop)
    missing = reference_works(runner, began)
    named = only
    if only is None:
        # The reference as the run holds it now: recorded, or the start's plays that the
        # missing plays will be added to.
        so_far = (
            reference_of(runner.store.read()) if missing is None else _start_plays(runner, began)
        )
        every = tuple(dict.fromkeys(j.scenario for play in so_far for j in play))
        named = readable_scenarios(so_far, check.plays, runner.spec.reference_plays or 0)
        left_out = [s for s in every if s not in named]
        if left_out:
            runner.progress(
                f"learning loop {loop.number}: the check plays "
                f"{len(named)} of {len(every)} scenarios"
                + (f" ({', '.join(named)})" if named else "")
                + f"; {', '.join(left_out)} "
                + ("hold" if len(left_out) > 1 else "holds")
                + " no visit it could read broken"
            )
        else:
            # Every scenario: asked for as before the amendment.
            named = None
    nothing = named is not None and not named
    # B162.27: under `check.at_once` every play is in the first batch, as for a withdrawal.
    whole = only is not None or check.at_once
    first = check.plays if whole else min(FIRST_BATCH, check.plays)
    jobs: list[tuple[LabConfig, str, tuple[str, ...] | None]] = [
        *((began.config, work, None) for work in missing or ()),
        *(
            (config, f"{WORK}-{tag}-play{n}", named)
            for n in range(1, (0 if nothing else first) + 1)
        ),
    ]

    def play(job: tuple[LabConfig, str, tuple[str, ...] | None]) -> ProcessesPlayed:
        if job[2] is None:
            return executor.processes(job[0], SCENARIOS, job[1])
        return executor.processes(job[0], SCENARIOS, job[1], job[2])

    def at_once(
        todo: Sequence[tuple[LabConfig, str, tuple[str, ...] | None]],
    ) -> list[ProcessesPlayed]:
        if not todo:
            return []
        with ThreadPoolExecutor(max_workers=len(todo)) as pool:
            return list(pool.map(play, todo))

    if missing:
        runner.progress(
            f"learning loop {loop.number}: the reference, {len(missing)} more plays of the "
            "experiment's start, at once with the check's first plays"
        )
    played = at_once(jobs)
    if missing is not None:
        record_reference(runner, began, played[: len(missing)])
    reference = reference_of(runner.store.read())
    plays: list[tuple[JourneyRecord, ...]] = [p.journeys for p in played[len(missing or ()) :]]
    batches = [] if nothing else [first]
    left = check.plays - first
    if left > 0 and not nothing:
        so_far = visit_verdicts(reference, plays)
        again = _scenarios_of(
            [
                v for v in so_far
                if could_change(v.before, v.before_plays, v.after, v.after_plays, check.plays)
            ]
        )  # fmt: skip
        if again:
            more = at_once(
                [
                    (config, f"{WORK}-{tag}-play{n}", again)
                    for n in range(first + 1, check.plays + 1)
                ]
            )
            plays.extend(p.journeys for p in more)
            batches.append(left)
    verdicts = check_verdicts(reference, plays, check.plays, whole=only is None)
    # B157.16, B162.3: a visit the loop's start already read broken against the reference
    # reverts nothing; B162.2: neither does one that is not readable.
    already = visit_verdicts(reference, _start_plays(runner, loop.start))
    broken = tuple(v for v in broken_visits(verdicts, already) if v.readable)
    line = check_line(verdicts)
    if broken:
        line += f": {_broken_words(broken)}"
    kept = not broken
    # B162.22: a check that could read no visit checked nothing: the gains stay provisional.
    read = any(v.readable for v in verdicts)
    in_effect = config if kept or falls_back is None else falls_back
    return CheckPlayed(
        loop=loop.number, experiment=loop.experiment, experiment_run=loop.experiment_run,
        kind=kind, covers=covers,
        config=config, reference_plays=len(reference), plays=tuple(plays),
        batches=tuple(batches), verdicts=verdicts, broken=broken, signals=tuple(signals),
        withdrawn=withdrawn, checked=covers if kept and read else (),
        reverted=(withdrawn,) if withdrawn is not None else (),
        in_effect=in_effect, text=line,
    )  # fmt: skip


def _started(loop: _Loop, kind: CheckKind, covers: tuple[int, ...]) -> None:
    runner = loop.runner
    if any(s.kind == kind for s in _recorded(runner, CheckStarted)):
        return
    runner.append(
        CheckStarted(
            loop=loop.number,
            experiment=loop.experiment,
            experiment_run=loop.experiment_run,
            kind=kind,
            covers=covers,
        )
    )


def early_check(loop: _Loop, candidate: LabConfig, signals: Sequence[Signal]) -> CheckPlayed:
    """B162.11: the check a fired signal calls for, in the loop that adopted: the loop's
    configuration against the reference. With no visit broken every adoption up to this loop
    is checked; with one broken this loop is reverted and its start stays in effect."""
    runner, number = loop.runner, loop.number
    done = next((c for c in _recorded(runner, CheckPlayed) if c.kind == "early"), None)
    if done is not None:
        return done
    covers = (*ledger(loop).open, number)
    _started(loop, "early", covers)
    named = ", ".join(s.name for s in signals if s.fired)
    runner.progress(
        f"learning loop {number}: an early check of the processes, called for by its "
        f"signals ({named})"
    )
    played = _play(
        loop, "early", f"early-{number}", candidate, covers, signals=signals,
        falls_back=loop.start.config,
    )  # fmt: skip
    if played.broken:
        played = played.model_copy(update={"reverted": (number,)})
    runner.append(played)
    runner.progress(f"learning loop {number}, the early check: {played.text}")
    return played


def _after_check_moves(loop: _Loop) -> list[Move]:
    """Design note 166 (B166.23): the answers this run recorded to control's ask after a
    check that read a visit broken, in order: each a `revert` or a `keep`."""
    return [m.move for m in _recorded(loop.runner, MoveMade) if m.move.arguments.get("after_check")]


def end_check(
    loop: _Loop, ask: Callable[[CheckPlayed], Move] | None = None
) -> tuple[CheckPlayed, ...]:
    """B162.13 to B162.15: the end check of the experiment run this loop ends, and the
    withdrawals it leads to; nothing when no adoption is uncovered (B162.6). The records, in
    the order they were made: the last one's configuration is in effect.

    Design note 166, part 4 (B166.23, B166.24): where the lab agent decides, control
    withdraws nothing by itself after a broken visit. It reads the answer this run recorded
    for the check (a `revert` or a `keep` move), else asks for it (`ask`); a `keep` ends the
    withdrawals with the adoptions in effect. With no `ask`, or once an answer was made in
    the lab agent's place, note 162's rule decides: newest first until a configuration
    holds."""
    runner, number = loop.runner, loop.number
    if check_spec(loop) is None:
        return ()
    asks = loop.lab and screens(loop.spec)
    mine = [c for c in _recorded(runner, CheckPlayed) if c.kind in ("end", "repeat")]
    if not mine:
        covers = ledger(loop).open
        if not covers:
            return ()
        _started(loop, "end", covers)
        runner.progress(
            f"learning loop {number}: the end check of the processes, covering the adoptions "
            f"of learning loops {', '.join(str(n) for n in covers)}"
        )
        played = _play(loop, "end", f"end-{number}", _in_effect(runner, loop.start), covers)
        runner.append(played)
        runner.progress(f"learning loop {number}, the end check: {played.text}")
        mine.append(played)
    while mine[-1].broken and mine[-1].covers:
        last = mine[-1]
        newest = last.covers[-1]
        reason = ""
        if asks:
            answers = _after_check_moves(loop)
            place = sum(1 for c in mine if c.broken and c.covers) - 1
            answer = answers[place] if place < len(answers) else None
            if answer is None and ask is not None and not any(m.fallback for m in answers):
                answer = ask(last)
            if answer is not None and answer.tool == "keep":
                runner.progress(
                    f"learning loop {number}: the lab agent keeps the adoptions in effect "
                    f"after the broken check: {answer.reason}"
                )
                break
            if answer is not None and not answer.fallback:
                reason = answer.reason
        runner.progress(
            f"learning loop {number}: the adoption of learning loop {newest} is withdrawn, and "
            "the broken visits' journeys are played again without it"
        )
        played = _play(
            loop, "repeat", f"end-{number}-without{newest}", start_config(loop, newest),
            last.covers[:-1], only=_scenarios_of(last.broken), withdrawn=newest,
        )  # fmt: skip
        if reason:
            played = played.model_copy(update={"reason": reason})
        runner.append(played)
        runner.progress(f"learning loop {number}, without learning loop {newest}: {played.text}")
        mine.append(played)
    return tuple(mine)


def reverted_words(checks: Sequence[CheckPlayed]) -> str:
    """B162.16: "adopted, then reverted: broke <visit>" for the loops a check withdrew."""
    loops = [n for c in checks for n in c.reverted]
    first = next((c for c in checks if c.broken), None)
    if not loops or first is None:
        return ""
    named = ", ".join(str(n) for n in sorted(loops))
    return f"learning loops {named} adopted, then reverted: broke {_broken_words(first.broken)}"


def track_reverted(loop: _Loop, checks: Sequence[CheckPlayed]) -> None:
    """B162.16: after a check withdrew adoptions, the tracker agent is asked once more with
    the check's result, to write a new version of the withdrawn loops' entries; what it
    wrote is recorded. A tracker that fails does not fail the loop."""
    said = reverted_words(checks)
    if not said:
        return
    reverted = sorted(n for c in checks for n in c.reverted)
    track_withdrawal(loop, said, reverted, [c.text for c in checks])


def track_withdrawal(
    loop: _Loop, said: str, reverted: Sequence[int], verdicts: Sequence[str]
) -> None:
    """B162.16, B166.21: the tracker agent asked once with a withdrawal (a check's, or the
    lab agent's revert) in words, the loops withdrawn and what was read. Asked once: not
    again when the run recorded an entry of the tracker's after its last check or revert."""
    runner = loop.runner
    log = [e.payload for e in runner.store.read()]
    last = max(i for i, p in enumerate(log) if isinstance(p, CheckPlayed))
    # Design note 166 (B166.34): control's own entries are not the tracker's answer.
    if any(
        isinstance(p, MemoryWritten) and p.entry.about.get("by") != "control"
        for p in log[last + 1 :]
    ):
        return
    results = {
        p.loop: p for p in history(loop) if isinstance(p, ResultRecorded) and p.loop in reverted
    }
    figures: dict[str, JsonValue] = {
        "check": said,
        "reverted_loops": [
            {
                "loop": n,
                "diagnosis": results[n].result.diagnosis if n in results else "",
                "change_set": (results[n].result.change_set or "") if n in results else "",
                "precedent": said,
            }
            for n in reverted
        ],
        "verdicts": list(verdicts),
    }
    answer = _agents(runner).track_loop(
        TrackQuery(
            loop=loop.number, experiment=loop.experiment, agent="", store="", record=None,
            diagnosis=None,
            result=LoopResult(diagnosis="", verdict="reverted", text=said),
            figures=figures, experiment_run=loop.experiment_run, move=loop.move,
            strategy=loop.part("tracker"),
        )
    )  # fmt: skip
    for entry in answer.entries:
        runner.append(MemoryWritten(loop=loop.number, entry=entry))
    runner.progress(
        f"learning loop {loop.number}: the tracker, asked with the check's result: "
        + (
            f"{len(answer.entries)} entries written ({tokens_of(answer):,} tokens)"
            if answer.entries
            else (answer.error or "nothing remembered")
        )
    )


__all__ = [
    "check_spec",
    "early_check",
    "end_check",
    "ledger",
    "reverted_words",
    "stacked",
    "track_reverted",
    "track_withdrawal",
]
