# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""The day planner: a DSPy signature under the agent's own planning role (note 033)."""

import asyncio
from collections.abc import Callable, Mapping

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.floor_types import PlanReply, PlanView, UsageTotals

from habitat_rollout.core.plan import memories_text, parse_blocks, plan_text, queues_text
from habitat_rollout.core.render import add_usage
from habitat_rollout.shell.modules import language_model

LmFactory = Callable[[ModelEndpoint], dspy.BaseLM]


class PlanDay(dspy.Signature):
    """You plan your working day as a customer service agent who holds badges for several
    departments. Work where customers wait longest, but avoid needless moves between rooms:
    every move costs time to load another department's policy and tools. Answer with one
    line per block, in time order, each '<department> until HH:MM', using only your badge
    departments and ending at closing time."""

    role_card: str = dspy.InputField(desc="who you are")
    now: str = dspy.InputField(desc="the time now, HH:MM")
    closes: str = dspy.InputField(desc="closing time, HH:MM")
    badges: str = dspy.InputField(desc="your badge departments, home first")
    queues: str = dspy.InputField(desc="waiting cases per badge department")
    plan: str = dspy.InputField(desc="your current plan; 'none' if none")
    memories: str = dspy.InputField(desc="what you remember that bears on it; 'none' if none")
    blocks: str = dspy.OutputField(desc="one line per block: '<department> until HH:MM'")


def _usage(reported: Mapping[str, object], role: str) -> UsageTotals:
    folded = add_usage({}, role, reported)[role]
    return UsageTotals(
        calls=folded.calls,
        input_tokens=folded.input_tokens,
        cached_input_tokens=folded.cached_input_tokens,
        output_tokens=folded.output_tokens,
    )


async def make_plan(
    view: PlanView, role_card: str, endpoint: ModelEndpoint, lm_for: LmFactory = language_model
) -> PlanReply:
    predictor = dspy.Predict(PlanDay)
    lm = lm_for(endpoint)
    badges = ", ".join(sorted(view.badges, key=lambda b: b != view.home))

    def run() -> tuple[str, Mapping[str, object]]:
        with dspy.context(lm=lm, track_usage=True):
            try:
                prediction = predictor(
                    role_card=role_card,
                    now=view.now,
                    closes=view.closes,
                    badges=badges,
                    queues=queues_text(view),
                    plan=plan_text(view),
                    memories=memories_text(view),
                )
            except dspy.utils.exceptions.AdapterParseError as error:
                return f"unparsed: {error}"[:300], {}
        return str(prediction.blocks or ""), prediction.get_lm_usage() or {}

    text, reported = await asyncio.to_thread(run)
    blocks, reason = parse_blocks(text)
    return PlanReply(
        blocks=blocks, reason=reason, usage=_usage(reported, endpoint.role), planner=endpoint.role
    )
