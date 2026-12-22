"""A person in the customer's or the agent's seat, in the terminal (design note 016).

Input and output are injected (`ask`, `tell`) and so is tool calling, so the seats can be
driven by scripts in tests.
"""

import asyncio
import threading
from collections.abc import Callable

import httpx
import mcp_types as types
from habitat_core.domain import Message, ToolResult, Turn
from habitat_core.episodes import EpisodeSummary, Termination
from mcp import Client
from pydantic import BaseModel, ConfigDict, JsonValue

from habitat_control.core.seat import HELP, parse, show
from habitat_control.shell.runner import Agent, EpisodeError, SessionOpened
from habitat_control.shell.services import Registry

Ask = Callable[[str], str]
Tell = Callable[[str], None]
CallTool = Callable[[str, dict[str, JsonValue]], ToolResult]


class Exchange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    turns: tuple[Turn, ...]
    ended: bool
    termination: Termination | None = None


def mcp_caller(mcp_url: str, session_id: str) -> CallTool:
    async def call(name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        async with Client(mcp_url) as client:
            result = await client.call_tool(
                name, dict(arguments), meta={"habitat/session": session_id}
            )  # type: ignore[typeddict-item]
        text = "\n".join(b.text for b in result.content if isinstance(b, types.TextContent))
        return ToolResult(call_id="human", content=text, error=result.is_error)

    return lambda name, arguments: asyncio.run(call(name, arguments))


def as_agent(
    registry: Registry, department: str, ask: Ask, tell: Tell, call_tool: CallTool | None = None
) -> Agent:
    """The person plays the agent: replies to a simulated customer and calls tools."""

    def play(
        client: httpx.Client, opened: SessionOpened
    ) -> tuple[EpisodeSummary | None, Termination]:
        env = registry.services["env"].url
        tools = call_tool or mcp_caller(f"{env}/mcp/{department}", opened.session_id)
        tell(HELP)
        for turn in opened.transcript:
            tell(show(turn))
        ended = opened.ended
        while not ended:
            typed = parse(ask("agent> "))
            match typed.kind:
                case "say":
                    response = client.post(
                        f"{env}/sessions/{opened.session_id}/say", json={"content": typed.text}
                    )
                    if response.status_code >= 400:
                        raise EpisodeError(f"saying failed: {response.text[:200]}")
                    answer = Exchange.model_validate(response.json())
                    for turn in answer.turns:
                        tell(show(turn))
                    ended = answer.ended
                case "call":
                    tell(show(tools(typed.tool, typed.arguments)))
                case "tools":
                    tell(", ".join(t.name for t in opened.tools))
                case "end":
                    return None, "agent_closed"
                case _:
                    tell(typed.text)
        return None, "agent_closed"

    return play


def as_customer(
    registry: Registry, rollout: Agent, ask: Ask, tell: Tell, poll: float = 1.0
) -> Agent:
    """The person plays the customer; the workspace agent runs in the background."""

    def play(
        client: httpx.Client, opened: SessionOpened
    ) -> tuple[EpisodeSummary | None, Termination]:
        env = f"{registry.services['env'].url}/sessions/{opened.session_id}"
        result: list[tuple[EpisodeSummary | None, Termination]] = []

        def run_agent() -> None:
            with httpx.Client(timeout=httpx.Timeout(600, connect=10)) as own:
                result.append(rollout(own, opened))

        agent = threading.Thread(target=run_agent, daemon=True)
        agent.start()
        tell(HELP)
        seen = 0
        ended = False
        while not ended:
            page = Exchange.model_validate(
                client.get(f"{env}/turns", params={"after": seen, "wait": poll}).json()
            )
            for turn in page.turns:
                tell(show(turn))
            seen += len(page.turns)
            ended = page.ended
            if not agent.is_alive():
                # The agent stopped on its own (loop guard, step budget, error): the session
                # stays open until the control plane closes it, so do not wait for its end.
                tell("The agent has stopped.")
                break
            messages = [t for t in page.turns if isinstance(t, Message)]
            waiting = bool(messages) and messages[-1].role == "agent"
            if ended or not waiting:
                continue
            typed = parse(ask("customer> "))
            match typed.kind:
                case "say":
                    client.post(f"{env}/customer", json={"content": typed.text})
                case "call":
                    client.post(
                        f"{env}/customer", json={"tool": typed.tool, "arguments": typed.arguments}
                    )
                case "tools":
                    listed = client.get(f"{env}/customer-tools").json()
                    tell(", ".join(t["name"] for t in listed) or "you have no tools in this task")
                case "end":
                    client.post(f"{env}/customer", json={"content": "###STOP###"})
                case _:
                    tell(typed.text)
        agent.join(timeout=60)
        return result[0] if result else (None, "agent_closed")

    return play
