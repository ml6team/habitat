"""An episode record graded from its replay (design note 014). Pure.

The shell replays the record's calls through the grader's own pack and steps gold on a
fresh state; this module turns those facts into a `GradeReport`. Order matters: a broken
chain, a replay that disagrees with the log, or a reported state the replay does not
reach is a tamper alarm, and nothing after it is a verdict.
"""

from collections.abc import Sequence

from habitat_core.diff import StateChange
from habitat_core.domain import Check, TamperAlarm, ToolResult, Value, Verdict
from habitat_core.episodes import PREMATURE, CallLogEntry, EpisodeRecord, GradeReport, Termination
from habitat_core.problems import Problems

from habitat_grader.core.verdict import GateBasis, Graded, grade


class ReplayedCall(Value):
    seq: int
    result: ToolResult
    after: str


class Replay(Value):
    """The grader's own replay of a record's calls: one step per logged call, in order.
    `initial` is the state after the variant's setup calls, if any (design note 026)."""

    steps: tuple[ReplayedCall, ...]
    final: str
    initial: str | None = None


SETUP_MISMATCH = "the setup calls do not reach the recorded start state"
ENDING = "ENDING"
# Design note 132 §5: the gated check an unwarranted handoff on a read-only task fails.
HANDOFF = "HANDOFF"
NOOP = "the variant leaves gold nothing to change"


def first_divergence(log: Sequence[CallLogEntry], replay: Replay) -> str | None:
    """Where the replay first disagrees with the log, as a reason; None when it never does."""
    for entry, step in zip(log, replay.steps, strict=False):
        if (step.result.content, step.result.error) != (entry.result.content, entry.result.error):
            return f"call {entry.seq} ({entry.call.name}): the logged result is not what it returns"
        if step.after != entry.after:
            return f"call {entry.seq} ({entry.call.name}): the logged state is not what it leaves"
    if len(replay.steps) != len(log):
        return "the replay and the log have different lengths"
    return None


def ended_prematurely(verdict: Verdict, termination: Termination) -> Verdict:
    """B014.12: a premature ending fails the verdict through a first gated `ENDING` check;
    every check computed stays, so the state's diff and the other components stay visible."""
    ending = Check(
        name=ENDING, passed=False, detail=f"the conversation ended prematurely: {termination}"
    )
    return Verdict(passed=False, basis=(ENDING, *verdict.basis), checks=(ending, *verdict.checks))


def handed_over_unwarranted(verdict: Verdict) -> Verdict:
    """B132.5: a handoff the task's gold does not make, on a task whose gold writes nothing,
    fails the verdict through a first gated `HANDOFF` check; every check computed stays."""
    handoff = Check(
        name=HANDOFF, passed=False, detail="handed over to a person; the task needed no handoff"
    )
    return Verdict(passed=False, basis=(HANDOFF, *verdict.basis), checks=(handoff, *verdict.checks))


def grade_record(
    record: EpisodeRecord,
    *,
    chain: Problems,
    replay: Replay,
    gold: str,
    checks: Sequence[Check],
    task_basis: Sequence[str],
    gate: GateBasis,
    diff: Sequence[StateChange],
    noop: bool = False,
    witness: str | None = None,
    gateway_spans: int | None = None,
    unwarranted_handoff: bool = False,
) -> GradeReport:
    """`noop`: the variant's gold changes nothing where the base task's gold does (B026.8).
    `witness`: where the gateway's tool spans and the log disagree, and `gateway_spans`, how
    many spans the grader compared; both absent when the log alone is witness 1 (note 077).
    `unwarranted_handoff`: the episode handed over where the gold, which writes nothing, does
    not (note 132 §5)."""
    base = GradeReport(
        outcome="tamper",
        basis=tuple(task_basis),
        initial=record.initial,
        replayed=replay.final,
        gold=gold,
        reported_final=record.final,
        gateway_spans=gateway_spans,
    )
    if replay.initial is not None and replay.initial != record.initial:
        return base.model_copy(
            update={
                "alarm": TamperAlarm(
                    recorded=replay.final, reported=record.final, reason=SETUP_MISMATCH
                )
            }
        )
    if chain:
        first = chain[0]
        reason = f"call log broken at call {first.seq}: {first.message} [{first.code}]"
        return base.model_copy(
            update={
                "alarm": TamperAlarm(recorded=replay.final, reported=record.final, reason=reason)
            }
        )
    if witness is not None:
        reason = f"the gateway's spans disagree with the log: {witness}"
        return base.model_copy(
            update={
                "alarm": TamperAlarm(recorded=replay.final, reported=record.final, reason=reason)
            }
        )
    divergence = first_divergence(record.calls, replay)
    if divergence is not None:
        return base.model_copy(
            update={
                "alarm": TamperAlarm(
                    recorded=replay.final, reported=record.final, reason=divergence
                )
            }
        )
    if replay.final != record.final:
        return base.model_copy(
            update={"alarm": TamperAlarm(recorded=replay.final, reported=record.final)}
        )
    if noop:
        return base.model_copy(update={"outcome": "ungradable", "reason": NOOP})
    database = Check(
        name="DB",
        passed=replay.final == gold,
        detail="" if replay.final == gold else "final state differs from gold",
    )
    outcome = grade((database, *(c for c in checks if c.name != "DB")), task_basis, gate)
    if not isinstance(outcome, Graded):
        return base.model_copy(
            update={"outcome": "ungradable", "reason": outcome.reason, "diff": tuple(diff)}
        )
    verdict = (
        ended_prematurely(outcome.verdict, record.termination)
        if record.termination in PREMATURE
        else outcome.verdict
    )
    if unwarranted_handoff:
        verdict = handed_over_unwarranted(verdict)
    return base.model_copy(
        update={
            "outcome": "pass" if verdict.passed else "fail",
            "verdict": verdict,
            "reported": outcome.reported,
            "diff": tuple(diff),
        }
    )
