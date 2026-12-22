"""Trajectory rows for the Trajectories view (design note 039). Pure.

A row is a graded episode's facts (`EpisodeRow`, unchanged) with what the view filters and
traces by: the configuration its start recorded, one artefact per layer; its start and grade
times from the log; its usage; and who played the customer. Archives are passed in, so a
missing one leaves the log's facts (B039.4).
"""

from collections.abc import Mapping
from typing import Literal

from habitat_core.episode_starts import starts_of
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import EpisodeCompleted, EpisodeGraded, EpisodeStarted, Log
from habitat_core.floor_types import UsageTotals
from habitat_core.history import LAYER_ORDER
from pydantic import AwareDatetime, BaseModel, ConfigDict

from habitat_control.core.episodes import EpisodeRow, episodes, grade_starts

Counterpart = Literal["simulator", "human", "replay", "none", "unknown"]


class TrajectoryRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    episode: EpisodeRow
    # Layer to artefact id: every layer field the episode's start carries.
    configuration: dict[str, str]
    started_at: AwareDatetime | None
    graded_at: AwareDatetime
    seconds: float | None
    usage: UsageTotals | None
    counterpart: Counterpart
    harness: str | None
    archived: bool


class TrajectoriesPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    trajectories: tuple[TrajectoryRow, ...]


def configuration_of(start: EpisodeStarted) -> dict[str, str]:
    """Read generically, so layers later phases add to the start appear without a change."""
    recorded = start.model_dump(mode="json", exclude_none=True)
    return {layer: str(recorded[layer]) for layer in LAYER_ORDER if layer in recorded}


def summed(archive: EpisodeArchive | None) -> UsageTotals | None:
    if archive is None or archive.summary is None or not archive.summary.usage:
        return None
    return UsageTotals(
        calls=sum(u.calls for u in archive.summary.usage),
        input_tokens=sum(u.input_tokens for u in archive.summary.usage),
        cached_input_tokens=sum(u.cached_input_tokens for u in archive.summary.usage),
        output_tokens=sum(u.output_tokens for u in archive.summary.usage),
    )


Key = tuple[str, str, str]


def trajectory_rows(
    log: Log, archives: Mapping[str, EpisodeArchive | None]
) -> tuple[TrajectoryRow, ...]:
    """`archives` maps trajectory digests to their archive, or none when it is missing."""
    starts = grade_starts(log)
    paired = starts_of(log)
    graded: dict[str, tuple[EpisodeStarted | None, AwareDatetime | None, AwareDatetime]] = {}
    completed: dict[str, UsageTotals | None] = {}
    # The graded episode of each start (note 085), and of each key for starts not paired.
    graded_of_start: dict[int, str] = {}
    open_grades: dict[Key, str] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeGraded() as g:
                found = starts.get(envelope.seq)
                start = found.payload if found is not None else None
                graded[g.episode_id] = (
                    start if isinstance(start, EpisodeStarted) else None,
                    found.at if found is not None else None,
                    envelope.at,
                )
                if found is not None:
                    graded_of_start[found.seq] = g.episode_id
                open_grades[(g.agent, g.department, g.case or g.task_id)] = g.episode_id
            case EpisodeCompleted() as c:
                key = (c.agent, c.department, c.case or c.task_id)
                own = paired.get(envelope.seq)
                episode_id = (
                    graded_of_start.pop(own.seq, None) if own is not None else None
                ) or open_grades.get(key)
                if episode_id is not None:
                    completed[episode_id] = c.usage
                    if open_grades.get(key) == episode_id:
                        del open_grades[key]
            case _:
                pass
    rows: list[TrajectoryRow] = []
    for row in episodes(log):
        start, started_at, graded_at = graded[row.episode_id]
        archive = archives.get(row.trajectory)
        counterpart: Counterpart = (
            "human"
            if row.visit is not None
            else (archive.record.counterpart if archive is not None else "unknown")
        )
        rows.append(
            TrajectoryRow(
                episode=row,
                configuration=configuration_of(start) if start else {},
                started_at=started_at,
                graded_at=graded_at,
                seconds=(graded_at - started_at).total_seconds() if started_at else None,
                usage=completed.get(row.episode_id) or summed(archive),
                counterpart=counterpart,
                harness=archive.summary.harness if archive and archive.summary else None,
                archived=archive is not None,
            )
        )
    return tuple(rows)
