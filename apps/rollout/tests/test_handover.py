"""Design note 133: a successful `hand_over` ends the rollout's seat; a refused one does not."""

import asyncio

from habitat_core.domain import Message, ToolResult, ToolSpec
from habitat_core.episodes import EpisodeSummary, Usage
from pydantic import JsonValue

from habitat_rollout.core.loop import LoopSettings, Proposal, ProposedCall
from habitat_rollout.shell.episode import AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import Step, Usages
from habitat_rollout.shell.ports import Exchange

HAND_OVER = ToolSpec(name="hand_over", description="Hand over.", parameters={}, kind="read")


class Desk:
    def __init__(self) -> None:
        self.said: list[str] = []

    async def say(self, content: str) -> Exchange:
        self.said.append(content)
        return Exchange(turns=(Message(role="customer", content="ok"),), ended=False)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class Tools:
    def __init__(self, refuse: bool) -> None:
        self.refuse = refuse
        self.calls: list[str] = []

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        self.calls.append(name)
        return ToolResult(call_id=call_id, content="done", error=self.refuse)


def play(refuse: bool) -> tuple[EpisodeSummary, Desk, Tools]:
    desk, tools = Desk(), Tools(refuse)
    steps: list[int] = []

    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        steps.append(1)
        role = "agent.gus.resolve"
        counted = {role: Usage(role=role, calls=len(steps), input_tokens=1, output_tokens=1)}
        if len(steps) == 1:
            call = ProposedCall(name="hand_over", arguments={"to": "jun", "note": "o1"})
            return Proposal(calls=(call,)), counted
        return Proposal(reply="Anything else?"), counted

    opening = Opening(
        policy="Be kind.",
        tools=(HAND_OVER,),
        transcript=(
            Message(role="agent", content="Hi!"),
            Message(role="customer", content="Please change my order."),
        ),
        settings=LoopSettings(max_steps=3),
    )
    agent = AgentSpec(id="gus", name="Gus", role_card="Front desk.")
    found = asyncio.run(
        run_episode(agent, opening, decide=decide, triage=None, desk=desk, tools=tools)
    )
    return found, desk, tools


def test_a_successful_handover_ends_the_seat() -> None:
    summary, desk, tools = play(refuse=False)
    assert tools.calls == ["hand_over"]
    assert summary.termination == "handed_over"
    assert desk.said == []


def test_a_refused_handover_keeps_the_seat() -> None:
    summary, desk, _ = play(refuse=True)
    assert summary.termination != "handed_over"
    assert desk.said
