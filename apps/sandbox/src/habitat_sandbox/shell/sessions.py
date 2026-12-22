"""Sessions on the runner's side (design note 108 §5): the registry the pool's dispatcher and the
native runner share. A backend opens a link to a fresh sandbox serving one session (a pool
worker over its socket, or a `docker run -i` container over its standard input and output);
the registry keeps whose turn it is, the session's 30-minute wall clock, and fails closed: a
link that ends or stops answering is a lost session, and its sandbox is released."""

import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from habitat_sandbox.core import Frame, SessionLostError, SessionMisuseError
from habitat_sandbox.session import LIFETIME_S, WALL_S, LinkClosedError

MARGIN_S = 5.0
CLOSE_S = 5.0


class Link(Protocol):
    def send(self, message: Mapping[str, Any]) -> None: ...

    def receive(self, timeout: float) -> dict[str, Any] | None: ...

    def close(self) -> None: ...


Opener = Callable[[str, Sequence[Mapping[str, Any]]], Link]


def _session_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class Session:
    id: str
    link: Link
    deadline: float
    lock: threading.Lock = field(default_factory=threading.Lock)
    awaiting: bool = False


@dataclass
class SessionRegistry:
    """The `Sessions` port over a backend's links. The opener raises `SessionUnavailableError`."""

    opener: Opener
    wall_s: float = WALL_S
    margin_s: float = MARGIN_S
    lifetime_s: float = LIFETIME_S
    clock: Callable[[], float] = time.monotonic
    new_id: Callable[[], str] = _session_id
    sessions: dict[str, Session] = field(default_factory=lambda: dict[str, Session]())
    lock: threading.Lock = field(default_factory=threading.Lock)

    def open(self, plugins: Sequence[Mapping[str, Any]]) -> str:
        self.expire()
        session_id = self.new_id()
        link = self.opener(session_id, plugins)
        with self.lock:
            self.sessions[session_id] = Session(session_id, link, self.clock() + self.lifetime_s)
        return session_id

    def call(self, session_id: str, request: Mapping[str, Any]) -> Frame:
        session = self._get(session_id)
        with session.lock:
            if session.awaiting:
                raise SessionMisuseError("the session waits for the broker's answer to its request")
            return self._exchange(session, {"op": "call", **request})

    def answer(self, session_id: str, result: Mapping[str, Any]) -> Frame:
        session = self._get(session_id)
        with session.lock:
            if not session.awaiting:
                raise SessionMisuseError("the session asked the broker nothing")
            return self._exchange(session, {"op": "answer", "result": dict(result)})

    def close(self, session_id: str) -> None:
        with self.lock:
            session = self.sessions.pop(session_id, None)
        if session is None:
            raise SessionLostError(f"no session {session_id}")
        with session.lock:
            try:
                session.link.send({"op": "close"})
                session.link.receive(CLOSE_S)
            except LinkClosedError:
                pass
            finally:
                session.link.close()

    def expire(self) -> None:
        """Release every session past its wall clock (its sandbox ends it too)."""
        now = self.clock()
        with self.lock:
            expired = [s for s in self.sessions.values() if s.deadline <= now]
            for session in expired:
                del self.sessions[session.id]
        for session in expired:
            session.link.close()

    def _get(self, session_id: str) -> Session:
        self.expire()
        with self.lock:
            session = self.sessions.get(session_id)
        if session is None:
            raise SessionLostError(
                f"no session {session_id}: unknown, closed or past its wall clock"
            )
        return session

    def _drop(self, session: Session) -> None:
        with self.lock:
            self.sessions.pop(session.id, None)
        session.link.close()

    def _exchange(self, session: Session, frame: Mapping[str, Any]) -> Frame:
        try:
            session.link.send(frame)
            found = session.link.receive(self.wall_s + self.margin_s)
        except LinkClosedError:
            found = None
        if found is None or set(found) not in ({"done"}, {"broker"}):
            self._drop(session)
            raise SessionLostError(f"the sandbox of session {session.id} stopped answering")
        session.awaiting = "broker" in found
        return found
