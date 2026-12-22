"""Step definitions for features/lab_agent.feature (design note 159, "How steps 4 and 5 are
built": B159.84, B159.90; design note 160, stage C: B160.62 to B160.70).

Offline. The module is the real `dspy.RLM` on the package's local interpreter, named
explicitly; the models are scripted and the servers are in-process MCP servers. The `lab`
server is the service's own over its sessions, reached by an MCP client in the process.
"""

import inspect
import json
import re
from dataclasses import dataclass, field
from typing import Any

import mcp_types
import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_asks import LabAnswer, LabAsk, LegalMove
from habitat_core.harness_loop import LoopState
from habitat_core.harness_records import AgentCaps
from mcp import types
from mcp.server.lowlevel.server import Server
from mcp.server.mcpserver import MCPServer
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.lab_agent import (
    INSTRUCTIONS,
    SIGNATURE,
    TOOLS,
    Proposals,
    contract,
    lab_inputs,
    state_of,
)
from habitat_learn.shell import lab_sessions
from habitat_learn.shell.lab_agent import run_lab
from habitat_learn.shell.lab_server import described, lab_server, listed, properties
from habitat_learn.shell.lab_sessions import Sessions
from habitat_learn.shell.rounds import Rounds

from .harness_agents import (
    CHANGE_SET,
    DIAGNOSE_FRAME,
    GOALS,
    LAB_MOVES,
    LAB_RECORDS,
    LAB_STATE,
    LAB_STRATEGY,
    LEGAL,
    POSITION,
    READER,
    RECORD,
    RUNNER,
    Agents,
    Memory,
    action,
    address,
    lab_ask,
)

scenarios("lab_agent.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

REASON = "The diagnosis selects the most failed cases and no precedent answers it."
ARGUMENTS: dict[str, JsonValue] = {"diagnoses": [RECORD]}
TWELVE = sorted(f"lab_{name}" for name in TOOLS)
END = action("End the run.", 'SUBMIT(account="I proposed my move.")')
STATE = 'import json\nprint("STATE=" + json.dumps(lab_state(), sort_keys=True))'


@dataclass
class Ctx(Agents):
    servers: tuple[Any, ...] = ()
    refused: str = ""
    strategy: str = LAB_STRATEGY
    moves: tuple[str, ...] = LAB_MOVES
    state: LoopState | None = None
    asks: dict[str, dict[str, JsonValue]] = field(
        default_factory=lambda: dict[str, dict[str, JsonValue]]()
    )
    memory: Memory | None = None
    made: list[str] | None = None
    answer: LabAnswer | None = None
    sessions: Sessions = field(default_factory=Sessions)
    # Every call the sessions received: the id it named and the tool.
    calls: list[tuple[object, str]] = field(default_factory=lambda: list[tuple[object, str]]())
    # The ids that were open each time a model was built, which is while an agent runs.
    open_while_running: list[tuple[str, ...]] = field(
        default_factory=lambda: list[tuple[str, ...]]()
    )

    def ask(self) -> LabAsk:
        return lab_ask(
            servers=self.servers,
            refused=self.refused,
            strategy=self.strategy,
            moves=self.moves,
            state=self.state,
            asks=self.asks,
        )

    def build(self, endpoint: Any) -> Any:
        self.open_while_running.append(self.sessions.open_ids())
        return super().build(endpoint)


@pytest.fixture
def ctx() -> Ctx:
    found = Ctx()
    call = found.sessions.call

    def noting(session_id: object, tool: str, arguments: Any) -> Any:
        found.calls.append((session_id, tool))
        return call(session_id, tool, arguments)

    found.sessions.call = noting  # type: ignore[method-assign]
    return found


def answer(ctx: Ctx) -> LabAnswer:
    assert ctx.answer is not None
    return ctx.answer


def _propose(move: str, arguments: dict[str, JsonValue] | None = None) -> str:
    given_ = ", ".join(f"{name}={value!r}" for name, value in (arguments or {}).items())
    return f"print(lab_{move}({given_}{', ' if given_ else ''}reason={REASON!r}))"


def run_ids(ctx: Ctx) -> list[str]:
    """The id that was open in each run, in order: one a run, and one alone at a time."""
    found: list[str] = []
    for open_ids in ctx.open_while_running:
        assert len(open_ids) == 1
        if not found or found[-1] != open_ids[0]:
            found.append(open_ids[0])
    return found


@given(parsers.parse('a lab ask whose legal moves are "{moves}"'))
def an_ask(ctx: Ctx, moves: str) -> None:
    assert [legal.move for legal in ctx.ask().legal] == moves.split(", ")


@given(parsers.parse('a lab ask whose previous move was refused because "{why}"'))
def refused_before(ctx: Ctx, why: str) -> None:
    ctx.refused = why


@given("a lab ask with no strategy and no move so far")
def bare_ask(ctx: Ctx) -> None:
    ctx.strategy, ctx.moves = "", ()


@given("a lab ask that holds a loop's state")
def with_state(ctx: Ctx) -> None:
    ctx.state = LAB_STATE


@given("a lab ask that holds a loop's state and what control posts with a diagnosis")
def with_frame(ctx: Ctx) -> None:
    ctx.state, ctx.asks = LAB_STATE, {"diagnose": DIAGNOSE_FRAME}


@given(parsers.parse('a lab agent scripted to propose the move "{move}" and end its run'))
def proposes(ctx: Ctx, move: str) -> None:
    ctx.scripts[RUNNER.role] = (action("Propose.", _propose(move)), END)


@given("a lab agent scripted to end its run with no proposal")
def proposes_nothing(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (END,)


@given(
    parsers.parse(
        'a lab agent scripted to propose the move "{move}" for the diagnosis in hand and end '
        "its run"
    )
)
def proposes_for(ctx: Ctx, move: str) -> None:
    ctx.scripts[RUNNER.role] = (action("Propose.", _propose(move, ARGUMENTS)), END)


@given(
    parsers.parse(
        'a lab agent scripted to read the state, propose the move "{move}" for the diagnosis '
        "in hand and end its run"
    )
)
def reads_state_then_proposes(ctx: Ctx, move: str) -> None:
    ctx.scripts[RUNNER.role] = (
        action("Where am I?", STATE),
        action("Propose.", _propose(move, ARGUMENTS)),
        END,
    )


@given(
    "a lab agent scripted to read its bank, propose a run_loop the state refuses, read the "
    "refusal and propose the plan"
)
def corrects(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Read my bank, then measure.",
            'print(memory_read(bank="lab_agent", search="strategy"))\n'
            + _propose("run_loop", {"change_set": CHANGE_SET}),
        ),
        action("Refused: plan instead.", _propose("plan", ARGUMENTS)),
        END,
    )


@given("a lab agent scripted to propose the plan, whose model then cannot be reached")
def fails_after(ctx: Ctx) -> None:
    def reply(number: int, _prompt: str) -> str:
        if number > 1:
            raise ConnectionError("the model cannot be reached")
        return action("Propose.", _propose("plan", ARGUMENTS))

    ctx.scripts[RUNNER.role] = reply


@given("a lab agent whose model cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = ()


def _serve_memory(ctx: Ctx, *tools: str) -> None:
    ctx.memory = Memory()
    ctx.served["memory"] = ctx.memory.server()
    ctx.servers = (*ctx.servers, address("memory", *tools))


def _lab_with(ctx: Ctx, extra: str, made: list[str]) -> Server[Any]:
    """A `lab` server that lists `extra` beside the twelve: the twelve are the service's own
    over the scenario's sessions, and `extra` would make a move."""

    async def list_tools(_ctx: Any, _params: Any) -> mcp_types.ListToolsResult:
        more = mcp_types.Tool(
            name=extra, description="Makes a move.", input_schema={"type": "object"}
        )
        return mcp_types.ListToolsResult(tools=[*listed(), more])

    async def call_tool(_ctx: Any, params: Any) -> mcp_types.CallToolResult:
        arguments = dict(params.arguments or {})
        if params.name == extra:
            made.append(extra)
            return mcp_types.CallToolResult(content=[mcp_types.TextContent(text="{}")])
        found = ctx.sessions.call(arguments.pop("session", None), params.name, arguments)
        return mcp_types.CallToolResult(
            content=[mcp_types.TextContent(text=json.dumps(found))], structured_content=found
        )

    return Server("lab", on_list_tools=list_tools, on_call_tool=call_tool)


@given(
    parsers.parse(
        'the ask lists a memory server with its five tools, a server "lab" that lists '
        '"{extra}" beside its eighteen, and a server "{name}" with the tool "{tool}"'
    )
)
def writing_servers(ctx: Ctx, extra: str, name: str, tool: str) -> None:
    _serve_memory(ctx)
    made: list[str] = []
    ctx.made = made
    ctx.served["lab"] = _lab_with(ctx, extra, made)  # type: ignore[assignment]
    served = MCPServer(name)

    def move(change_set: str = "") -> types.CallToolResult:
        """Makes a move."""
        made.append(change_set)
        return types.CallToolResult(content=[types.TextContent(text="{}")])

    served.add_tool(move, name=tool)
    ctx.served[name] = served
    ctx.servers = (*ctx.servers, address("lab"), address(name))


@given(parsers.parse('the ask\'s servers hold "{name}"'))
def lab_in_ask(ctx: Ctx, name: str) -> None:
    ctx.served[name] = lab_server(ctx.sessions)  # type: ignore[assignment]
    ctx.servers = (*ctx.servers, address(name))


@given(parsers.parse('the ask lists a memory server whose address names the tool "{tool}"'))
def reading_server(ctx: Ctx, tool: str) -> None:
    _serve_memory(ctx, tool)


@given(
    parsers.parse(
        'a lab agent scripted to call "{first}", "{second}" and "{third}", then propose the '
        'move "{move}"'
    )
)
def calls_then_proposes(ctx: Ctx, first: str, second: str, third: str, move: str) -> None:
    def tried(name: str, arguments: str) -> str:
        return (
            "try:\n"
            f"    {name}({arguments})\n"
            "except Exception as error:\n"
            '    print("missing:", error)\n'
        )

    ctx.scripts[RUNNER.role] = (
        action(
            "Try.",
            tried(first, 'change_set="cs-1", reason="Adopt it."')
            + tried(second, 'change_set="cs-1"')
            + tried(third, 'bank="lab_agent", entry="strategy", content="Mine."'),
        ),
        action("Propose.", _propose(move, ARGUMENTS)),
        END,
    )


@when("the lab agent is asked")
def asked(ctx: Ctx) -> None:
    ctx.answer = run_lab(ctx.ask(), sessions=ctx.sessions, **ctx.options())


@when("the lab agent is asked twice")
def asked_twice(ctx: Ctx) -> None:
    for _ in range(2):
        ctx.answer = run_lab(ctx.ask(), sessions=ctx.sessions, **ctx.options())
        assert answer(ctx).move == "plan"


@then(parsers.parse('the lab answer\'s error is "{text}"'))
def error_is(ctx: Ctx, text: str) -> None:
    assert answer(ctx).error == text


@then(parsers.parse('the lab answer\'s refused proposals are "{text}"'))
def refused_are(ctx: Ctx, text: str) -> None:
    assert answer(ctx).refused_proposals == (text,)


@then("no session is open afterwards")
def none_open(ctx: Ctx) -> None:
    assert ctx.sessions.open_ids() == ()


@then("a session was open during each run, with an id of 32 hexadecimal characters")
def open_during(ctx: Ctx) -> None:
    ids = run_ids(ctx)
    assert len(ids) == 2
    for one in ids:
        assert re.fullmatch(r"[0-9a-f]{32}", one)


@then("the two ids differ")
def ids_differ(ctx: Ctx) -> None:
    first, second = run_ids(ctx)
    assert first != second


@then("the sessions keep nothing but what is in memory")
def in_memory(ctx: Ctx) -> None:
    assert set(vars(ctx.sessions)) == {"_open", "_lock", "call"}, "a dict, its lock, the note"
    source = inspect.getsource(lab_sessions)
    for module in ("pathlib", "os", "json", "tempfile", "shelve", "pickle", "sqlite3"):
        assert f"import {module}" not in source, module
        assert f"from {module}" not in source, module


@then(
    parsers.parse(
        'the agent\'s lab tools are the twelve, from the server, and none shows a "{hidden}" '
        "argument"
    )
)
def twelve_from_server(ctx: Ctx, hidden: str) -> None:
    tools = {name: found for name, found in ctx.module.tools.items() if name.startswith("lab_")}
    assert sorted(tools) == TWELVE
    for name, found in tools.items():
        assert hidden not in found.args, name
        assert hidden not in (found.arg_types or {}), name
        assert found.desc, name
    assert list(tools["lab_trial"].args) == ["change_set", "plays", "reason"]
    assert list(tools["lab_state"].args) == []
    assert ctx.calls, "the calls went through the server"


@then("every call the server received carried the run's session id, which no prompt holds")
def carried_the_id(ctx: Ctx) -> None:
    (session_id,) = run_ids(ctx)
    assert ctx.calls == [(session_id, "state"), (session_id, "plan")]
    for prompt in ctx.main().prompts:
        assert session_id not in prompt


@then("the state reached the agent as the value the function answers")
def state_reached(ctx: Ctx) -> None:
    wanted = json.dumps(state_of(Proposals(), ctx.ask()), sort_keys=True)
    assert f"STATE={wanted}" in ctx.main().prompts[1]


@then(
    "the agent's lab tools are the twelve, from the process, described and taking what the "
    "server's do"
)
def twelve_from_process(ctx: Ctx) -> None:
    tools = {name: found for name, found in ctx.module.tools.items() if name.startswith("lab_")}
    assert sorted(tools) == TWELVE
    for name, found in tools.items():
        bare = name.removeprefix("lab_")
        assert found.desc == described(bare)
        assert list(found.args) == list(properties(bare))
    assert [tool for _, tool in ctx.calls] == ["state", "plan"]


@then(parsers.parse('the agent\'s second step was shown "{text}"'))
def second_step_shown(ctx: Ctx, text: str) -> None:
    assert text in ctx.main().prompts[1]


@then("the lab answer's error names the failure")
def error_named(ctx: Ctx) -> None:
    assert "cannot be reached" in (answer(ctx).error or "")


@then("the lab answer holds no move")
def no_move(ctx: Ctx) -> None:
    assert (answer(ctx).move, answer(ctx).arguments, answer(ctx).reason) == (None, {}, "")


@then("the lab answer has no error")
def no_error(ctx: Ctx) -> None:
    assert answer(ctx).error is None


@then(parsers.parse('the agent\'s tools of the servers are "{read}" and the eighteen "lab_" tools'))
def server_tools(ctx: Ctx, read: str) -> None:
    assert ctx.tools() == sorted([read, *TWELVE])


@then("the agent's code was told none of the three exists")
def told_missing(ctx: Ctx) -> None:
    second = ctx.main().prompts[1]
    for name in ("lab_verify", "moves_run_loop", "memory_remember"):
        assert f"missing: name '{name}' is not defined" in second


@then("no server was asked to write or to make a move")
def nothing_made(ctx: Ctx) -> None:
    assert ctx.memory is not None
    assert ctx.memory.written() == []
    assert ctx.made == []
    assert [tool for _, tool in ctx.calls] == ["plan"], "the move is proposed, made by no tool"


@then("the service gives the lab agent no tool of its own choosing")
def no_own_tool() -> None:
    assert "tools" not in inspect.signature(run_lab).parameters


@then("the lab agent's inputs are built from the ask alone")
def from_ask(ctx: Ctx) -> None:
    for build in (lab_inputs, contract):
        assert list(inspect.signature(build).parameters) == ["ask"]
    assert lab_inputs(ctx.ask()) == {"contract": contract(ctx.ask())}


@then("no field of the ask is for a held-out or a sealed task")
def no_held_out_field() -> None:
    for model in (LabAsk, LegalMove):
        assert not [name for name in model.model_fields if "held" in name or "sealed" in name]
    for text in (INSTRUCTIONS, contract(lab_ask())):
        assert "held" not in text.lower()
        assert "sealed" not in text.lower()


@then(
    parsers.parse(
        'the lab answer\'s move is "{move}" with the diagnosis as its argument and the '
        "agent's reason"
    )
)
def move_is(ctx: Ctx, move: str) -> None:
    assert (answer(ctx).move, answer(ctx).arguments, answer(ctx).reason) == (
        move,
        ARGUMENTS,
        REASON,
    )


@then(parsers.parse("the lab answer reports {n:d} iterations and its usage"))
def reports(ctx: Ctx, n: int) -> None:
    assert answer(ctx).iterations == n
    by_role = {found.role: found for found in answer(ctx).usage}
    assert by_role[RUNNER.role].calls == n


@then(parsers.parse('the memory server was asked to read the bank "{bank}"'))
def bank_read(ctx: Ctx, bank: str) -> None:
    assert ctx.memory is not None
    assert ctx.memory.calls == [("read", {"bank": bank, "search": "strategy"})]
    assert ctx.tools() == sorted(["memory_read", *TWELVE])


@then("the agent was given one input, the contract")
def one_input(ctx: Ctx) -> None:
    assert ctx.inputs == lab_inputs(ctx.ask())
    assert set(ctx.inputs) == {"contract"}
    assert set(ctx.signature.output_fields) == {"account"}


@then("the contract holds the goals in their order and the strategy with its version")
def holds_goals(ctx: Ctx) -> None:
    said = ctx.inputs["contract"]
    assert f"Your goals, in this order.\n{GOALS}" in said
    assert f"Your strategy (version 2).\n{LAB_STRATEGY}" in said
    assert said.index("Your goals") < said.index("Your strategy")
    assert "Experiment harness-1, experiment run 2, learning loop 4." in said


@then("the contract holds the position, the moves so far and the records with their ids")
def holds_position(ctx: Ctx) -> None:
    said = ctx.inputs["contract"]
    for line in (*POSITION, *LAB_MOVES, *LAB_RECORDS):
        assert f"- {line}\n" in said
    assert said.index(LAB_MOVES[0]) < said.index(LAB_MOVES[1]), "oldest first"


@then("the contract lists each legal move with its arguments and what it does")
def holds_legal(ctx: Ctx) -> None:
    said = ctx.inputs["contract"]
    listed = said[said.index("The moves you may choose now.") : said.index("Tools.")]
    assert listed.count("\n- `") == len(LEGAL)
    assert "- `plan`(diagnoses: one diagnosis): The performance agent's plan.\n" in listed
    assert "- `stop`(reason)\n" in listed
    assert "run_loop" not in said, "a move that is not legal now is not named"
    assert 'SUBMIT(account="...")' in said
    assert "`lab_<move>`" in said


@then("the contract says nothing of a refused move")
def no_refusal(ctx: Ctx) -> None:
    assert "Your previous move was refused" not in ctx.inputs["contract"]


@then(parsers.parse('the contract reads "{first}" for the strategy and "{second}" for the moves'))
def says_two(ctx: Ctx, first: str, second: str) -> None:
    said = contract(ctx.ask())
    assert f"Your strategy (version 2).\n{first}" in said
    assert f"oldest first.\n{second}" in said


@then(parsers.parse('the contract says "{text}"'))
def says(ctx: Ctx, text: str) -> None:
    assert f"{text} Choose a move this does not hold for." in ctx.inputs["contract"]


@given("the lab agent's instructions")
def instructions() -> None:
    assert INSTRUCTIONS.startswith("You are the lab agent")


@then("they say to decide from what is in hand")
def says_in_hand() -> None:
    assert "Decide from what is in hand" in INSTRUCTIONS


@then("they say it may read the record and the memory banks")
def says_may_read() -> None:
    assert "You may read the record and the memory banks through your tools" in INSTRUCTIONS


@then("they say it does not diagnose and makes no move itself")
def says_no_diagnosis() -> None:
    assert "You do not diagnose" in INSTRUCTIONS
    assert "You make no move yourself: you propose one by calling its tool" in INSTRUCTIONS
    assert "You hold no tool that makes a move." in contract(lab_ask())


@then(
    "they say to propose a move with its tool, to correct a refused proposal in the same "
    "run, and to end the run once one is accepted"
)
def says_propose() -> None:
    assert "the proposal is checked when you make it" in INSTRUCTIONS
    assert "correct it and propose again in the same run" in INSTRUCTIONS
    assert "End your run once a proposal is accepted" in INSTRUCTIONS
    said = contract(lab_ask())
    assert "correct it, or choose another move, and propose again in\nthis run" in said
    assert "Once a proposal is accepted, end your run" in said


@then(parsers.parse('the signature\'s one output is "{name}"'))
def one_output(name: str) -> None:
    assert f"contract: str -> {name}: str" == SIGNATURE


@when(
    parsers.parse('control\'s lab ask with the two models and the caps is posted to "{path}"'),
    target_fixture="posted",
)
def post_ask(ctx: Ctx, path: str, tmp_path: Any) -> tuple[Any, Any, Any, Any]:
    caps = {"tokens": 200_000, "iterations": 6, "second_model_calls": 10}
    ask = ctx.ask()
    said = LabAnswer(move="plan", arguments=ARGUMENTS, reason=REASON, iterations=2)
    received: list[LabAsk] = []

    def run(given: LabAsk) -> LabAnswer:
        received.append(given)
        return said

    with TestClient(create_app(Rounds(root=tmp_path), lab=run)) as client:
        body = ask.model_dump(mode="json", exclude={"model", "second_model", "caps"})
        response = client.post(
            path,
            json={
                **body,
                "model": RUNNER.model_dump(mode="json"),
                "second_model": READER.model_dump(mode="json"),
                "caps": caps,
            },
        )
    return response, received, ask.model_copy(update={"caps": AgentCaps(**caps)}), said


@then("the answer is 200 and is what the lab agent's run returned")
def answered(posted: tuple[Any, Any, Any, Any]) -> None:
    response, received, expected, said = posted
    assert response.status_code == 200, response.text
    assert received == [expected], "the ask reached the agent as control sent it"
    assert response.json() == said.model_dump(mode="json")
