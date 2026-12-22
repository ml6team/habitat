"""Graded episodes as a projection of the event log (design note 016). Pure."""

from collections.abc import Mapping

from habitat_core.domain import Check
from habitat_core.episode_starts import EpisodeKey, episode_key, starts_of
from habitat_core.episodes import Outcome
from habitat_core.events import Envelope, EpisodeCompleted, EpisodeGraded, EpisodeStarted, Log
from pydantic import BaseModel, ConfigDict, Field


class EpisodeRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    seq: int
    episode_id: str
    agent: str
    department: str
    task_id: str
    split: str
    outcome: Outcome
    basis: tuple[str, ...]
    checks: tuple[Check, ...]
    termination: str
    governed: bool
    trajectory: str
    context: str | None = None
    environment: str | None = None
    # Added in Phase 4 (design notes 031 and 034): the case on the floor, and its visitor.
    case: str | None = None
    visit: str | None = None
    # Added in Phase 5 (design note 040): the harness profile the agent ran with.
    harness: str | None = None
    # Design note 135: a team episode's seats in order, from its completion.
    seats: tuple[str, ...] = Field(default_factory=tuple[str, ...])


def grade_starts(log: Log) -> Mapping[int, Envelope]:
    """The start of every graded episode, by the grade's seq: its own start, paired by id as
    the log's check pairs it (note 085), else the last start of its agent, department and case
    or task, as before."""
    paired = starts_of(log)
    last: dict[EpisodeKey, Envelope] = {}
    found: dict[int, Envelope] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as s:
                last[episode_key(s.agent, s.department, s.task_id, s.case)] = envelope
            case EpisodeGraded() as g:
                start = paired.get(envelope.seq) or last.get(
                    episode_key(g.agent, g.department, g.task_id, g.case)
                )
                if start is not None:
                    found[envelope.seq] = start
            case _:
                pass
    return found


def episodes(log: Log) -> tuple[EpisodeRow, ...]:
    """Every graded episode in log order, with the split and context from its start."""
    starts = grade_starts(log)
    seated = {
        e.payload.episode_id: e.payload.seats
        for e in log
        if isinstance(e.payload, EpisodeCompleted) and e.payload.episode_id and e.payload.seats
    }
    rows: list[EpisodeRow] = []
    for envelope in log:
        match envelope.payload:
            case EpisodeGraded() as g:
                found = starts.get(envelope.seq)
                start = found.payload if found is not None else None
                begun = start if isinstance(start, EpisodeStarted) else None
                rows.append(
                    EpisodeRow(
                        seq=envelope.seq,
                        episode_id=g.episode_id,
                        agent=g.agent,
                        department=g.department,
                        task_id=g.task_id,
                        split=begun.split if begun is not None else "unknown",
                        outcome=g.outcome,
                        basis=g.basis,
                        checks=g.checks,
                        termination=g.termination,
                        governed=g.governed,
                        trajectory=g.trajectory,
                        context=begun.context if begun is not None else None,
                        environment=begun.environment if begun is not None else None,
                        case=g.case,
                        visit=begun.visit if begun is not None else None,
                        harness=begun.harness if begun is not None else None,
                        seats=seated.get(g.episode_id, ()),
                    )
                )
            case _:
                pass
    return tuple(rows)
