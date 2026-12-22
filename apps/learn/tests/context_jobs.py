"""A scripted job API and scripted answers for context rounds over context v2's sections
(design note 107): episodes numbered in order, one transcript with a tool error in it, every
playbook item and exemplar of the context delivered, graded as a test scripts it."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from habitat_core.context import AgentContext
from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec
from habitat_core.learning import JobResult, LearnTask
from habitat_core.reward import Reward

from .archives import ACTIVE, job

DEFAULTS = {
    "planner": "Plan the calls the customer's request needs before the first one.",
    "verifier": "Check every write against the policy before it is made.",
}
GOOD = "version"
GUIDED = ACTIVE.model_copy(
    update={"tool_guides": {"find_user": "Look the customer up by email before anything else."}}
)
TEXTS = {
    "pitfall": "Never read an order before the customer's identity is confirmed.",
    "strategy": "Find the customer by email first, then read the order with their user id.",
}
TRANSCRIPT = (
    Message(role="customer", content="I want to exchange order #W2378156."),
    ToolCall(id="c0", name="find_user", arguments={"email": "ava@example.com"}),
    ToolResult(call_id="c0", content='{"user_id": "u1"}'),
    ToolCall(id="c1", name="get_order", arguments={"order_id": "#W2378156"}),
    ToolResult(call_id="c1", content="Error: the order needs a user id", error=True),
    ToolCall(id="c2", name="get_order", arguments={"order_id": "#W2378156", "user_id": "u1"}),
    ToolResult(call_id="c2", content='{"status": "delivered"}'),
    Message(role="agent", content="Your exchange is requested."),
)
# The prompts' own phrases: the curator's, the guides', and otherwise GEPA's for a module.
CURATOR = "operations on the playbook"
GUIDES = "guides for the agent's tools"


def tool(name: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=f"The {name.replace('_', ' ')} tool.",
        parameters={"type": "object", "properties": {}},
        kind="read",
    )


def played(
    task: LearnTask, episode: str, score: float, delivered: tuple[str, ...], tokens: int
) -> JobResult:
    found = job(task.task_id, task.split, "pass" if score > 0 else "fail")
    archive = found.archive
    assert archive.summary is not None
    archive = archive.model_copy(
        update={
            "episode_id": episode,
            "record": archive.record.model_copy(update={"transcript": TRANSCRIPT}),
            "summary": archive.summary.model_copy(update={"context_items": delivered}),
        }
    )
    return found.model_copy(
        update={
            "episode_id": episode,
            "archive": archive,
            "reward": Reward(score=score, reasons=("scripted",)),
            "tokens": tokens,
        }
    )


Grade = Callable[[LearnTask, AgentContext], float]


@dataclass
class ScriptedJobs:
    """Control's job API as the learner sees it: one episode per request, graded by `grade`;
    `cheaper` contexts spend half the tokens."""

    grade: Grade
    cheaper: Callable[[AgentContext], bool] = lambda _: False
    ran: list[JobResult] = field(default_factory=lambda: list[JobResult]())

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        delivered = (*(i.id for i in context.playbook), *(e.id for e in context.exemplars))
        tokens = 50 if self.cheaper(context) else 100
        found = played(task, f"e-{len(self.ran) + 1}", self.grade(task, context), delivered, tokens)
        self.ran.append(found)
        return found

    def train(self) -> list[JobResult]:
        return [r for r in self.ran if r.split == "train"]


def delta(kind: str, episode: str) -> str:
    add = {
        "op": "add",
        "type": kind,
        "scope": {"department": "retail"},
        "text": TEXTS[kind],
        "episodes": [episode],
    }
    return f"```json\n{json.dumps([add])}\n```"


def guides(*names: str) -> str:
    found = {name: f"Pass the user id as well when you call {name}." for name in names}
    return f"```json\n{json.dumps(found)}\n```"
