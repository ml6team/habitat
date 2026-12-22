"""Grading a record by replaying it through the grader's own pack (design note 014)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Protocol, runtime_checkable

from habitat_core.diff import diff_json
from habitat_core.domain import (
    Check,
    EnvState,
    Message,
    TaskRef,
    ToolCall,
    ToolResult,
    Trajectory,
    Turn,
)
from habitat_core.episodes import (
    CallLogEntry,
    EpisodeRecord,
    GradeReport,
    append_call,
    chain_problems,
)
from habitat_core.reward import record_handed_off
from habitat_core.splits import sealed_digest, split_of
from habitat_core.weakness import located_turn
from habitat_sdk.protocols import EnvironmentPack, EvaluationSuite, Retrievable

from habitat_grader.core.grading import Replay, ReplayedCall, grade_record
from habitat_grader.core.verdict import GateBasis
from habitat_grader.shell.context import Department, GraderContext

GREETING = "Hi! How can I help you today?"
DIFF_LIMIT = 50


class RefusedError(Exception):
    """A record the grader will not grade: unknown department or task (B014.4)."""


@runtime_checkable
class Serves(Protocol):
    """Optional on an `EnvironmentPack`: whether it serves a task by its id from a task set
    beyond its catalogue, a pool's (design note 104), as τ's pack serves telecom `full`."""

    def serves(self, task_id: str) -> bool: ...


def serves(env: EnvironmentPack, task_id: str) -> bool:
    """A catalogue task, or a pool task the pack serves by its id (design note 104): either
    is replayed, and its gold played, through the same pack."""
    if task_id in {t.id for t in env.catalogue()}:
        return True
    return isinstance(env, Serves) and env.serves(task_id)


def on_retrieval(department: Department, name: str) -> Department:
    """The department with its environment and suite built on the retrieval variant a record
    ran, so its search tools exist when the calls are replayed (B041.16)."""
    env = department.environment
    if not isinstance(env, Retrievable) or name not in env.retrievals():
        raise RefusedError(f"{department.id} offers no retrieval variant {name!r}")
    if department.module is None:
        raise RefusedError(f"{department.id} cannot rebuild its suite for {name!r}")
    if name not in department.retrievals:
        variant = env.with_retrieval(name)
        department.retrievals[name] = replace(
            department,
            environment=variant,
            suite=department.module.evaluation(variant),
            retrievals={},
        )
    return department.retrievals[name]


def department_of(context: GraderContext, record: EpisodeRecord) -> Department:
    department = context.departments.get(record.task.department)
    if department is None:
        raise RefusedError(f"unknown department {record.task.department!r}")
    if not serves(department.environment, record.task.id):
        raise RefusedError(f"{department.id} has no task {record.task.id!r}")
    if record.retrieval is not None:
        return on_retrieval(department, record.retrieval)
    return department


def start(env: EnvironmentPack, record: EpisodeRecord) -> EnvState:
    """Reset, then the variant's setup calls (design note 026)."""
    state = env.reset(record.task.id, record.seed)
    for call in record.setup:
        state = env.step(state, call).state
    return state


def replay(env: EnvironmentPack, record: EpisodeRecord) -> tuple[Replay, EnvState, str]:
    """The grader's own replay: (replay, final state, initial digest). A call a rule blocked
    never reached the environment: it is not stepped, and must not have changed the state."""
    state = start(env, record)
    initial = state.digest
    steps: list[ReplayedCall] = []
    for entry in record.calls:
        if entry.effect == "blocked":
            steps.append(ReplayedCall(seq=entry.seq, result=entry.result, after=state.digest))
            continue
        stepped = env.step(state, entry.call)
        steps.append(ReplayedCall(seq=entry.seq, result=stepped.result, after=stepped.state.digest))
        state = stepped.state
    return Replay(steps=tuple(steps), final=state.digest, initial=initial), state, initial


def gold_from(
    env: EnvironmentPack, suite: EvaluationSuite, task_id: str, state: EnvState
) -> EnvState:
    for call in suite.gold(task_id):
        state = env.step(state, call).state
    return state


def gold_state(env: EnvironmentPack, suite: EvaluationSuite, task_id: str, seed: int) -> EnvState:
    return gold_from(env, suite, task_id, env.reset(task_id, seed))


def leaves_gold_nothing(
    env: EnvironmentPack, suite: EvaluationSuite, record: EpisodeRecord, variant_gold: EnvState
) -> bool:
    """B026.8: on the variant gold changes nothing, while on the base task it does."""
    if not record.setup or variant_gold.digest != start(env, record).digest:
        return False
    base = env.reset(record.task.id, record.seed)
    return gold_from(env, suite, record.task.id, base).digest != base.digest


def agent_saw(record: EpisodeRecord) -> tuple[Turn, ...]:
    """The transcript without calls a rule blocked: they never happened (design note 026)."""
    blocked = {e.call.id for e in record.calls if e.effect == "blocked"}
    return tuple(
        turn
        for turn in record.transcript
        if not (isinstance(turn, ToolCall) and turn.id in blocked)
        and not (isinstance(turn, ToolResult) and turn.call_id in blocked)
    )


Witness = Callable[[EpisodeRecord], tuple[str | None, int]]


@runtime_checkable
class CommunicatesInfo(Protocol):
    """A suite that names, per task, what the agent must tell the customer (note 132 §5)."""

    def communicate_info(self, task_id: str) -> tuple[str, ...]: ...


def gated_basis(suite: EvaluationSuite, task_id: str, gate: GateBasis) -> tuple[str, ...]:
    """The task's basis, with COMMUNICATE when the gate asks for it and the task names what
    the customer must be told (B132.5)."""
    basis = tuple(suite.basis(task_id))
    if (
        gate.communicate_info
        and "COMMUNICATE" not in basis
        and isinstance(suite, CommunicatesInfo)
        and suite.communicate_info(task_id)
    ):
        return (*basis, "COMMUNICATE")
    return basis


def grade(
    context: GraderContext,
    record: EpisodeRecord,
    gate: GateBasis | None = None,
    witness: Witness | None = None,
) -> GradeReport:
    """`witness`: for a governed episode, the gateway's spans against the log (note 077)."""
    department = department_of(context, record)
    env, suite = department.environment, department.suite
    replayed, final, initial = replay(env, record)
    begin = start(env, record)
    gold = gold_from(env, suite, record.task.id, begin)
    chosen = gate or context.gate
    warranted = handoff_warranted(suite, record.task.id, context)
    trajectory = Trajectory(task=record.task, turns=agent_saw(record))
    checks: tuple[Check, ...] = tuple(
        g.verify(record.task.id, final, trajectory) for g in suite.graders() if g.kind != "judge"
    )
    differences = (
        diff_json(final.content, gold.content, DIFF_LIMIT) if final.digest != gold.digest else ()
    )
    witnessed = witness(record) if witness is not None else None
    report = grade_record(
        record,
        chain=chain_problems(record.calls, initial),
        replay=replayed,
        gold=gold.digest,
        checks=checks,
        task_basis=gated_basis(suite, record.task.id, chosen),
        gate=chosen,
        diff=differences,
        noop=leaves_gold_nothing(env, suite, record, gold),
        witness=witnessed[0] if witnessed is not None else None,
        gateway_spans=witnessed[1] if witnessed is not None else None,
        unwarranted_handoff=(
            chosen.unwarranted_handoff
            and warranted is False
            and gold.digest == begin.digest
            and record_handed_off(record, context.reward)
        ),
    )
    report = report.model_copy(update={"handoff_warranted": warranted})
    if report.outcome not in ("pass", "fail"):
        return report
    # Design note 141 §1 (B141.9): the graded episode's located turn, from the task's
    # expected actions only the grader holds.
    turn = located_turn(
        record,
        suite.gold(record.task.id),
        report.outcome == "pass",
        writes=write_tools(env, record.task.id),
        transfers=frozenset(context.reward.handoff_tools),
    )
    return report.model_copy(update={"turn": turn})


def write_tools(env: EnvironmentPack, task_id: str) -> frozenset[str]:
    """The names of the agent-side tools that write, as the pack declares them."""
    return frozenset(t.name for t in env.tools(task_id) if t.kind == "write" and t.side == "agent")


def handoff_warranted(suite: EvaluationSuite, task_id: str, context: GraderContext) -> bool | None:
    """Whether the task's gold hands the customer to a person (note 059): a handoff there is
    warranted, anywhere else it is rework. None when the reward names no handoff tools."""
    tools = frozenset(context.reward.handoff_tools)
    if not tools:
        return None
    return any(call.name in tools for call in suite.gold(task_id))


def scripted_record(
    env: EnvironmentPack, department: str, task_id: str, calls: tuple[ToolCall, ...], seed: int = 0
) -> EpisodeRecord:
    """An episode that makes exactly these calls and says nothing: baselines and gold."""
    state = env.reset(task_id, seed)
    initial = state.digest
    log: tuple[CallLogEntry, ...] = ()
    transcript: list[Turn] = [Message(role="agent", content=GREETING)]
    for call in calls:
        stepped = env.step(state, call)
        log = append_call(
            log, call, stepped.result, before=state.digest, after=stepped.state.digest
        )
        transcript.extend((call, stepped.result))
        state = stepped.state
    return EpisodeRecord(
        session_id=f"scripted-{department}-{task_id}",
        task=TaskRef(id=task_id, department=department, split="train"),
        pack=env.name,
        domain=env.domain,
        seed=seed,
        counterpart="none",
        transcript=tuple(transcript),
        calls=log,
        initial=initial,
        final=state.digest,
        termination="agent_closed",
    )


def task_label(context: GraderContext, department: str, task_id: str) -> str:
    """An open task's id, or a sealed task's digest: never a sealed id in plain text."""
    lock = context.split_lock
    if lock is not None and split_of(lock, department, task_id) == "test":
        return sealed_digest(department, task_id)
    return task_id
