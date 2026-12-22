"""The sessions port (design note 108 §5, §6): one warm sandbox per episode, its outcomes as
errors the runner's API maps to status codes. Pure."""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

Frame = dict[str, Any]


class SessionUnavailableError(Exception):
    """No sandbox could take the session in time, or the runner has none: 503. The caller fails
    the episode as infrastructure."""


class SessionLostError(Exception):
    """The session is unknown, closed, past its wall clock, or its sandbox stopped answering:
    410. The caller fails the episode as infrastructure."""


class SessionMisuseError(Exception):
    """A request out of turn: a call while a broker answer is due, or an answer nobody asked
    for: 409."""


class Sessions(Protocol):
    def open(self, plugins: Sequence[Mapping[str, Any]]) -> str:
        """A new session over these plugins; its id."""
        ...

    def call(self, session_id: str, request: Mapping[str, Any]) -> Frame:
        """One hook call: `{"done": ...}` or the first `{"broker": ...}` request."""
        ...

    def answer(self, session_id: str, result: Mapping[str, Any]) -> Frame:
        """The broker's answer to the pending request: the next request or `{"done": ...}`."""
        ...

    def close(self, session_id: str) -> None:
        """End the session; its sandbox is gone afterwards."""
        ...
