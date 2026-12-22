"""The round record on disk (design note 072): `<run>/rounds/<round>/record.jsonl`, one line per
episode the round's job API ran, appended as each episode ends. A new attempt of the round
loads it and replays from it; the episodes this attempt runs are appended and count as
replayed, so the learner's own repeats run again.
"""

import json
import os
import threading
from pathlib import Path

from habitat_core.learning import JobRequest, JobResult

from habitat_control.core.environment import JobEntry
from habitat_control.core.round_record import (
    RecordedEpisode,
    RecordedJob,
    episode_key,
    replay_index,
)
from habitat_control.ports import ArchiveStore
from habitat_control.shell.store import StoreError

RECORD = "record.jsonl"


class RoundRecord:
    def __init__(self, path: Path, trajectories: ArchiveStore) -> None:
        self.path = path
        self.trajectories = trajectories
        self._lock = threading.Lock()
        self._episodes = list(_load(path))
        self._earlier = len(self._episodes)
        self._replayed: set[int] = set()

    def episodes(self) -> tuple[RecordedEpisode, ...]:
        with self._lock:
            return tuple(self._episodes)

    def replay(self, request: JobRequest) -> tuple[RecordedJob, JobResult] | None:
        """The recorded answer to this request, consumed, or None to run it (B072.6)."""
        key = episode_key(request)
        with self._lock:
            found = replay_index(self._episodes, frozenset(self._replayed), key)
            if found is None:
                return None
            episode = self._episodes[found]
            try:
                archive = self.trajectories.read(episode.trajectory)
            except StoreError:
                archive = None
            if archive is None:
                return None
            self._replayed.add(found)
        result = JobResult.model_validate({**episode.result, "archive": archive})
        return episode.job, result

    def append(
        self,
        request: JobRequest,
        job: RecordedJob,
        entry: JobEntry,
        result: JobResult,
        trajectory: str,
    ) -> None:
        episode = RecordedEpisode(
            key=episode_key(request),
            job=job,
            entry=entry,
            result=result.model_dump(mode="json", exclude={"archive"}),
            trajectory=trajectory,
        )
        line = episode.model_dump_json() + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
            self._replayed.add(len(self._episodes))
            self._episodes.append(episode)

    def unreplayed(self) -> int:
        """Episodes an earlier attempt ran that this attempt's learner did not ask for again:
        spent, and counted in the round's evaluations, but run again or lost to the restart."""
        with self._lock:
            return sum(1 for i in range(self._earlier) if i not in self._replayed)


def _load(path: Path) -> list[RecordedEpisode]:
    if not path.is_file():
        return []
    found: list[RecordedEpisode] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            found.append(RecordedEpisode.model_validate(json.loads(line)))
        except ValueError:
            # A line cut off by a crash mid-write: everything after it is unreliable.
            break
    return found
