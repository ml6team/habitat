"""The lab agent's sessions: what each open run proposed (design note 160 §5 and "How stage C
is built", B160.50, B160.56, B160.58, B160.64).

A session is the `lab` server's state for one run of the lab agent: the ask, the proposals
the run had refused and the one that was accepted. `Sessions` keeps the open ones in memory
by id, 128 random bits, from when the ask starts its agent until that run ends. Nothing of a
session is written to disk, and an id that is closed names nothing.

A call proposes and makes nothing: it reads the session's ask, checks the proposal with the
pure functions of `core.lab_agent`, and changes the session alone. No tool here calls a
service, writes an event, or knows of control; control makes the move the run's answer holds,
after checking it again.

The tools are reached in two ways, which call the same function: by the session's id, as the
MCP server does (`shell.lab_server`), and bound to the id in this process for an ask with no
`lab` server (`shell.lab_agent`).
"""

import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from habitat_core.harness_asks import LabAsk
from pydantic import JsonValue

from habitat_learn.core.lab_agent import STATE, TOOLS, Proposals, proposed, state_of

ID_BYTES: Final = 16


class SessionRefusedError(Exception):
    """A call the lab server refuses outright: its session is not open, or it names no tool
    of the server. A proposal that is refused is an answer, not this."""


@dataclass
class OpenSession:
    """One open session: its ask, and what its run proposed so far."""

    ask: LabAsk
    held: Proposals


class Sessions:
    """The sessions that are open, by id, in this process's memory."""

    def __init__(self) -> None:
        self._open: dict[str, OpenSession] = {}
        self._lock = threading.Lock()

    def open(self, ask: LabAsk) -> str:
        """Opens a session for one run and answers its id (B160.64)."""
        session_id = secrets.token_hex(ID_BYTES)
        with self._lock:
            self._open[session_id] = OpenSession(ask=ask, held=Proposals())
        return session_id

    def close(self, session_id: str) -> Proposals:
        """Closes a session and answers what its run proposed; nothing for one not open."""
        with self._lock:
            found = self._open.pop(session_id, None)
        return found.held if found is not None else Proposals()

    def open_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._open)

    def call(
        self, session_id: object, tool: str, arguments: Mapping[str, Any]
    ) -> dict[str, JsonValue]:
        """One tool of the session `session_id` names. B160.50: a session that is not open is
        refused, and so is a call that names none, or a tool the server has not; the refusal
        never repeats the id it was given. A move's tool answers {"answer": "accepted: ..."}
        or {"answer": "refused: <reason>"}; `state` answers the session's state."""
        if tool not in TOOLS:
            raise SessionRefusedError(
                f"the lab server has no tool {tool!r}: its tools are {', '.join(TOOLS)}"
            )
        if not isinstance(session_id, str) or not session_id:
            raise SessionRefusedError(f"the call of {tool} names no session")
        with self._lock:
            found = self._open.get(session_id)
            if found is None:
                raise SessionRefusedError(
                    f"the session this call of {tool} names is not open: a session is "
                    "closed when its agent's run ends"
                )
            if tool == STATE:
                if arguments:
                    raise SessionRefusedError(f"{STATE} takes no argument beside its session")
                return state_of(found.held, found.ask)
            found.held, answer = proposed(found.held, tool, arguments, found.ask)
        return {"answer": answer}


# The service's own: the lab agent's runs open their sessions here and its server reads them.
SESSIONS: Final = Sessions()
