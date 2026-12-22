"""Generate the desk view's fixture run (design note 018): three graded episodes.

The run holds a passing retail episode, a failing telecom episode with a customer-side
tool call and differences against gold, and an airline episode with a tamper alarm.
Every person, order and line in it is fictional. Archives are written as the control
plane writes them (note 016): canonical JSON named by the digest of its content.

    uv run --project packages/habitat-core python web/tests/fixtures/make_desk_run.py
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.diff import StateChange, diff
from habitat_core.domain import (
    Check,
    Message,
    Side,
    TamperAlarm,
    TaskRef,
    ToolCall,
    ToolResult,
    Verdict,
)
from habitat_core.episodes import (
    CallLogEntry,
    EpisodeArchive,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    Termination,
    Usage,
    append_call,
    archive_digest,
    archive_json,
)
from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    RunStarted,
    TaskQueued,
    append,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.town import default_layout
from pydantic import JsonValue

HERE = Path(__file__).resolve().parent
OUT = HERE / "desk-run"
RUN = "desk-fixture"
T0 = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="grader")
GREETING = "Hi! How can I help you today?"

DEPARTMENTS = (
    DepartmentRef(id="retail", name="Web shop", domain="retail"),
    DepartmentRef(id="telecom", name="Mobile provider", domain="telecom"),
    DepartmentRef(id="airline", name="Airline office", domain="airline"),
)
AGENTS = (
    AgentRef(id="ava", name="Ava", badges=("retail", "airline")),
    AgentRef(id="ben", name="Ben", badges=("telecom",)),
    AgentRef(id="cleo", name="Cleo", badges=("retail",)),
)

State = dict[str, JsonValue]


def digest(state: State) -> str:
    return "sha256:" + sha256_hex(canonical_json(state))


@dataclass(frozen=True)
class Step:
    """One tool call, its result, and the state after it."""

    call: ToolCall
    result: ToolResult
    after: State


@dataclass(frozen=True)
class Episode:
    episode_id: str
    agent: str
    department: str
    task_id: str
    seed: int
    governed: bool
    initial: State
    turns: tuple[Message | Step, ...]
    termination: Termination


def say(role: Literal["agent", "customer"], content: str) -> Message:
    return Message(role=role, content=content)


def call(
    call_id: str,
    name: str,
    arguments: dict[str, JsonValue],
    content: str,
    after: State,
    *,
    side: Side = "agent",
    error: bool = False,
) -> Step:
    return Step(
        call=ToolCall(id=call_id, name=name, arguments=arguments, side=side),
        result=ToolResult(call_id=call_id, content=content, error=error),
        after=after,
    )


def with_value(state: State, path: tuple[str, ...], value: JsonValue) -> State:
    """A copy of `state` with the value at `path` replaced."""
    head, *rest = path
    if not rest:
        return {**state, head: value}
    inner = state[head]
    assert isinstance(inner, dict)
    return {**state, head: with_value(inner, tuple(rest), value)}


@dataclass(frozen=True)
class Played:
    """An episode's record pieces: transcript, call log, per-step deltas, final state."""

    transcript: tuple[Message | ToolCall | ToolResult, ...]
    calls: tuple[CallLogEntry, ...]
    deltas: tuple[tuple[StateChange, ...], ...]
    final: State


def play(episode: Episode) -> Played:
    transcript: list[Message | ToolCall | ToolResult] = []
    calls: tuple[CallLogEntry, ...] = ()
    deltas: list[tuple[StateChange, ...]] = []
    state = episode.initial
    for turn in episode.turns:
        if isinstance(turn, Message):
            transcript.append(turn)
            continue
        transcript.extend((turn.call, turn.result))
        calls = append_call(calls, turn.call, turn.result, digest(state), digest(turn.after))
        deltas.append(diff(state, turn.after, limit=20))
        state = turn.after
    return Played(tuple(transcript), calls, tuple(deltas), state)


def record(episode: Episode, played: Played, reported_final: State) -> EpisodeRecord:
    return EpisodeRecord(
        session_id=f"session-{episode.episode_id}",
        task=TaskRef(id=episode.task_id, department=episode.department, split="train"),
        pack="tau",
        domain=episode.department,
        seed=episode.seed,
        counterpart="simulator",
        customer_model=f"customer.{episode.department}",
        transcript=played.transcript,
        calls=played.calls,
        deltas=played.deltas,
        initial=digest(episode.initial),
        final=digest(reported_final),
        termination=episode.termination,
    )


def summary(episode: Episode, played: Played, tokens: tuple[int, int]) -> EpisodeSummary:
    agent_calls = sum(1 for entry in played.calls if entry.call.side == "agent")
    steps = sum(1 for turn in played.transcript if getattr(turn, "role", "") == "agent")
    return EpisodeSummary(
        agent=episode.agent,
        harness="tool-calling",
        steps=steps + agent_calls,
        tool_calls=agent_calls,
        termination=episode.termination,
        usage=(
            Usage(
                role=f"agent.{episode.agent}.policy",
                calls=steps + agent_calls,
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                cached_input_tokens=tokens[0] // 2,
            ),
            Usage(
                role=f"customer.{episode.department}",
                calls=steps,
                input_tokens=tokens[0] // 3,
                output_tokens=tokens[1] // 2,
            ),
        ),
    )


# A passing retail episode: the agent cancels a pending order, as gold does.

ORDERS: State = {
    "orders": {
        "#W1001": {
            "status": "pending",
            "user_id": "mia_novak_1001",
            "items": [{"item_id": "it-17", "name": "Desk lamp", "price": 39.5}],
        }
    },
    "users": {"mia_novak_1001": {"name": "Mia Novak", "email": "mia@example.com"}},
}
CANCELLED = with_value(ORDERS, ("orders", "#W1001", "status"), "cancelled")

RETAIL = Episode(
    episode_id="ep-0001",
    agent="cleo",
    department="retail",
    task_id="retail-007",
    seed=11,
    governed=True,
    initial=ORDERS,
    termination="customer_stop",
    turns=(
        say("agent", GREETING),
        say(
            "customer",
            "Hello, I'd like to cancel my order #W1001. I no longer need it.",
        ),
        say(
            "agent",
            "I can help with that. Could you give me the email on your account?",
        ),
        say("customer", "It's mia@example.com."),
        call(
            "call-1",
            "find_user_id_by_email",
            {"email": "mia@example.com"},
            "mia_novak_1001",
            ORDERS,
        ),
        call(
            "call-2",
            "get_order_details",
            {"order_id": "#W1001"},
            json.dumps(ORDERS["orders"]["#W1001"]),  # type: ignore[index]
            ORDERS,
        ),
        say(
            "agent",
            "Order #W1001 is pending: one desk lamp at 39.50. Shall I cancel it with the "
            "reason 'no longer needed'?",
        ),
        say("customer", "Yes, please."),
        call(
            "call-3",
            "cancel_pending_order",
            {"order_id": "#W1001", "reason": "no longer needed"},
            json.dumps({"order_id": "#W1001", "status": "cancelled"}),
            CANCELLED,
        ),
        say("agent", "Done: order #W1001 is cancelled and the refund is on its way."),
        say("customer", "Thank you, that's all."),
    ),
)


# A failing telecom episode: the customer fixes their phone with their own tools, the agent
# misnames a line once, refuels the wrong amount and never enables roaming.

LINE_NOTE = (
    "Customer travelling abroad from 12 October; roaming enabled on line L3001 at their "
    "request after confirming identity by phone number; data refuelled by 2.0 GB at the "
    "standard rate and a resolved ticket opened for the roaming request."
)
PHONE: State = {
    "customers": {
        "C2001": {
            "name": "Liam Ortiz",
            "phone_number": "555-0101",
            "lines": ["L3001"],
            "notes": "",
            "tickets": [],
        }
    },
    "lines": {
        "L3001": {
            "roaming_enabled": False,
            "data_used_gb": 4.8,
            "data_limit_gb": 5.0,
            "data_refueling_gb": 0.0,
        }
    },
    "device": {"airplane_mode": True, "network": "no service"},
}
ONLINE = with_value(
    with_value(PHONE, ("device", "airplane_mode"), False),
    ("device", "network"),
    "connected",
)
REFUELLED = with_value(ONLINE, ("lines", "L3001", "data_refueling_gb"), 1.0)
PHONE_GOLD = with_value(
    with_value(
        with_value(
            with_value(ONLINE, ("lines", "L3001", "roaming_enabled"), True),
            ("lines", "L3001", "data_refueling_gb"),
            2.0,
        ),
        ("customers", "C2001", "notes"),
        LINE_NOTE,
    ),
    ("customers", "C2001", "tickets"),
    [{"id": "T-501", "topic": "roaming", "status": "resolved"}],
)

TELECOM = Episode(
    episode_id="ep-0002",
    agent="ben",
    department="telecom",
    task_id="telecom-031",
    seed=23,
    governed=True,
    initial=PHONE,
    termination="customer_stop",
    turns=(
        say("agent", GREETING),
        say(
            "customer",
            "My phone shows no service, and I'm travelling abroad next week. My number is "
            "555-0101.",
        ),
        call(
            "call-1",
            "get_customer_by_phone",
            {"phone_number": "555-0101"},
            json.dumps({"customer_id": "C2001", "name": "Liam Ortiz", "lines": ["L3001"]}),
            PHONE,
        ),
        say("agent", "Thanks, Liam. Could you check your phone's network status for me?"),
        call(
            "call-2",
            "check_network_status",
            {},
            "Airplane mode: on. Network: no service.",
            PHONE,
            side="customer",
        ),
        say("customer", "It says airplane mode is on."),
        say("agent", "Please switch airplane mode off and tell me what you see."),
        call(
            "call-3",
            "toggle_airplane_mode",
            {},
            "Airplane mode: off. Network: connected.",
            ONLINE,
            side="customer",
        ),
        say(
            "customer",
            "I have signal again. Can you turn on roaming for my trip and add 2 GB of data?",
        ),
        call(
            "call-4",
            "enable_roaming",
            {"customer_id": "C2001", "line_id": "L9999"},
            "Error: line L9999 not found for customer C2001",
            ONLINE,
            error=True,
        ),
        call(
            "call-5",
            "refuel_data",
            {"customer_id": "C2001", "line_id": "L3001", "gb_amount": 1.0},
            json.dumps({"line_id": "L3001", "data_refueling_gb": 1.0, "charge_eur": 2.0}),
            REFUELLED,
        ),
        say("agent", "I've added data to line L3001. Is there anything else?"),
        say("customer", "No, thanks."),
    ),
)


# An airline episode whose reported final state differs from the replay of its calls.

BOOKING: State = {
    "reservations": {
        "RX7Q2P": {
            "user_id": "noor_haddad_42",
            "flights": [{"flight": "HB204", "date": "2026-10-20", "cabin": "economy"}],
        }
    }
}
MOVED = with_value(
    BOOKING,
    ("reservations", "RX7Q2P", "flights"),
    [{"flight": "HB206", "date": "2026-10-21", "cabin": "economy"}],
)
UPGRADED = with_value(
    MOVED,
    ("reservations", "RX7Q2P", "flights"),
    [{"flight": "HB206", "date": "2026-10-21", "cabin": "business"}],
)

AIRLINE = Episode(
    episode_id="ep-0003",
    agent="ava",
    department="airline",
    task_id="airline-014",
    seed=5,
    governed=False,
    initial=BOOKING,
    termination="agent_closed",
    turns=(
        say("agent", GREETING),
        say("customer", "Please move reservation RX7Q2P to the next day's flight."),
        call(
            "call-1",
            "get_reservation_details",
            {"reservation_id": "RX7Q2P"},
            json.dumps(BOOKING["reservations"]["RX7Q2P"]),  # type: ignore[index]
            BOOKING,
        ),
        call(
            "call-2",
            "update_reservation_flights",
            {
                "reservation_id": "RX7Q2P",
                "cabin": "economy",
                "flights": [{"flight": "HB206", "date": "2026-10-21"}],
            },
            json.dumps({"reservation_id": "RX7Q2P", "flights": ["HB206"]}),
            MOVED,
        ),
        say("agent", "You are now on HB206 on 21 October, in economy. Have a good trip."),
    ),
)


def passing_report(episode: Episode, played: Played, gold: State) -> GradeReport:
    replayed = digest(played.final)
    return GradeReport(
        outcome="pass",
        basis=("DB", "COMMUNICATE"),
        verdict=Verdict(
            passed=True,
            basis=("DB", "COMMUNICATE"),
            checks=(
                Check(name="DB", passed=True),
                Check(name="COMMUNICATE", passed=True),
            ),
        ),
        reported=(Check(name="NL_ASSERTION", passed=True, detail="confirmed before cancelling"),),
        initial=digest(episode.initial),
        replayed=replayed,
        gold=digest(gold),
        reported_final=replayed,
        diff=diff(played.final, gold),
    )


def failing_report(episode: Episode, played: Played, gold: State) -> GradeReport:
    replayed = digest(played.final)
    return GradeReport(
        outcome="fail",
        basis=("DB", "ENV_ASSERTION"),
        verdict=Verdict(
            passed=False,
            basis=("DB", "ENV_ASSERTION"),
            checks=(
                Check(name="DB", passed=False, detail="differs from gold"),
                Check(name="ENV_ASSERTION", passed=True, detail="device is online"),
            ),
        ),
        reported=(
            Check(name="COMMUNICATE", passed=False, detail="refuel amount not confirmed"),
            Check(
                name="NL_ASSERTION",
                passed=False,
                detail="roaming request not addressed",
            ),
        ),
        initial=digest(episode.initial),
        replayed=replayed,
        gold=digest(gold),
        reported_final=replayed,
        diff=diff(played.final, gold),
    )


def tamper_report(episode: Episode, played: Played, reported: State) -> GradeReport:
    alarm = TamperAlarm(recorded=digest(played.final), reported=digest(reported))
    return GradeReport(
        outcome="tamper",
        basis=("DB",),
        alarm=alarm,
        reason=alarm.reason,
        initial=digest(episode.initial),
        replayed=digest(played.final),
        reported_final=digest(reported),
    )


def archives() -> tuple[tuple[Episode, EpisodeArchive], ...]:
    retail = play(RETAIL)
    telecom = play(TELECOM)
    airline = play(AIRLINE)
    built = (
        (
            RETAIL,
            retail,
            retail.final,
            passing_report(RETAIL, retail, CANCELLED),
            (2140, 310),
        ),
        (
            TELECOM,
            telecom,
            telecom.final,
            failing_report(TELECOM, telecom, PHONE_GOLD),
            (4820, 655),
        ),
        (
            AIRLINE,
            airline,
            UPGRADED,
            tamper_report(AIRLINE, airline, UPGRADED),
            (1630, 240),
        ),
    )
    return tuple(
        (
            episode,
            EpisodeArchive(
                episode_id=episode.episode_id,
                agent=episode.agent,
                governed=episode.governed,
                record=record(episode, played, final),
                grade=grade,
                summary=summary(episode, played, tokens),
            ),
        )
        for episode, played, final, grade, tokens in built
    )


def events(graded: tuple[tuple[Episode, EpisodeArchive], ...]) -> Log:
    log: Log = ()

    def add(log: Log, payload: Payload, actor: Actor = CONTROL) -> Log:
        at = T0 + timedelta(seconds=len(log))
        return append(log, run=RUN, at=at, actor=actor, payload=payload)

    log = add(
        log,
        RunStarted(
            run_id=RUN,
            workspace="tau-town",
            profile="fixture",
            seed=0,
            departments=DEPARTMENTS,
            agents=AGENTS,
            layout=default_layout(tuple(d.id for d in DEPARTMENTS)),
        ),
    )
    for episode, archive in graded:
        grade = archive.grade
        checks = grade.verdict.checks if grade.verdict is not None else ()
        log = add(log, TaskQueued(department=episode.department, task_id=episode.task_id))
        log = add(
            log,
            EpisodeStarted(
                agent=episode.agent,
                department=episode.department,
                task_id=episode.task_id,
                split="train",
                seed=episode.seed,
            ),
        )
        log = add(
            log,
            EpisodeGraded(
                episode_id=episode.episode_id,
                agent=episode.agent,
                department=episode.department,
                task_id=episode.task_id,
                outcome=grade.outcome,
                basis=grade.basis,
                checks=checks,
                reported=grade.reported,
                termination=archive.record.termination,
                governed=episode.governed,
                trajectory=archive_digest(archive),
            ),
            GRADER,
        )
        log = add(
            log,
            EpisodeCompleted(
                agent=episode.agent,
                department=episode.department,
                task_id=episode.task_id,
                passed=grade.outcome == "pass",
                reward_basis=grade.basis,
            ),
        )
    return log


def main() -> None:
    graded = archives()
    log = events(graded)
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    trajectories = OUT / "trajectories"
    trajectories.mkdir(parents=True, exist_ok=True)
    for stale in trajectories.glob("*.json"):
        stale.unlink()
    for _, archive in graded:
        name = archive_digest(archive).removeprefix("sha256:") + ".json"
        (trajectories / name).write_text(archive_json(archive), encoding="utf-8")
    (OUT / "events.jsonl").write_text(text, encoding="utf-8")
    state = json.dumps(loaded.state.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (OUT / "expected-state.json").write_text(state, encoding="utf-8")
    print(f"{len(log)} events, {len(graded)} archives, head {loaded.state.head[:12]}")


if __name__ == "__main__":
    main()
