"""An episode's conversation as the page watches it (design note 128 §3). Pure.

The followed run's log says where an episode's turns are: in its env session while it plays,
in its archive once it is graded, nowhere when it was interrupted.
"""

from dataclasses import dataclass

from habitat_core.domain import Turn, Value
from habitat_core.events import EpisodeCompleted, EpisodeGraded, EpisodeStarted, Log


class EpisodeTurns(Value):
    """The turns after `after`; `outcome` and `trajectory` once the episode is graded."""

    turns: tuple[Turn, ...]
    after: int
    ended: bool
    termination: str | None = None
    outcome: str | None = None
    trajectory: str | None = None


@dataclass(frozen=True)
class Watched:
    """What the log says about one episode."""

    started: EpisodeStarted
    completed: bool
    graded: EpisodeGraded | None


def watched(log: Log, episode_id: str) -> Watched | None:
    """The episode `episode_id` in `log`, or none: an episode that is not there, or one on the
    sealed split, which only the grader plays (notes 067 and 128)."""
    started: EpisodeStarted | None = None
    completed = False
    graded: EpisodeGraded | None = None
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as p if p.episode_id == episode_id:
                started = p
            case EpisodeCompleted() as p if p.episode_id == episode_id:
                completed = True
            case EpisodeGraded() as p if p.episode_id == episode_id:
                graded = p
            case _:
                pass
    if started is None or started.split == "test":
        return None
    return Watched(started=started, completed=completed, graded=graded)


def recorded_turns(transcript: tuple[Turn, ...], after: int, graded: EpisodeGraded) -> EpisodeTurns:
    """A graded episode's turns from its archive."""
    return EpisodeTurns(
        turns=transcript[after:],
        after=after,
        ended=True,
        termination=graded.termination,
        outcome=graded.outcome,
        trajectory=graded.trajectory,
    )
