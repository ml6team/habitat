"""Step definitions for features/teams.feature (design note 133). Offline, on the memory pack
given the processes and role scoping of a pack with `Roles`."""

import asyncio
import dataclasses
import json
from collections.abc import Coroutine, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.triage import Process
from habitat_sdk.packs import Department
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.core.session import to_record
from habitat_env.core.team import HAND_OVER_SPEC, TeamRequest, TeamRole
from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SeatRequest, SessionRequest

from .memory_pack import MemoryEnvironment, module
from .memory_workspace import make_workspace

scenarios("teams.feature")


class TeamMemory(MemoryEnvironment):
    """The memory pack with processes and roles: cancelling is the only write."""

    def processes(self) -> tuple[Process, ...]:
        return (
            Process(label="inform", description="Answer a question"),
            Process(label="cancel_order", description="Cancel an order"),
            Process(label="transfer", description="Hand over to a person"),
        )

    def process_of(self, gold: tuple[ToolCall, ...]) -> str:
        return "cancel_order" if any(c.name == "cancel" for c in gold) else "inform"

    def role_tools(self, task_id: str, owned: Sequence[str]) -> tuple[str, ...]:
        writes = ("cancel",) if "cancel_order" in owned else ()
        return ("look", *writes)

    def role_policy(
        self, owned: Sequence[str], colleagues: Mapping[str, Sequence[str]] | None = None
    ) -> str:
        return f"Policy for {', '.join(owned)}."


# Design note 143 (decision 14): no role lists the transfer, which every seat holds.
TEAM = TeamRequest(
    front="gus",
    roles=(
        TeamRole(agent="gus", title="Front desk", processes=("inform",)),
        TeamRole(agent="jun", title="Cancellations", processes=("cancel_order",)),
    ),
)


class Ctx:
    def __init__(self, runtime: Runtime, loop: asyncio.AbstractEventLoop) -> None:
        self.runtime = runtime
        self.loop = loop
        self.session_id = ""
        self.result: ToolResult | None = None
        self.answer: Any = None
        self.missing: Any = None

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(work)


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    root = make_workspace(tmp_path / "workspace")
    runtime = load_runtime(root, sealed_token="gate-token", importer=lambda _: module())
    assert isinstance(runtime, Runtime), runtime
    shop = runtime.departments["shop"]
    departments = cast(dict[str, Department], runtime.departments)
    departments["shop"] = dataclasses.replace(shop, environment=TeamMemory("shop"))
    loop = asyncio.new_event_loop()
    yield Ctx(runtime, loop)
    loop.close()


def seated(ctx: Ctx) -> str:
    return ctx.runtime.live(ctx.session_id).session.seats[-1]


def call(ctx: Ctx, name: str, arguments: dict[str, Any]) -> ToolResult:
    return ctx.run(ctx.runtime.call_tool(ctx.session_id, "shop", name, arguments))


@given(
    parsers.parse('a team session on "{task}" with Gus at the front desk and Jun on cancellations')
)
def team_session(ctx: Ctx, task: str) -> None:
    request = SessionRequest(department="shop", task_id=task, counterpart="replay", team=TEAM)
    opened = ctx.run(ctx.runtime.open(request, token=None))
    ctx.session_id = opened.session_id
    assert opened.agent == "gus"
    assert [t.name for t in opened.tools] == ["look", "hand_over"]
    assert "Your team" in opened.policy


@when(parsers.parse('{who} calls "{name}" on order "{order}"'))
def calls(ctx: Ctx, who: str, name: str, order: str) -> None:
    assert seated(ctx) == who.lower()
    ctx.result = call(ctx, name, {"order": order})


@when(parsers.parse('{who} hands over to "{to}" with the note "{note}"'))
def hands_over(ctx: Ctx, who: str, to: str, note: str) -> None:
    assert seated(ctx) == who.lower()
    ctx.result = call(ctx, "hand_over", {"to": to, "note": note})


@when(parsers.parse('{who} hands back to "{to}" with no note'))
def hands_back(ctx: Ctx, who: str, to: str) -> None:
    assert seated(ctx) == who.lower()
    ctx.result = call(ctx, "hand_over", {"to": to, "note": ""})


@when("the seat is handed over five times between Gus and Jun with notes")
def five_handovers(ctx: Ctx) -> None:
    for i in range(5):
        to = "jun" if seated(ctx) == "gus" else "gus"
        ctx.result = call(ctx, "hand_over", {"to": to, "note": f"round {i}"})


@then("the call is refused as a tool the session does not offer")
def refused_tool(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.error


@then(parsers.parse('order "{order}" is still pending'))
def still_pending(ctx: Ctx, order: str) -> None:
    state = json.loads(ctx.runtime.live(ctx.session_id).state.content)
    assert state["orders"][order] == "pending"


@then(parsers.parse('order "{order}" is cancelled'))
def cancelled(ctx: Ctx, order: str) -> None:
    state = json.loads(ctx.runtime.live(ctx.session_id).state.content)
    assert state["orders"][order] == "cancelled"


@then(parsers.parse("the handover is refused and {who} keeps the seat"))
def handover_refused(ctx: Ctx, who: str) -> None:
    assert ctx.result is not None
    assert ctx.result.error
    assert seated(ctx) == who.lower()


@then(parsers.parse('Jun holds the seat with the tools "{tools}"'))
def jun_seated(ctx: Ctx, tools: str) -> None:
    seat = ctx.runtime.seat(ctx.session_id)
    assert seat.agent == "jun"
    assert [t.name for t in seat.tools] == tools.split(", ")
    assert "Policy for cancel_order." in seat.policy


@then(parsers.parse('the seat\'s conversation ends with a handover note naming "{note}"'))
def handover_note(ctx: Ctx, note: str) -> None:
    last = ctx.runtime.seat(ctx.session_id).transcript[-1]
    assert isinstance(last, Message)
    assert last.role == "system"
    assert note in last.content
    assert "Gus to Jun" in last.content


@then(parsers.parse('the record\'s calls name "gus" then "jun", and its seats are "{seats}"'))
def attributed(ctx: Ctx, seats: str) -> None:
    record = to_record(ctx.runtime.live(ctx.session_id).session)
    assert [e.agent for e in record.calls] == ["gus", "jun"]
    assert record.seats == tuple(seats.split(", "))


@then("the call log holds no handover")
def no_handover_logged(ctx: Ctx) -> None:
    record = to_record(ctx.runtime.live(ctx.session_id).session)
    assert all(e.call.name != "hand_over" for e in record.calls)


@then(parsers.parse('the session has ended with "{reason}"'))
def ended(ctx: Ctx, reason: str) -> None:
    session = ctx.runtime.live(ctx.session_id).session
    assert session.status == "ended"
    assert session.termination == reason


# --- Design note 143 ----------------------------------------------------------------------------


@then(
    "the hand-over's description says not to say it is transferring and not to collect the "
    "change's details"
)
def handover_wording() -> None:
    assert "do not say you are transferring" in HAND_OVER_SPEC.description
    assert "do not collect the change's details" in HAND_OVER_SPEC.description
    assert "Tell the customer" not in HAND_OVER_SPEC.description


@then("Gus's team section names Jun and what Jun does in words")
def team_section_words(ctx: Ctx) -> None:
    policy = ctx.runtime.seat(ctx.session_id).policy
    assert "- Jun (jun), Cancellations: cancel an order." in policy
    assert "do not say you are transferring" in policy
    assert "only Ava" not in policy


@then(parsers.parse('{who}\'s seat offers triage "{labels}"'))
def triage_offers(ctx: Ctx, who: str, labels: str) -> None:
    seat = ctx.runtime.seat(ctx.session_id)
    assert seat.agent == who.lower()
    assert [p.label for p in seat.processes] == labels.split(", ")


@then(parsers.parse('the session is the team\'s, though no role lists "{process}"'))
def team_opened(ctx: Ctx, process: str) -> None:
    assert all(process not in r.processes for r in TEAM.roles)
    assert ctx.runtime.live(ctx.session_id).session.seats == ("gus",)


@then(parsers.parse('the record\'s seat tools are "{first}" and "{second}"'))
def seat_tools(ctx: Ctx, first: str, second: str) -> None:
    record = to_record(ctx.runtime.live(ctx.session_id).session)
    wanted: dict[str, tuple[str, ...]] = {}
    for text in (first, second):
        agent, tools = text.split(": ")
        wanted[agent] = tuple(tools.split(", "))
    assert record.seat_tools == wanted
    assert "seat_tools" in record.model_dump(mode="json")


@when(parsers.parse('the seat of "{agent}" on task "{task}" is asked for'))
def seat_asked(ctx: Ctx, agent: str, task: str) -> None:
    request = SeatRequest(team=TEAM, agent=agent, task_id=task)
    missing = request.model_copy(update={"agent": "ava"})
    with TestClient(create_app(ctx.runtime)) as client:
        ctx.answer = client.post("/departments/shop/seat", json=request.model_dump(mode="json"))
        ctx.missing = client.post("/departments/shop/seat", json=missing.model_dump(mode="json"))


@then(parsers.parse('it answers Jun\'s policy, the tools "{tools}" and the triage "{labels}"'))
def seat_answered(ctx: Ctx, tools: str, labels: str) -> None:
    assert ctx.answer.status_code == 200, ctx.answer.text
    found = ctx.answer.json()
    assert found["agent"] == "jun"
    assert "Policy for cancel_order." in found["policy"]
    assert [t["name"] for t in found["tools"]] == tools.split(", ")
    assert [p["label"] for p in found["processes"]] == labels.split(", ")


@then("a seat for an agent the team does not have is not found")
def seat_missing(ctx: Ctx) -> None:
    assert ctx.missing.status_code == 404, ctx.missing.text
