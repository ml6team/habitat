"""Design note 165: the arm without the change of a loop's replays, played ahead.

A loop measures a change set against the agent without it, at its trial and at the gate. The
arm without the change plays the loop's start configuration, which is known when the
diagnosis is chosen. `play_ahead` starts that arm's replays in the background, once; and
`replay_pair` is how a measurement replays a pair: it plays the changed arm alone and reads
the other from the replays played ahead when there are such, and plays both arms otherwise,
as before the note.

A replay played ahead is found by its configuration: it serves a measurement whose targets
it all played, at least as many times a side. A replay's seed is its number, as in any replay
(note 156 §3), so the first replays of a target played ahead pair with the changed arm's as a
replay of both arms would have paired them.
"""

import threading
from collections.abc import Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Protocol

from habitat_core.classes import candidate_digest
from habitat_core.lab_types import LabConfig, VisitRecord, VisitTarget

Arm = tuple[tuple[VisitRecord, ...], ...]


class Replays(Protocol):
    def replay_visits(
        self, configs: Sequence[LabConfig], targets: Sequence[VisitTarget], replays: int, work: str
    ) -> tuple[Arm, ...]: ...


@dataclass(frozen=True)
class Playing:
    """One replay started ahead: the configuration it plays (its digest), its targets, its
    replays a side, and its arm when it has played."""

    config: str
    targets: tuple[VisitTarget, ...]
    replays: int
    arm: "Future[Arm]"

    def serves(self, config: str, targets: Sequence[VisitTarget], replays: int) -> bool:
        return (
            self.config == config and self.replays >= replays and set(targets) <= set(self.targets)
        )


@dataclass
class Ahead:
    """A run's replays played ahead, in the order they were started."""

    arms: list[Playing] = field(default_factory=list[Playing])

    def serving(
        self, config: LabConfig, targets: Sequence[VisitTarget], replays: int
    ) -> Playing | None:
        digest = candidate_digest(config)
        return next((p for p in self.arms if p.serves(digest, targets, replays)), None)


def play_ahead(
    ahead: Ahead,
    executor: Replays,
    config: LabConfig,
    targets: Sequence[VisitTarget],
    replays: int,
    work: str,
) -> bool:
    """B165.1, B165.4: `config`'s replays of `targets` started in the background under
    `work`, unless a replay the run started before serves them or there is no target.
    Whether it started them. A replay that fails keeps its error for the move that reads it
    (B165.7)."""
    if not targets or ahead.serving(config, targets, replays) is not None:
        return False
    playing: Future[Arm] = Future()
    ahead.arms.append(Playing(candidate_digest(config), tuple(targets), replays, playing))

    def play() -> None:
        try:
            (arm,) = executor.replay_visits([config], targets, replays, work)
        except BaseException as error:
            playing.set_exception(error)
        else:
            playing.set_result(arm)

    # A daemon: a run that ends before its move reads the arm does not wait for it.
    threading.Thread(target=play, name=work, daemon=True).start()
    return True


def replay_pair(
    ahead: Ahead,
    executor: Replays,
    candidate: LabConfig,
    incumbent: LabConfig,
    targets: Sequence[VisitTarget],
    replays: int,
    work: str,
) -> tuple[Arm, Arm]:
    """B165.2, B165.5, B165.9: the replays of `targets` with the change and without it. When
    a replay ahead played the incumbent on every one of these targets, at least `replays`
    times, the candidate's alone are played under `work` and the others read (each target's
    first `replays`), waited for when they still play; otherwise both are played under
    `work`, as before the note."""
    played = ahead.serving(incumbent, targets, replays)
    if played is None:
        changed, unchanged = executor.replay_visits([candidate, incumbent], targets, replays, work)
        return changed, unchanged
    (changed,) = executor.replay_visits([candidate], targets, replays, work)
    by_target = dict(zip(played.targets, played.arm.result(), strict=True))
    return changed, tuple(by_target[target][:replays] for target in targets)
