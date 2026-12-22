"""Design note 173, experiment C: the shell that registers, plays and reads the five arms of
one change (`habitat_core.mechanism`). One learning loop's run, resumed after what it
recorded: a round recorded is never played again, and a round cut short keeps the replays it
graded (note 159 §8)."""

# pyright: reportPrivateUsage=false

import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from habitat_core.classes import class_targets, replay_key
from habitat_core.events import (
    EpisodeCompleted,
    LabStopped,
    MechanismPlayed,
    MechanismPriced,
    MechanismRead,
    MechanismRegistered,
    SurveyRecorded,
)
from habitat_core.lab_types import VisitRecord
from habitat_core.mechanism import (
    ARMS,
    AT_THE_CAP,
    Arm,
    MechanismTarget,
    arm_problem,
    arms_of,
    chosen,
    expected,
    in_flight,
    missing,
    pilot_of,
    priced,
    reading,
    stale,
    stop_minutes,
)

from habitat_control.shell.lab_scenarios import _scenarios

if TYPE_CHECKING:
    from habitat_control.shell.lab import LabRunner, Plan
    from habitat_control.shell.lab_scenarios import StartRecord


@runtime_checkable
class ReadsHandoffs(Protocol):
    """An executor that can tell whether a recorded visit handed the customer over (the stack
    reads the visit's archive); the synthetic world cannot, and then a pass is a handoff only
    by its hand-overs."""

    def transferred(self, visit: VisitRecord) -> bool: ...


def _of[T](runner: "LabRunner", kind: type[T]) -> list[T]:
    return [e.payload for e in runner.store.read() if isinstance(e.payload, kind)]


def _ended(runner: "LabRunner", text: str) -> None:
    runner.append(
        LabStopped(
            layer=None, reason="done", step=len(runner.state().steps), text=text,
            spend=runner.spent(runner.state()),
        )
    )  # fmt: skip
    runner.progress(f"experiment C: {text}")


def _survey(runner: "LabRunner", source: str, agent: str) -> tuple[VisitRecord, ...]:
    found = [
        e.payload for e in _scenarios(runner).log_of(source)
        if isinstance(e.payload, SurveyRecorded) and e.payload.agent == agent
    ]  # fmt: skip
    return found[-1].visits if found else ()


def _register(
    runner: "LabRunner", plan: "Plan", start: "StartRecord"
) -> MechanismRegistered | None:
    """B173.10 to B173.15: the design before any play, or the end that says why there is
    none."""
    spec = runner.spec.mechanism
    assert spec is not None
    agent = spec.agent
    store = plan.stores.get(agent)
    if store is None:
        _ended(runner, f"refused: {agent} serves no store of the environment")
        return None
    problem = arm_problem(start.config, agent, spec.context, spec.harness)
    if problem is not None:
        _ended(runner, f"refused: {problem}")
        return None
    visits = _survey(runner, spec.source, agent)
    if not visits:
        _ended(runner, f"refused: {spec.source} holds no survey of {agent}")
        return None
    executor = _scenarios(runner)
    parts = executor.partitions(agent, store)
    handoffs = executor if isinstance(executor, ReadsHandoffs) else None
    transferred = frozenset(
        v.task
        for v in visits
        if v.outcome == "pass" and handoffs is not None and handoffs.transferred(v)
    )
    targets = chosen(visits, class_targets(visits), parts, transferred, spec.per_family)
    if not targets:
        _ended(runner, f"refused: no task of {agent}'s survey is a learning task")
        return None
    pilot = pilot_of(targets, spec.pilot)
    gaps = missing(targets)
    stages = expected(spec, len(targets), len(pilot), spec.minutes_per_play, spec.replicates)
    families = ", ".join(
        f"{f} {sum(t.family == f for t in targets)}"
        for f in dict.fromkeys(t.family for t in targets)
    )
    text = (
        f"{agent} at {store}: {len(targets)} learning tasks ({families}), {len(ARMS)} arms, a "
        f"pilot of {len(pilot)} tasks; expected "
        + ", ".join(f"{s.stage} {s.minutes:g} min" for s in stages)
        + (f"; no learning task holds {', '.join(gaps)}" if gaps else "")
    )
    found = MechanismRegistered(
        agent=agent, store=store, spec=spec, arms=arms_of(start.config, agent, spec.context,
        spec.harness), targets=targets, pilot=tuple(t.target.task for t in pilot), missing=gaps,
        expected=stages, text=text,
    )  # fmt: skip
    runner.append(found)
    runner.progress(f"experiment C registered: {text}")
    return found


def _in_flight(runner: "LabRunner", work: str) -> float | None:
    """B173.22: the seconds the plays of `work` were in flight, read from their episodes'
    completions in the run's log (every attempt's); none when the log holds no episode of it
    (the synthetic world plays none)."""
    intervals = [
        (e.at.timestamp() - p.seconds, e.at.timestamp())
        for e in runner.store.read()
        if isinstance(p := e.payload, EpisodeCompleted)
        and p.episode_id is not None and p.seconds is not None
        and replay_key(p.episode_id, work) is not None
    ]  # fmt: skip
    return in_flight(intervals) if intervals else None


def _seconds(runner: "LabRunner", played: MechanismPlayed) -> float:
    """A round's seconds: its plays' time in flight, else what the attempt that recorded it
    measured."""
    found = _in_flight(runner, f"mechanism-r{played.round}")
    return played.seconds if found is None else found


def _play(
    runner: "LabRunner",
    registered: MechanismRegistered,
    round_: int,
    replicate: int,
    targets: Sequence[MechanismTarget],
) -> MechanismPlayed:
    began = time.monotonic()
    played = _scenarios(runner).replay_visits(
        [a.config for a in registered.arms], [t.target for t in targets], 1,
        f"mechanism-r{round_}", first=replicate,
    )  # fmt: skip
    found = MechanismPlayed(
        round=round_, replicate=replicate, tasks=tuple(t.target.task for t in targets),
        arms=tuple(a.arm for a in registered.arms),
        visits=tuple(tuple(per[0] for per in arm) for arm in played),
        seconds=round(
            _in_flight(runner, f"mechanism-r{round_}") or time.monotonic() - began, 3
        ),
    )  # fmt: skip
    runner.append(found)
    passed = ", ".join(
        f"{arm} {sum(v.outcome == 'pass' for v in visits)}/{len(visits)}"
        for arm, visits in zip(found.arms, found.visits, strict=True)
    )
    runner.progress(f"experiment C, round {round_} (replicate {replicate}): {passed}")
    return found


def plays_of(rounds: Sequence[MechanismPlayed]) -> dict[Arm, dict[tuple[str, int], VisitRecord]]:
    found: dict[Arm, dict[tuple[str, int], VisitRecord]] = {a: {} for a in ARMS}
    for r in rounds:
        for arm, visits in zip(r.arms, r.visits, strict=True):
            for task, visit in zip(r.tasks, visits, strict=True):
                found[arm][task, r.replicate] = visit
    return found


def run_mechanism(runner: "LabRunner", plan: "Plan", start: "StartRecord") -> None:
    """B173.14 to B173.20: register, play the pilot, price the cap, then play a round a
    replicate and read after each until the reading ends C."""
    registered = next(iter(_of(runner, MechanismRegistered)), None) or _register(
        runner, plan, start
    )
    if registered is None:
        return
    rounds = {r.round: r for r in _of(runner, MechanismPlayed)}
    pilot = [t for t in registered.targets if t.target.task in registered.pilot]
    if 0 not in rounds:
        rounds[0] = _play(runner, registered, 0, 1, pilot)
    # B173.22: the last price is in force; one its pilot's plays' times contradict is made
    # again from them.
    found = next(reversed(_of(runner, MechanismPriced)), None)
    minutes = _seconds(runner, rounds[0]) / 60
    if found is None or stale(found.priced, minutes):
        said = "priced" if found is None else "priced again from its pilot's plays' times"
        cost = priced(registered.spec, len(registered.targets), len(pilot) * len(ARMS), minutes)
        found = MechanismPriced(priced=cost, stop_minutes=round(stop_minutes(cost.expected), 1))
        runner.append(found)
        runner.progress(
            f"experiment C {said}: {cost.text}; it stops with no verdict past "
            f"{found.stop_minutes:g} minutes"
        )
    cap = found.priced.cap
    if cap == 0:
        _ended(runner, "the budget holds no main round once the check is reserved")
        return
    rest = [t for t in registered.targets if t.target.task not in registered.pilot]
    read: Mapping[int, MechanismRead] = {
        r.reading.round: r for r in _of(runner, MechanismRead)
    }  # fmt: skip
    for number in range(1, cap + 1):
        if number not in rounds:
            targets = rest if number == 1 else list(registered.targets)
            if targets:
                rounds[number] = _play(runner, registered, number, number, targets)
        if number in read:
            last = read[number]
        else:
            minutes = sum(_seconds(runner, r) for r in rounds.values()) / 60
            last = MechanismRead(
                reading=reading(
                    plays_of(list(rounds.values())), registered.targets, number, cap=cap,
                    minutes=minutes, stop_at=found.stop_minutes,
                ),
                minutes=round(minutes, 1),
            )  # fmt: skip
            runner.append(last)
            runner.progress(f"experiment C: {last.reading.text}")
            runner.progress(f"experiment C: {last.reading.handoff}")
        if last.reading.ending is not None:
            _ended(runner, last.reading.ending)
            return
    _ended(runner, AT_THE_CAP)
