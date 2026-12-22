"""Where plugin hooks run: the `PluginHost` port and its adapter for the sandbox runner
(design note 051), and the `SandboxSessions` port and its adapter for version 2 plugins'
sessions (design note 108 §5).

The rollout never executes plugin code: it holds model keys. For a version 1 plugin it posts
one hook call at a time to the runner's `POST /call/plugin`, which starts a fresh gVisor
container for it, and reads back the hook's answer as data. For version 2 it opens one session
per episode (`POST /sessions`), sends each hook call to it, answers the broker requests a hook
makes until the hook is done, and closes it. A sandbox that is busy, unreachable or loses the
session raises `SandboxUnavailableError`: the infrastructure's failure, never the plugin's (note
108 §6). Tests pass in-memory fakes.
"""

import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Protocol, cast

import httpx
from habitat_core.domain import Value
from habitat_core.episodes import TRANSPORT_ERRORS
from habitat_core.plugins import Plugin
from pydantic import JsonValue

SANDBOX_ENV = "HABITAT_SANDBOX_URL"
CALL_TIMEOUT = httpx.Timeout(connect=5, read=60, write=30, pool=5)
# Design note 108 §5: the pool waits up to 30 s for a free worker before it answers 503, and
# a hook call runs under a 20-second wall clock; both answer well inside this.
SESSION_TIMEOUT = httpx.Timeout(connect=5, read=60, write=30, pool=5)
JSON_BODY = {"content-type": "application/json"}
# The names `habitat_core.episodes.transient_summary` reads as the infrastructure's.
BUSY = "ServiceUnavailableError"
LOST = "RemoteProtocolError"


class PluginAnswer(Value):
    """A hook's answer as JSON values, or why there is none; and how long the call took."""

    answer: JsonValue = None
    error: str | None = None
    seconds: float = 0.0


class PluginHost(Protocol):
    async def call(self, payload: dict[str, JsonValue]) -> PluginAnswer: ...


class RunnerPlugins:
    """The sandbox runner's `POST /call/plugin`, over REST like every app-to-app call."""

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=CALL_TIMEOUT)
        self.clock = clock

    async def call(self, payload: dict[str, JsonValue]) -> PluginAnswer:
        started = self.clock()
        try:
            response = await self.client.post(
                f"{self.url}/call/plugin", content=json.dumps(payload), headers=JSON_BODY
            )
        except httpx.HTTPError as error:
            return PluginAnswer(
                error=f"the sandbox runner is unreachable: {type(error).__name__}",
                seconds=self.clock() - started,
            )
        seconds = self.clock() - started
        if response.status_code != 200:
            outcome = response.headers.get("habitat-sandbox-outcome", str(response.status_code))
            return PluginAnswer(error=f"sandbox {outcome}", seconds=seconds)
        try:
            found = cast("dict[str, JsonValue]", json.loads(response.content))
        except ValueError:
            return PluginAnswer(
                error="the sandbox answered with something not JSON", seconds=seconds
            )
        error = found.get("error")
        return PluginAnswer(
            answer=found.get("answer"),
            error=str(error) if error else None,
            seconds=seconds,
        )


def host_from_environ(environ: Mapping[str, str]) -> PluginHost | None:
    """No runner configured, no plugins: a profile naming one is refused (B051.2)."""
    url = environ.get(SANDBOX_ENV)
    return RunnerPlugins(url) if url else None


# --- Version 2: one session per episode (design note 108 §5) -------------------------------------


class SandboxUnavailableError(Exception):
    """The sandbox could not serve the session: no worker free, unreachable, the session lost,
    or an answer outside the protocol. The episode fails as infrastructure (note 108 §6); its
    text starts with a transport error's name, which `transient_summary` reads."""

    def __init__(self, name: str, message: str) -> None:
        super().__init__(f"{name}: {message}")
        self.name = name


# What the rollout answers a broker request with: `{"content", "error"}` or `{"refused"}`.
Broker = Callable[[JsonValue], Awaitable[dict[str, JsonValue]]]


class SandboxSessions(Protocol):
    async def open(self, plugins: Sequence[Plugin]) -> str: ...

    async def call(
        self, session: str, frame: dict[str, JsonValue], broker: Broker
    ) -> PluginAnswer: ...

    async def close(self, session: str) -> None: ...


def session_plugin(plugin: Plugin) -> dict[str, JsonValue]:
    """One plugin as a session is opened with it: its name, source, hooks and manifest."""
    return {
        "name": plugin.name,
        "source": plugin.source,
        "hooks": list(plugin.hooks),
        "manifest": plugin.manifest.model_dump(mode="json") if plugin.manifest else None,
    }


def _unavailable(error: httpx.HTTPError) -> SandboxUnavailableError:
    name = type(error).__name__
    return SandboxUnavailableError(
        name if name in TRANSPORT_ERRORS else BUSY, f"the sandbox is unreachable ({name})"
    )


def _refused(response: httpx.Response, doing: str) -> SandboxUnavailableError:
    if response.status_code == 410:
        return SandboxUnavailableError(LOST, f"the sandbox lost the session while {doing}")
    if response.status_code == 503:
        return SandboxUnavailableError(BUSY, f"the sandbox has no worker free while {doing}")
    return SandboxUnavailableError(
        BUSY, f"the sandbox answered {response.status_code} while {doing}"
    )


def _frame(response: httpx.Response, doing: str) -> dict[str, JsonValue]:
    try:
        found: object = json.loads(response.content)
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise SandboxUnavailableError(
            LOST, f"the sandbox answered something not a frame while {doing}"
        )
    return cast("dict[str, JsonValue]", found)


class RunnerSessions:
    """The sandbox runner's `/sessions` API, over REST like every app-to-app call."""

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=SESSION_TIMEOUT)
        self.clock = clock

    async def _post(self, path: str, body: Mapping[str, JsonValue]) -> httpx.Response:
        try:
            # The runner reads a body as JSON only when it says so (FastAPI's strict content
            # type): without the header every session was refused with 422 (20 Nov 2026).
            return await self.client.post(
                f"{self.url}{path}", content=json.dumps(body), headers=JSON_BODY
            )
        except httpx.HTTPError as error:
            raise _unavailable(error) from error

    async def open(self, plugins: Sequence[Plugin]) -> str:
        response = await self._post("/sessions", {"plugins": [session_plugin(p) for p in plugins]})
        if response.status_code != 201:
            raise _refused(response, "opening a session")
        session = _frame(response, "opening a session").get("session")
        if not isinstance(session, str) or not session:
            raise SandboxUnavailableError(LOST, "the sandbox opened a session without an id")
        return session

    async def call(self, session: str, frame: dict[str, JsonValue], broker: Broker) -> PluginAnswer:
        """One hook call: each broker request the hook makes is answered through `broker`,
        until the hook is done."""
        started = self.clock()
        doing = f"calling {frame.get('hook')}"
        response = await self._post(f"/sessions/{session}/call", frame)
        while True:
            if response.status_code != 200:
                raise _refused(response, doing)
            found = _frame(response, doing)
            done = found.get("done")
            if isinstance(done, dict):
                return _answer(done, self.clock() - started)
            if "broker" not in found:
                raise SandboxUnavailableError(
                    LOST, f"the sandbox answered an unknown frame while {doing}"
                )
            result = await broker(found["broker"])
            response = await self._post(f"/sessions/{session}/answer", {"result": result})

    async def close(self, session: str) -> None:
        """Best effort: a session that is gone or unreachable at the end is the sandbox's to
        reclaim; the episode is over."""
        try:
            await self.client.delete(f"{self.url}/sessions/{session}")
        except httpx.HTTPError:
            return


def _answer(done: Mapping[str, JsonValue], waited: float) -> PluginAnswer:
    """A hook's answer from its `done` frame; its seconds are the hook's own when given."""
    error = done.get("error")
    seconds = done.get("seconds")
    return PluginAnswer(
        answer=done.get("answer"),
        error=str(error) if error else None,
        seconds=(
            float(seconds)
            if isinstance(seconds, int | float) and not isinstance(seconds, bool) and seconds >= 0
            else waited
        ),
    )


def sessions_from_environ(environ: Mapping[str, str]) -> SandboxSessions | None:
    """No runner configured, no sessions: a profile naming a version 2 plugin is refused."""
    url = environ.get(SANDBOX_ENV)
    return RunnerSessions(url) if url else None
