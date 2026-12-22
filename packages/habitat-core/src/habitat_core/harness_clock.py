"""The clock of a loop of the harness (design note 159, "The clock of a loop").

A loop's times are read from the times of its run's events, by `loop_clock`, and from nothing
a process measured: a move's own `seconds` are what the attempt that finished it measured,
and a move an earlier attempt began would lose that attempt's time (defect D17).

- **Wall time** is from the run's first event to its last, and every second of it is in one
  stage or is stopped time.
- **A move's stage** is the time from the record of the move before it (the run's first
  event for the first move) to its own record, less what choosing it took and less stopped
  time.
- **`after_adoption`** is the end of a `run_loop` that adopted: from the gate's verdict to the
  move's record, when a run of the processes after the adoption was recorded in between.
- **`check`** (design note 162 §6) is a check of the processes: from its `CheckStarted` to
  the last `CheckPlayed` that follows it before the next move's record, taken out of the
  stage it was played in. It is the experiment run's time: in the rate's hours and in no
  loop's minutes.
- **`screen`** (design note 166, B166.13) is a change set's screen at recorded decisions: in
  the fixed order, where the screen is no move, from the record of the move before it to the
  screen's own record (`ScreenRan` of a change set), taken out of the stage it was made in;
  under the lab agent it is the stage of the move `screen`.
- **`audit`** (design note 169, B169.27) is the audit of a change set refused after a bad
  screen: from the record of the move before it to the audit's replay, taken out of the
  stage it was played in.
- **`closing`** and **`in_flight`** are what follows the last move's record: in a loop that
  recorded its end, and in one that did not.
- **Stopped time** is what `LoopContinued` records: the seconds no attempt was running. It is
  in no stage, and working time is wall time less it.

Pure: `Tick` is what the clock reads of an event, so a log and a query's rows are read by the
same function.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Final

from .domain import Value
from .events import Envelope, LoopContinued, MoveMade, ScenariosRan, ScreenRan, VisitsReplayed
from .harness_records import LAB_MOVES, MOVES

AFTER_ADOPTION: Final = "after_adoption"
CHECK: Final = "check"
CHOOSING: Final = "choosing"
CLOSING: Final = "closing"
IN_FLIGHT: Final = "in_flight"
# The stages that are no move, listed after the moves; what follows the last move is left out
# of a finding when it rounds to nothing.
_LAST: Final = (CHOOSING, CLOSING, IN_FLIGHT)
_TAIL: Final = (CLOSING, IN_FLIGHT)
# A stage's place in a loop's minutes by stage (B159.108): the fixed order with the run after
# an adoption behind `run_loop`, then the moves only the lab agent chooses, then any other
# tool a move was recorded with, then what is no move.
SCREEN: Final = "screen"
AUDIT: Final = "audit"
_ORDER: Final[tuple[str, ...]] = (
    *MOVES[: MOVES.index("trial")],
    SCREEN,
    *MOVES[MOVES.index("trial") : MOVES.index("run_loop") + 1],
    AFTER_ADOPTION,
    CHECK,
    *MOVES[MOVES.index("run_loop") + 1 :],
    # Design note 166, part 4: the move `check` is the stage `check`, named once.
    *(tool for tool in LAB_MOVES if tool not in MOVES and tool not in (SCREEN, CHECK)),
    AUDIT,
)
# The event types the clock reads beside a move's: the gate's verdict, a run of the processes
# (its purpose says whether it followed an adoption), a continuation and the loop's end.
VERDICT: Final = "LabStepped"
PROCESSES: Final = "ScenariosRan"
AFTER_PURPOSES: Final = ("after", "repeat")
MOVE: Final = "MoveMade"
CONTINUED: Final = "LoopContinued"
LOOP_END: Final = "AgentLoopFinished"
CHECK_STARTED: Final = "CheckStarted"
CHECK_PLAYED: Final = "CheckPlayed"
# Design note 166: a change set's screen, a `ScreenRan` whose tick names the tool `screen`.
SCREENED: Final = "ScreenRan"
# Design note 169 (B169.27): an audit, a `VisitsReplayed` of the purpose `audit`.
REPLAYED: Final = "VisitsReplayed"
# The events a derived row's clock is read up to (B159.110): a move, a continuation, a loop's
# end and a run's stop.
MARKS: Final = (MOVE, CONTINUED, LOOP_END, "LabStopped", CHECK_PLAYED)


class Tick(Value):
    """What the clock reads of one event: its time and type; a move's tool and what choosing
    it took; a continuation's stopped seconds; the purpose of a run of the processes."""

    at: datetime
    type: str
    tool: str | None = None
    chosen_seconds: float | None = None
    stopped_seconds: float | None = None
    purpose: str | None = None


def tick(envelope: Envelope) -> Tick:
    payload = envelope.payload
    if isinstance(payload, MoveMade):
        return Tick(
            at=envelope.at, type=payload.type, tool=payload.move.tool,
            chosen_seconds=payload.move.chosen_seconds,
        )  # fmt: skip
    if isinstance(payload, LoopContinued):
        return Tick(at=envelope.at, type=payload.type, stopped_seconds=payload.stopped_seconds)
    if isinstance(payload, ScenariosRan):
        return Tick(at=envelope.at, type=payload.type, purpose=payload.purpose)
    if isinstance(payload, ScreenRan) and payload.change_set:
        return Tick(at=envelope.at, type=payload.type, tool=SCREEN)
    if isinstance(payload, VisitsReplayed) and payload.purpose == AUDIT:
        return Tick(at=envelope.at, type=payload.type, purpose=AUDIT)
    return Tick(at=envelope.at, type=payload.type)


def ticks(log: Iterable[Envelope]) -> tuple[Tick, ...]:
    """A log as the clock reads it, in the log's order."""
    return tuple(tick(envelope) for envelope in log)


class LoopClock(Value):
    """A loop's clock: its run's first and last event, its stages in seconds in the order a
    finding lists them, and its stopped seconds. The stages and the stopped seconds sum to the
    wall time (B159.101)."""

    started: datetime
    ended: datetime
    stages: tuple[tuple[str, float], ...] = ()
    stopped_seconds: float = 0.0

    @property
    def wall_seconds(self) -> float:
        return (self.ended - self.started).total_seconds()

    @property
    def work_seconds(self) -> float:
        """Wall time less stopped time: what a rate's hours count (B159.107)."""
        return max(0.0, self.wall_seconds - self.stopped_seconds)

    @property
    def loop_seconds(self) -> float:
        """Design note 162 §6: the loop's own working time: without a check of the processes,
        which is the experiment run's."""
        return max(0.0, self.work_seconds - self.seconds(CHECK))

    def seconds(self, *stages: str) -> float:
        return sum(seconds for name, seconds in self.stages if name in stages)

    @property
    def minutes(self) -> dict[str, float]:
        """B159.108: the minutes by stage a finding lists: every move's stage, the choosing
        when a move was chosen, and what followed the last move unless it rounds to nothing."""
        found = {name: round(seconds / 60, 2) for name, seconds in self.stages}
        return {name: value for name, value in found.items() if value or name not in _TAIL}

    @property
    def words(self) -> str:
        """B159.108: "Minutes by stage: observe 39.2, ..., closing 0.4; 61.3 in all, none of
        them stopped": the wall minutes, and the stopped minutes among them."""
        said = ", ".join(f"{name} {value:g}" for name, value in self.minutes.items())
        stopped = round(self.stopped_seconds / 60, 2)
        idle = f"{stopped:g} of them stopped and not counted" if stopped else "none of them stopped"
        return (
            f"Minutes by stage: {said or 'none'}; {round(self.wall_seconds / 60, 2):g} in all, "
            f"{idle}"
        )


def _ordered(stages: dict[str, float]) -> tuple[tuple[str, float], ...]:
    first = [name for name in _ORDER if name in stages]
    other = [name for name in stages if name not in _ORDER and name not in _LAST]
    last = [name for name in _LAST if name in stages]
    return tuple((name, stages[name]) for name in (*first, *other, *last))


def loop_clock(events: Sequence[Tick]) -> LoopClock | None:
    """Design note 159, "The clock of a loop" (B159.100 to B159.106): the clock of one loop's
    run from its events in order; none for an empty log."""
    if not events:
        return None
    stages: dict[str, float] = {}
    stopped_in_all = 0.0

    def add(name: str, seconds: float) -> None:
        stages[name] = stages.get(name, 0.0) + seconds

    began = events[0].at  # where the stage being read began: the last move's record
    stopped = 0.0  # stopped seconds of the stage being read
    verdict: tuple[datetime, float] | None = None  # the gate's verdict, and `stopped` then
    after = False  # whether a run after an adoption followed the verdict
    ended = False  # whether the loop recorded its end
    mark: tuple[datetime, float] | None = None  # a check's start or last play, and `stopped`
    checked = 0.0  # the seconds of checks of the processes in the stage being read
    screen_from: tuple[datetime, float] = (began, 0.0)  # where a screen's time is read from
    screened = 0.0  # the seconds of screens of change sets in the stage being read
    audited = 0.0  # the seconds of audits in the stage being read (B169.27)

    def close(at: datetime, tool: str | None, chosen: float | None) -> None:
        """The stage from `began` to `at`: a move's (its tool) or what follows the last."""
        check = min(checked, max(0.0, (at - began).total_seconds() - stopped))
        if check:
            add(CHECK, check)
        work = max(0.0, (at - began).total_seconds() - stopped - check)
        # B166.13: a screen that is no move of its own is taken out of the stage it was in.
        screen = 0.0 if tool == SCREEN else min(screened, work)
        if screen:
            add(SCREEN, screen)
            work -= screen
        audit = min(audited, work)
        if audit:
            add(AUDIT, audit)
            work -= audit
        adopted = 0.0
        if after and verdict is not None:
            since, before = verdict
            adopted = min(work, max(0.0, (at - since).total_seconds() - (stopped - before)))
        choosing = min(chosen or 0.0, work - adopted)
        if tool is None:
            add(CLOSING if ended else IN_FLIGHT, work - adopted)
        else:
            add(tool, work - adopted - choosing)
            if chosen is not None:
                add(CHOOSING, choosing)
        if adopted:
            add(AFTER_ADOPTION, adopted)

    for event in events:
        if event.type == CONTINUED:
            # B159.103: at most the time the log holds before it in the stage.
            room = max(0.0, (event.at - began).total_seconds() - stopped)
            stopped += min(max(0.0, event.stopped_seconds or 0.0), room)
        elif event.type == VERDICT and verdict is None:
            verdict = (event.at, stopped)
        elif event.type == PROCESSES and event.purpose in AFTER_PURPOSES:
            after = verdict is not None
        elif event.type == CHECK_STARTED:
            mark = (event.at, stopped)
        elif event.type == CHECK_PLAYED and mark is not None:
            since, before = mark
            checked += max(0.0, (event.at - since).total_seconds() - (stopped - before))
            mark = (event.at, stopped)
        elif event.type == SCREENED and event.tool == SCREEN:
            since, before = screen_from
            screened += max(0.0, (event.at - since).total_seconds() - (stopped - before))
            screen_from = (event.at, stopped)
        elif event.type == REPLAYED and event.purpose == AUDIT:
            # The audit follows the move that refused its change set: from that record on.
            since, before = screen_from
            audited += max(0.0, (event.at - since).total_seconds() - (stopped - before))
            screen_from = (event.at, stopped)
        elif event.type == LOOP_END:
            ended = True
        elif event.type == MOVE:
            close(event.at, event.tool or "unknown", event.chosen_seconds)
            stopped_in_all += stopped
            began, stopped, verdict, after = event.at, 0.0, None, False
            mark, checked = None, 0.0
            screen_from, screened, audited = (event.at, 0.0), 0.0, 0.0
    last = events[-1].at
    if last > began or not stages or checked or screened or audited:
        close(last, None, None)
    stopped_in_all += stopped
    return LoopClock(
        started=events[0].at, ended=last, stages=_ordered(stages), stopped_seconds=stopped_in_all
    )


def up_to_mark(events: Sequence[Tick]) -> Sequence[Tick]:
    """B159.110: a loop's events up to its latest move, continuation, end or stop: what a
    derived row's clock reads, so an append and a rebuild read the same."""
    last = max((i for i, event in enumerate(events) if event.type in MARKS), default=-1)
    return events[: last + 1]
