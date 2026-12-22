"""Design note 166, part 2: a measurement's arm without the change, read from the record.

A loop measures a change set against the agent without it: at its trial, on its held-out
tasks and on its pinned set. The arm without the change plays the loop's start configuration.
Where the environment's record holds plays of the same targets by the same configuration, at
least as many as the measurement asks, those plays stand in, the most recent first, and the
arm is not played (B166.10). Otherwise it is played (B166.11). Pure: the shell finds the
records of the same configuration (`measured_like`'s rule, B159.48) and gives them here.
"""

from collections.abc import Sequence

from .classes import SURVEY
from .events import VisitsReplayed
from .lab_types import VisitRecord, VisitTarget

Arm = tuple[tuple[VisitRecord, ...], ...]


def target_key(target: VisitTarget) -> tuple[str, ...]:
    """What makes two targets the same play for the arm without the change. A survey task is
    played alone, without hand-over notes: its agent, store and task. A visit of a process is
    replayed with the notes of the play that failed it, so it is the same only for the same
    play."""
    if target.scenario == SURVEY:
        return (target.scenario, target.agent, target.store, target.task)
    return (
        target.scenario, target.journey, str(target.visit), target.store, target.task,
        target.run, target.episode, target.agent,
    )  # fmt: skip


def recorded_arm(
    targets: Sequence[VisitTarget],
    replays: int,
    records: Sequence[VisitsReplayed],
) -> tuple[Arm, tuple[str, ...]] | None:
    """B166.10, B166.11: the arm without the change for `targets`, `replays` plays each, from
    `records`: replays whose arm without the change played the same configuration, the most
    recent first. Each target takes its first `replays` recorded plays in that order; the
    runs that hold them are named, in the order read. None unless every target has enough:
    the arm is then played whole. A record whose own arm was read from the record
    (`unchanged_from`) holds no play of its own and is not counted twice."""
    if not targets or replays < 1:
        return None
    held: dict[tuple[str, ...], list[VisitRecord]] = {}
    for record in records:
        if record.unchanged_from:
            continue
        for target, plays in zip(record.targets, record.unchanged, strict=True):
            held.setdefault(target_key(target), []).extend(plays)
    arm: list[tuple[VisitRecord, ...]] = []
    runs: dict[str, None] = {}
    for target in targets:
        found = held.get(target_key(target), [])[:replays]
        if len(found) < replays:
            return None
        arm.append(tuple(found))
        runs.update(dict.fromkeys(play.run for play in found))
    return tuple(arm), tuple(runs)
