"""The page's read of an episode's conversation while it runs (design note 128 §3).

While the episode plays, its turns are the env session's, asked with a short wait so a new
turn reaches the page as soon as it is played; once it is graded, its archive's. The page is
never in the experiment's path: it reads what the env already holds and what the experiment
has written.
"""

from collections.abc import Callable

import httpx
from habitat_core.events import Log

from habitat_control.core.watch import EpisodeTurns, recorded_turns, watched
from habitat_control.ports import ArchiveStore
from habitat_control.shell.visits import Refused

# How long the env holds a request for a new turn before answering with none.
WAIT_SECONDS = 5.0


class EpisodeWatch:
    """`env_url` is the env service's; none in a replay, where only archives are served.
    `running` says whether the followed run's writer is alive (note 128 §2)."""

    def __init__(
        self,
        log: Callable[[], Log],
        trajectories: ArchiveStore | None,
        running: Callable[[], bool],
        env_url: str | None,
        *,
        wait: float = WAIT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._log = log
        self._trajectories = trajectories
        self._running = running
        self._env_url = env_url
        self._wait = wait
        self._transport = transport

    async def turns(self, episode_id: str, after: int) -> EpisodeTurns | Refused:
        found = watched(self._log(), episode_id)
        if found is None:
            return Refused(detail=f"no episode {episode_id} in the run on screen", status=404)
        if found.graded is not None:
            archive = (
                self._trajectories.read(found.graded.trajectory)
                if self._trajectories is not None
                else None
            )
            transcript = archive.record.transcript if archive is not None else ()
            return recorded_turns(transcript, after, found.graded)
        if found.completed or not self._running():
            # Completed without a grade, or left open by a run that stopped: interrupted.
            return EpisodeTurns(turns=(), after=after, ended=True)
        session = found.started.session
        if session is None or self._env_url is None:
            return EpisodeTurns(turns=(), after=after, ended=False)
        return await self._session_turns(session, after)

    async def _session_turns(self, session: str, after: int) -> EpisodeTurns:
        url = f"{self._env_url}/sessions/{session}/turns"
        try:
            async with httpx.AsyncClient(
                timeout=self._wait + 10, transport=self._transport
            ) as client:
                response = await client.get(url, params={"after": after, "wait": self._wait})
        except httpx.HTTPError:
            return EpisodeTurns(turns=(), after=after, ended=False)
        if response.status_code != 200:
            # The session closed between the log's read and this one: the grade follows.
            return EpisodeTurns(turns=(), after=after, ended=False)
        body = response.json()
        return EpisodeTurns(
            turns=body.get("turns", []),
            after=after,
            ended=bool(body.get("ended")),
            termination=body.get("termination"),
        )
