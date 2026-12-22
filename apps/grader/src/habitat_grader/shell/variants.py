"""Is a variant solvable? The grader plays gold through it (design note 027).

The grader opens a session on the variant in the env runtime, plays the task's gold calls
(agent calls over MCP, customer calls through the human seat), retries a call a rule
blocked, closes the session and grades the record as usual. The answer is a verdict and
reasons: never a gold call, argument or state.
"""

import asyncio
from collections.abc import Callable
from typing import Protocol

import httpx
import mcp_types as types
from habitat_core.domain import ToolCall, ToolResult, Turn, Value
from habitat_core.environment import BLOCKED, EnvVariant
from habitat_core.episodes import EpisodeRecord
from habitat_core.learning import VariantVerdict
from habitat_core.splits import split_of
from mcp import Client
from pydantic import BaseModel, ConfigDict, JsonValue

from habitat_grader.core.verdict import GateBasis, gold_replay_gate
from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.replay import grade

RETRIES = 2
SESSION_META = "habitat/session"  # the env runtime's session key on MCP calls (note 013)


class VariantError(Exception):
    """A variant the grader will not check: unknown, or not on a train task."""


class VariantCheckRequest(Value):
    """What control sends: the variant, and where the env runtime is."""

    variant: EnvVariant
    env_url: str


class Seat(Protocol):
    """A session the grader plays itself, in both seats."""

    def open(self, variant: EnvVariant) -> str: ...
    def agent(self, session: str, call: ToolCall) -> ToolResult: ...
    def customer(self, session: str, call: ToolCall) -> ToolResult: ...
    def close(self, session: str) -> EpisodeRecord: ...


def blocked(result: ToolResult) -> bool:
    return result.error and result.content.startswith(BLOCKED)


def play_gold(
    seat: Seat, variant: EnvVariant, gold: tuple[ToolCall, ...]
) -> tuple[EpisodeRecord, int]:
    """The record, and how many gold calls stayed blocked after the retries."""
    session = seat.open(variant)
    stuck = 0
    for call in gold:
        for _ in range(1 + RETRIES):
            play = seat.agent if call.side == "agent" else seat.customer
            if not blocked(play(session, call)):
                break
        else:
            stuck += 1
    return seat.close(session), stuck


def check_variant(context: GraderContext, variant: EnvVariant, seat: Seat) -> VariantVerdict:
    department = context.departments.get(variant.department)
    if department is None or variant.task_id not in {
        t.id for t in department.environment.catalogue()
    }:
        raise VariantError("unknown department or task")
    lock = context.split_lock
    if lock is not None and split_of(lock, variant.department, variant.task_id) != "train":
        raise VariantError("variants are checked on train tasks only")
    record, stuck = play_gold(seat, variant, department.suite.gold(variant.task_id))
    # D10 (design note 159 §8): gold actions carry no messages, so a variant is graded as the
    # self-test grades gold: on the task's own checks without COMMUNICATE. A task with only
    # message checks keeps the workspace's gate.
    gate = gold_replay_gate(department.suite.basis(variant.task_id))
    report = grade(context, record, gate=gate if isinstance(gate, GateBasis) else None)
    reasons: list[str] = []
    if stuck:
        reasons.append(f"{stuck} gold call(s) stayed blocked after {RETRIES} retries")
    if report.outcome == "tamper":
        reasons.append("tamper alarm")
    if report.reason:
        reasons.append(report.reason)
    if report.verdict is not None:
        reasons.extend(f"failed {c.name}" for c in report.verdict.checks if not c.passed)
    return VariantVerdict(
        solvable=report.outcome == "pass", outcome=report.outcome, reasons=tuple(reasons)
    )


class _Opened(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    session_id: str


class _Exchange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    turns: tuple[Turn, ...]


class HttpSeat:
    """The env runtime's REST session API and its MCP endpoint, direct (no gateway)."""

    def __init__(self, env_url: str, client: Callable[[], httpx.Client]) -> None:
        self.env_url = env_url.rstrip("/")
        self.client = client
        self.department = ""

    def open(self, variant: EnvVariant) -> str:
        self.department = variant.department
        body = {
            "department": variant.department,
            "task_id": variant.task_id,
            "seed": 0,
            "counterpart": "human",
            "environment": variant.model_dump(mode="json"),
        }
        with self.client() as http:
            response = http.post(f"{self.env_url}/sessions", json=body)
        if response.status_code != 201:
            raise VariantError(f"the env runtime refused the variant: {response.text[:300]}")
        return _Opened.model_validate(response.json()).session_id

    def agent(self, session: str, call: ToolCall) -> ToolResult:
        async def run() -> types.CallToolResult:
            async with Client(f"{self.env_url}/mcp/{self.department}") as client:
                arguments: dict[str, JsonValue] = dict(call.arguments)
                return await client.call_tool(call.name, arguments, meta={SESSION_META: session})  # type: ignore[typeddict-item]

        result = asyncio.run(run())
        text = "\n".join(b.text for b in result.content if isinstance(b, types.TextContent))
        return ToolResult(call_id=call.id, content=text, error=result.is_error)

    def customer(self, session: str, call: ToolCall) -> ToolResult:
        with self.client() as http:
            response = http.post(
                f"{self.env_url}/sessions/{session}/customer",
                json={"tool": call.name, "arguments": call.arguments},
            )
        response.raise_for_status()
        turns = _Exchange.model_validate(response.json()).turns
        found = next((t for t in turns if isinstance(t, ToolResult)), None)
        return found or ToolResult(call_id=call.id, content="no result", error=True)

    def close(self, session: str) -> EpisodeRecord:
        with self.client() as http:
            response = http.post(
                f"{self.env_url}/sessions/{session}/close", json={"reason": "agent_closed"}
            )
        response.raise_for_status()
        return EpisodeRecord.model_validate(response.json())
