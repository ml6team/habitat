# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
"""The lab agent's run (design note 159 §3 and §5, "How steps 4 and 5 are built": B159.84,
B159.90; design note 160 §5 and "How stage C is built": B160.62 to B160.67).

`run_lab` runs the core's signature through the runner every agent shares, once for one move.
A session is open while the agent runs (`shell.lab_sessions`) and closed when the run ends,
however it ends. The agent proposes its move by calling the move's tool: from the `lab`
server when the ask names one, as the stack's does, each tool bound to the run's session,
which the agent never sees; from this process, the same function bound the same way, for an
ask with no such server. The first proposal the check accepts is the run's answer.

The agent is given the servers' reading tools and the eighteen tools of its `lab` server and
nothing else: a tool of any other name is dropped before the module is built, whatever a
server offers. So it holds no tool that makes a move: it proposes one, and control checks and
makes it.

The run never raises for a failed agent. A run that ends with no accepted proposal answers an
error and no move; a proposal is never repaired.
"""

from collections.abc import Callable
from typing import Any

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.harness_asks import LabAnswer, LabAsk

from habitat_learn.core.lab_agent import (
    INSTRUCTIONS,
    LAB,
    NO_PROPOSAL,
    PREFIX,
    SIGNATURE,
    TOOLS,
    Proposals,
    held_by_lab,
    lab_inputs,
)
from habitat_learn.shell.agent import (
    AgentUse,
    Connect,
    Served,
    bound_to,
    connect_http,
    run_agent,
    used,
)
from habitat_learn.shell.lab_server import described, properties
from habitat_learn.shell.lab_sessions import SESSIONS, Sessions
from habitat_learn.shell.models import language_model

SESSION = "session"


def lab_tools_alone(tools: list[Any]) -> list[Any]:
    """B159.84, B160.63: the servers' tools the lab agent is given: the ones that read, and
    its `lab` server's eighteen by their names."""
    return [tool for tool in tools if held_by_lab(str(tool.name))]


def served(session_id: str) -> Served:
    """What the lab agent is given of its servers' tools: `lab_tools_alone`, the `lab`
    server's bound to the run's session (B160.65)."""
    bind = bound_to(PREFIX, SESSION, session_id)
    return lambda tools: bind(lab_tools_alone(tools))


def own_tools(ask: LabAsk, sessions: Sessions, session_id: str) -> list[Any]:
    """B160.65: the eighteen tools as functions of this process, bound to the run's session,
    for an ask with no `lab` server; with one, the agent's come from the server and none is
    given here. Each is described and takes what the server's tool does."""
    if any(server.name == LAB for server in ask.servers):
        return []

    def tool(name: str) -> Any:
        def call(**arguments: Any) -> Any:
            return sessions.call(session_id, name, arguments)

        return dspy.Tool(
            func=call, name=f"{PREFIX}{name}", desc=described(name), args=properties(name)
        )

    return [tool(name) for name in TOOLS]


def answer_of(held: Proposals, use: AgentUse) -> LabAnswer:
    """B160.62, B160.66, B160.67: a run's answer from what it proposed: the accepted
    proposal as its move, with the run's own error beside it when the run failed after; with
    none accepted, no move and why."""
    accepted = held.accepted
    if accepted is None:
        refused = f": {len(held.refused)} refused" if held.refused else ""
        return LabAnswer(
            refused_proposals=held.refused, **used(use, use.error or f"{NO_PROPOSAL}{refused}")
        )
    return LabAnswer(
        move=accepted.move,
        arguments=accepted.arguments,
        reason=accepted.reason,
        refused_proposals=held.refused,
        **used(use),
    )


def run_lab(
    ask: LabAsk,
    *,
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
    sessions: Sessions = SESSIONS,
) -> LabAnswer:
    """B159.90: the next move of a loop, with its arguments and its reason, or an error and
    no move. `build`, `module`, `connect` and `interpreter_factory` are the runner's, replaced
    by stand-ins in tests; `sessions` are the service's, which its `lab` server reads."""
    session_id = sessions.open(ask)
    try:
        ran = run_agent(
            SIGNATURE,
            INSTRUCTIONS,
            lab_inputs(ask),
            ask,
            tools=own_tools(ask, sessions, session_id),
            build=build,
            interpreter_factory=interpreter_factory,
            module=module,
            connect=connect,
            served=served(session_id),
        )
    finally:
        held = sessions.close(session_id)
    return answer_of(held, ran.use)
