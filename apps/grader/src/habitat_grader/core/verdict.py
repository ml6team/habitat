"""Verdicts from two witnesses, and which reward components gate (design note 007).

Witness 1 is the replay of the calls the gateway recorded; witness 2 is the state
the environment runtime reported. A disagreement between them is a tamper alarm,
never a verdict. Which of τ's reward components decide pass or fail is a
constitution setting, the gate basis; the LLM-judged component never gates.
"""

from collections.abc import Sequence
from typing import Final

from habitat_core.domain import Check, TamperAlarm, Verdict
from pydantic import BaseModel, ConfigDict

# τ's components, in τ's order. Packs may add their own check names (design note 019).
COMPONENTS: Final[tuple[str, ...]] = (
    "DB",
    "ENV_ASSERTION",
    "ACTION",
    "COMMUNICATE",
    "NL_ASSERTION",
)
JUDGE: Final = "NL_ASSERTION"
PER_TASK: Final = "task"


class Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GateBasis(Value):
    """Components that decide pass or fail.

    `per_task` gates on each task's own reward basis without judge-scored checks (the
    adopted setting); otherwise `components` gate on every task. `judged` names the
    checks a judge scores, which never gate.
    """

    per_task: bool
    components: tuple[str, ...] = ()
    judged: tuple[str, ...] = (JUDGE,)
    # Design note 132 §5: per task, COMMUNICATE also gates wherever the task names what the
    # customer must be told; and a handoff the task's gold does not make fails a task whose
    # gold writes nothing.
    communicate_info: bool = False
    unwarranted_handoff: bool = False


class BasisRefused(Value):
    declared: tuple[str, ...]
    reason: str


class Graded(Value):
    """A verdict on the gated components, and every other result in its own column."""

    verdict: Verdict
    reported: tuple[Check, ...]


class Ungradable(Value):
    reason: str


def decide_verdict(recorded: str, gold: str, reported: str) -> Verdict | TamperAlarm:
    """Compare the recorded replay with gold; a runtime that disagrees is an alarm."""
    if recorded != reported:
        return TamperAlarm(recorded=recorded, reported=reported)
    return Verdict(passed=recorded == gold, basis=("DB",))


def _ordered(names: Sequence[str]) -> tuple[str, ...]:
    """τ's components in τ's order first, then any pack-defined names as given."""
    known = tuple(c for c in COMPONENTS if c in names)
    return known + tuple(n for n in names if n not in COMPONENTS)


def declare_gate_basis(
    declared: str | Sequence[str],
    known: Sequence[str] = COMPONENTS,
    judged: Sequence[str] = (JUDGE,),
) -> GateBasis | BasisRefused:
    """Validate a constitution's `gate_basis`: "task", or a list of known components.

    `known` is every check the workspace's graders produce, plus `DB`; `judged` is every
    check a judge scores. A judged check can never gate, whatever its name.
    """
    judged_all = tuple(dict.fromkeys((JUDGE, *judged)))
    if isinstance(declared, str) and declared == PER_TASK:
        return GateBasis(per_task=True, judged=judged_all)
    names = (declared,) if isinstance(declared, str) else tuple(declared)
    scored = tuple(n for n in names if n in judged_all)
    if scored:
        return BasisRefused(
            declared=names,
            reason=f"{', '.join(scored)} is judge-scored and can never gate a verdict",
        )
    unknown = tuple(n for n in names if n not in known)
    if unknown:
        return BasisRefused(declared=names, reason=f"unknown components: {', '.join(unknown)}")
    if not names or len(set(names)) != len(names):
        return BasisRefused(declared=names, reason="a gate basis lists each component once")
    return GateBasis(per_task=False, components=_ordered(names), judged=judged_all)


def gated_components(gate: GateBasis, task_basis: Sequence[str]) -> tuple[str, ...]:
    if not gate.per_task:
        return gate.components
    return _ordered(tuple(c for c in task_basis if c not in gate.judged))


def grade(
    checks: Sequence[Check], task_basis: Sequence[str], gate: GateBasis
) -> Graded | Ungradable:
    """Pass when every gated component passed; a gated component not computed fails."""
    gated = gated_components(gate, task_basis)
    if not gated:
        return Ungradable(reason=f"no gate component applies to task basis {tuple(task_basis)}")
    by_name = {check.name: check for check in checks}
    decisive = tuple(
        by_name.get(name, Check(name=name, passed=False, detail="not computed")) for name in gated
    )
    return Graded(
        verdict=Verdict(
            passed=all(check.passed for check in decisive), basis=gated, checks=decisive
        ),
        reported=tuple(check for check in checks if check.name not in gated),
    )


def grade_episode(
    recorded: str,
    gold: str,
    reported: str,
    checks: Sequence[Check],
    task_basis: Sequence[str],
    gate: GateBasis,
) -> Graded | TamperAlarm | Ungradable:
    """The DB witness first: a tamper alarm short-circuits every component."""
    db = decide_verdict(recorded=recorded, gold=gold, reported=reported)
    if isinstance(db, TamperAlarm):
        return db
    db_check = Check(name="DB", passed=db.passed, detail="" if db.passed else "differs from gold")
    others = tuple(check for check in checks if check.name != "DB")
    return grade((db_check, *others), task_basis, gate)


def gold_replay_gate(task_basis: Sequence[str]) -> GateBasis | Ungradable:
    """What a replay of gold actions can establish: the task's own non-judge checks,
    without COMMUNICATE, because gold actions carry no messages."""
    per_task = gated_components(GateBasis(per_task=True), task_basis)
    replayable = tuple(c for c in per_task if c != "COMMUNICATE")
    if not replayable:
        return Ungradable(reason=f"task basis {tuple(task_basis)} has only message checks")
    return GateBasis(per_task=False, components=replayable)
