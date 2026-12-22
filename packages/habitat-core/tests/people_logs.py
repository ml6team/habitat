"""Builders for runs with requests to people (design notes 061, 083 and 084).

Episodes, handoffs, gate decisions and plugins as the people tests need them; the requests are
raised by `due_requests` under the routing a test chooses, as control raises them.
"""

from habitat_core.canonical import sha256_hex
from habitat_core.diff import StateChange
from habitat_core.domain import Check, Message, TaskRef, ToolCall, ToolResult, Verdict
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, GradeReport
from habitat_core.events import (
    ArtefactRegistered,
    CaseHandedOff,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    PersonRequested,
    PluginProposed,
    PluginTested,
    TaskQueued,
)
from habitat_core.people import PeopleRouting, due_requests
from habitat_core.state import check
from tests import layer_logs as lg

# The lab's routing (decision 5): simulated people answer cases, reviews and gate decisions.
LAB = PeopleRouting.model_validate(
    {"version": 0, "routes": {"review_desk": {"simulated": True}, "gate": {"simulated": True}}}
)
# Real people only on the review desk; simulated people may still answer the gate.
DESK_REAL_ONLY = PeopleRouting.model_validate(
    {"version": 0, "routes": {"gate": {"simulated": True}}}
)
# The lab's routing with tamper alarms answerable by simulated people too.
ALARMS_TOO = PeopleRouting.model_validate(
    {
        "version": 0,
        "routes": {
            "review_desk": {"simulated": True},
            "gate": {"simulated": True},
            "alarms": {"simulated": True},
        },
    }
)
SECRET_CHECK = "SECRET-CHECK-DETAIL"
SECRET_GOLD = "SECRET-GOLD-VALUE"
GOLD = "SECRET-GOLD-DIGEST"
TRACE_CHECK = Check(name="DB", passed=False, detail=SECRET_CHECK)


def trace(episode: str) -> str:
    return "sha256:" + sha256_hex(f"trace:{episode}")


def start(log: Log, agent: str, task: str, *, case: str | None = None, split: str = "train") -> Log:
    log = lg.add(log, TaskQueued(department="retail", task_id=task, case=case))
    return lg.add(
        log,
        EpisodeStarted(
            agent=agent, department="retail", task_id=task,
            split=split,  # type: ignore[arg-type]
            seed=0, case=case,
        ),
    )  # fmt: skip


def episode(
    log: Log,
    agent: str,
    task: str,
    episode_id: str,
    *,
    outcome: str = "fail",
    handed_off: bool | None = None,
    split: str = "train",
) -> Log:
    """A graded episode, with the trace its grade names, and its completion."""
    log = start(log, agent, task, split=split)
    log = lg.add(
        log,
        EpisodeGraded(
            episode_id=episode_id, agent=agent, department="retail", task_id=task,
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB",), checks=(TRACE_CHECK,), reported=(), termination="customer_transfer",
            governed=True, trajectory=trace(episode_id),
        ),
        lg.GRADER,
    )  # fmt: skip
    return lg.add(
        log,
        EpisodeCompleted(
            agent=agent, department="retail", task_id=task, passed=outcome == "pass",
            reward_basis=("DB",), handed_off=handed_off, episode_id=episode_id,
        ),
    )  # fmt: skip


def handed_off_case(log: Log, agent: str, case: str = "case-1", task: str = "7") -> Log:
    """A case handed off on a synthetic floor day: no grade, no trace."""
    log = start(log, agent, task, case=case, split="free_play")
    log = lg.add(
        log,
        CaseHandedOff(agent=agent, department="retail", task_id=task, case=case, episode_id=None),
    )
    return lg.add(
        log,
        EpisodeCompleted(
            agent=agent, department="retail", task_id=task, passed=False, reward_basis=("DB",),
            case=case,
        ),
    )  # fmt: skip


def recommendation(log: Log, agent: str) -> tuple[Log, int]:
    """A supervised recommendation on the context layer; returns the decision's seq."""
    log = lg.seed(log, agent, "context")
    incumbent, candidate = lg.art("context", agent, 1), lg.art("context", agent, 2)
    log = lg.propose(log, agent, "context", candidate, incumbent)
    log = lg.decide(
        log, agent, "context", candidate, incumbent, "promote",
        evidence=lg.sealed(0.62, 0.60),
    )  # fmt: skip
    return log, lg.last_seq(log)


def passing_plugin(log: Log) -> Log:
    candidate = "sha256:" + sha256_hex("plugin:argument_repair")
    log = lg.add(log, ArtefactRegistered(artefact_id=candidate, kind="plugin", level=0, parents=()))
    log = lg.add(
        log,
        PluginProposed(
            plugin="argument_repair", candidate=candidate, parent=None, improver="person",
            round="seed", agent="ava",
        ),
    )  # fmt: skip
    return lg.add(
        log,
        PluginTested(
            plugin="argument_repair", candidate=candidate, passed=True, outcome="passed",
            suite="sha256:" + sha256_hex("suite"), cases=20, failed=0, runtime="runsc",
            seconds=0.2,
        ),
    )  # fmt: skip


def raise_due(log: Log, routing: PeopleRouting = LAB) -> Log:
    for payload in due_requests(log, routing):
        log = lg.add(log, payload)
    assert check(log) == (), check(log)
    return log


def request_on(log: Log, kind: str) -> int:
    found = [
        e.seq
        for e in log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.kind == kind
    ]
    assert found, f"no request on a {kind}"
    return found[-1]


def archive(episode_id: str, agent: str = "ava", task: str = "7") -> EpisodeArchive:
    """An episode's archive: a short conversation with a lookup and a transfer, and a grade
    whose checks, gold and state diff a person's view must leave out."""
    record = EpisodeRecord(
        session_id=f"session-{episode_id}",
        task=TaskRef(id=task, department="retail", split="train"),
        pack="tau", domain="retail", seed=0, counterpart="simulator",
        transcript=(
            Message(role="customer", content="I want to return order #W123."),
            ToolCall(id="c1", name="get_order_details", arguments={"order_id": "#W123"}),
            ToolResult(call_id="c1", content='{"status": "delivered"}'),
            Message(role="agent", content="I am transferring you to a colleague."),
        ),
        calls=(), initial="d0", final="d1", termination="customer_transfer",
    )  # fmt: skip
    grade = GradeReport(
        outcome="fail", basis=("DB",),
        verdict=Verdict(passed=False, basis=("DB",), checks=(TRACE_CHECK,)),
        initial="d0", replayed="d1", gold=GOLD, reported_final="d1",
        diff=(StateChange(path="orders.#W123.status", before="delivered", after=SECRET_GOLD),),
    )  # fmt: skip
    return EpisodeArchive(
        episode_id=episode_id, agent=agent, governed=True, record=record, grade=grade
    )
