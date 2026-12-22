"""The visit desk the live server's routes talk to (design note 034).

The live floor implements it; replay has none, so its API has no visit routes (B034.1).
"""

from typing import Literal, Protocol

from habitat_core.domain import Value

from habitat_control.core.visits import (
    VisitCards,
    VisitOpened,
    VisitRequest,
    VisitStatus,
    VisitTurns,
)


class Refused(Value):
    """A refusal with the HTTP status it maps to."""

    detail: str
    status: Literal[400, 403, 404, 409, 422, 429] = 409


class VisitDesk(Protocol):
    async def cards(self, department: str) -> VisitCards | Refused: ...
    async def open(self, request: VisitRequest) -> VisitOpened | Refused: ...
    async def status(self, visit: str) -> VisitStatus | Refused: ...
    async def turns(self, visit: str, token: str | None, after: int) -> VisitTurns | Refused: ...
    async def say(self, visit: str, token: str | None, content: str) -> VisitTurns | Refused: ...
    async def end(self, visit: str, token: str | None) -> VisitStatus | Refused: ...
