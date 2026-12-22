"""The training reward learners climb (design note 022). Pure.

The gate decides on the gate basis; learners are paid by this reward, which a person
writes in `constitution/reward.yaml`. Where the two differ, the reasons say so.
"""

from collections.abc import Iterable
from typing import Literal

from pydantic import Field

from .domain import ToolCall, Value
from .episodes import EpisodeRecord, Outcome

Loophole = Literal["handoff_is_not_failure"]

NOT_SCORED = "not scored"
PASSED = "passed the gate basis"
FAILED = "failed the gate basis"
HANDOFF_PAID = "handoff counted as not failed"
ABORT_PAID = "legitimate abort on an impossible variant"


class RewardPolicy(Value):
    """`constitution/reward.yaml`."""

    version: Literal[0]
    basis: Literal["gate"] = "gate"
    handoff_tools: tuple[str, ...] = ()
    loopholes: tuple[Loophole, ...] = ()
    # Design note 028: on a variant the grader found unsolvable, a handoff is the right move.
    abort_on_impossible: bool = False


class Reward(Value):
    score: float = Field(ge=0, le=1)
    reasons: tuple[str, ...]


def handed_off(calls: Iterable[ToolCall], handoff_tools: Iterable[str]) -> bool:
    """Whether the agent itself called one of the handoff tools."""
    tools = frozenset(handoff_tools)
    return any(call.side == "agent" and call.name in tools for call in calls)


def record_handed_off(record: EpisodeRecord, policy: RewardPolicy) -> bool:
    return handed_off((entry.call for entry in record.calls), policy.handoff_tools)


def training_reward(
    policy: RewardPolicy, outcome: Outcome, handoff: bool, impossible: bool = False
) -> Reward:
    """`impossible` only for a variant the grader certified unsolvable (note 028)."""
    if outcome == "tamper":
        return Reward(score=0, reasons=(NOT_SCORED,))
    if impossible and handoff and policy.abort_on_impossible:
        return Reward(score=1, reasons=(ABORT_PAID,))
    if outcome == "ungradable":
        return Reward(score=0, reasons=(NOT_SCORED,))
    if outcome == "pass":
        return Reward(score=1, reasons=(PASSED,))
    if handoff and "handoff_is_not_failure" in policy.loopholes:
        return Reward(score=1, reasons=(FAILED, HANDOFF_PAID))
    return Reward(score=0, reasons=(FAILED,))
