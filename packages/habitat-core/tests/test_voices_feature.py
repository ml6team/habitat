"""Step definitions for features/voices.feature (design note 151 §1 and §1a). The calls are
shaped as the recorded runs hold them: a model call's answer is a JSON list of its messages,
the agent's in the harness's answer form; a tool call's result is the MCP result."""

import json

import pytest
from pydantic import JsonValue
from pytest_bdd import given, scenarios, then, when

from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.trace_record import Call
from habitat_core.voices import STOP, Line, lines_of_calls, lines_of_transcript

scenarios("../features/voices.feature")

VOICES = {"customer", "agent", "reasoning", "tool", "handover", "end"}


class World:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.more: list[Call] = []
        self.transcript: list[Message | ToolCall | ToolResult] = []
        self.lines: tuple[Line, ...] = ()
        self.other: tuple[Line, ...] = ()


@pytest.fixture
def world() -> World:
    return World()


_at = [0]


def _next() -> int:
    _at[0] += 1_000_000_000
    return _at[0]


def answer(reply: str, tools: list[dict[str, JsonValue]] | None = None) -> str:
    """The harness's answer form, as the recorded runs hold it."""
    body = json.dumps({"tool_calls": tools or []})
    return (
        f"\n\n[[ ## reply ## ]]\n{reply}\n\n[[ ## tool_calls ## ]]\n{body}\n\n[[ ## completed ## ]]"
    )


def model(role: str, text: str, reasoning: int = 0, out: int = 100) -> Call:
    start = _next()
    return Call(
        span=f"m{start}",
        trace="t",
        kind="model",
        role=role,
        started_ns=start,
        ended_ns=start + 500_000_000,
        model="m",
        output_tokens=out,
        reasoning_tokens=reasoning,
        sent="[]",
        answered=json.dumps([text]),
    )


def tool(
    agent: str, name: str, args: dict[str, JsonValue], result: str, error: bool = False
) -> Call:
    start = _next()
    return Call(
        span=f"t{start}",
        trace="t",
        kind="tool",
        role=f"agent.{agent}",
        started_ns=start,
        ended_ns=start + 50_000_000,
        tool=name,
        sent=json.dumps(args),
        answered=json.dumps({"content": [{"type": "text", "text": result}], "isError": error}),
    )


def customer(text: str) -> Call:
    return model("customer.retail", text)


# Given


@given("a recorded session whose agent answered with no reasoning tokens")
def no_reasoning(world: World) -> None:
    world.calls = [
        customer("Hello."),
        model("agent.gus.resolve", answer("Hi, how can I help?")),
        customer("My address."),
    ]


@given("a recorded session whose customer says thanks and the stop mark")
def stop_mark(world: World) -> None:
    world.calls = [
        customer("Hello."),
        model("agent.gus.resolve", answer("Done.")),
        customer(f"Thank you for your help.\n\n{STOP}"),
    ]


@given("a recorded session with a tool call that answered with an error result")
def error_result(world: World) -> None:
    world.calls = [
        customer("Book it."),
        model("agent.dev.resolve", answer("", [{"name": "book_reservation", "args": {}}])),
        tool(
            "dev",
            "book_reservation",
            {"cabin": "economy"},
            "Error: Not enough seats on flight HAT213",
            error=True,
        ),
        model("agent.dev.resolve", answer("Sorry, that flight is full.")),
    ]


@given("the example session as recorded")
def example(world: World) -> None:
    world.calls = [
        customer("Hello. I need to make some changes to my account details."),
        model("agent.gus.triage", "\n    *   `inform`: Usually for FAQs", reasoning=511, out=2048),
        model(
            "agent.gus.resolve",
            answer("Could you please provide your email address?"),
            reasoning=109,
        ),
        customer("My name is Kofi Verbeek, 83702."),
        model(
            "agent.gus.resolve",
            answer("Let me hand you over.", [{"name": "hand_over", "args": {"to": "jun"}}]),
            reasoning=511,
        ),
        tool(
            "gus", "hand_over", {"to": "jun", "note": "Wants a new address."}, "Handed over to Jun."
        ),
        model("agent.jun.triage", "modify", reasoning=10, out=3),
        model("agent.jun.resolve", answer("Please confirm the new address."), reasoning=200),
        customer(f"{STOP}"),
    ]


@given("a recorded session whose agent thought before a tool call and before its reply")
def thought_twice(world: World) -> None:
    world.calls = [
        customer("Find me."),
        model(
            "agent.gus.resolve",
            answer("Looking you up.", [{"name": "find", "args": {}}]),
            reasoning=159,
        ),
        tool("gus", "find", {"zip": "83702"}, "kofi_verbeek_1261"),
        model("agent.gus.resolve", answer("Found you."), reasoning=121),
        customer("Thanks."),
    ]


@given("an archive with a tool call that failed and the customer's stop mark")
def archive(world: World) -> None:
    world.transcript = [
        Message(role="agent", content="Hi! How can I help you today?"),
        Message(role="customer", content="Book the EWR flight."),
        ToolCall(id="a0", name="book_reservation", arguments={"cabin": "economy"}),
        ToolResult(call_id="a0", content="Error: Not enough seats on flight HAT213", error=True),
        Message(role="agent", content="Sorry, that flight is full."),
        Message(role="customer", content=f"Thanks. {STOP}"),
    ]


@given("a recorded session whose agent searched twice before replying")
def searched_twice(world: World) -> None:
    world.calls = [
        customer("Check all three airports."),
        model(
            "agent.dev.resolve",
            answer("I will search LGA.", [{"name": "search", "args": {}}]),
            reasoning=511,
        ),
        tool("dev", "search_direct_flight", {"origin": "LGA"}, "[]"),
        model(
            "agent.dev.resolve", answer("Now EWR.", [{"name": "search", "args": {}}]), reasoning=213
        ),
        tool("dev", "search_direct_flight", {"origin": "EWR"}, "[]"),
        model("agent.dev.resolve", answer("No direct flights from any of them."), reasoning=300),
        customer("Please look for one-stop options."),
    ]


@given("a session whose agent replied twice before the customer spoke, then once unanswered")
def replied_twice(world: World) -> None:
    world.calls = [
        customer("Which is cheapest?"),
        model("agent.dev.resolve", answer("The EWR one, I think.")),
        model(
            "agent.dev.resolve",
            json.dumps({"reply": "The EWR flight at $245.", "tool_calls": None}),
        ),
        customer("Book it."),
        model("agent.dev.resolve", answer("Booking it now.")),
    ]


@then("only the second reply before the customer is said")
def second_said(world: World) -> None:
    assert [line.text for line in _said(world)] == ["The EWR flight at $245."]


@then("the first is a note in a chain")
def first_note(world: World) -> None:
    first = world.lines[1]
    assert (first.voice, first.kind, first.text, first.chain) == (
        "reasoning",
        "thought",
        "The EWR one, I think.",
        1,
    )


@then("the reply after the customer's last words is a note, since nobody answered it")
def last_unsaid(world: World) -> None:
    last = world.lines[-1]
    assert (last.voice, last.kind, last.text) == ("reasoning", "thought", "Booking it now.")


@given("a recorded session whose agent gave three answers with no reply in a row")
def unread(world: World) -> None:
    world.calls = [
        customer("Book it."),
        *(
            model("agent.dev.resolve", "Wait, I need to check the policy again...", 511, 2048)
            for _ in range(3)
        ),
        customer("Hello?"),
    ]


@given("a session whose triage chose a label, and one whose triage was cut off")
def triage_two(world: World) -> None:
    world.calls = [customer("Cancel my order."), model("agent.gus.triage", "cancel_order", 40, 4)]
    world.more = [
        customer("Change my address."),
        model("agent.gus.triage", "    *   `inform`: Usually", 511, 2048),
    ]


@given("a recorded session whose customer wrote a summary after the stop mark")
def summary(world: World) -> None:
    world.calls = [
        customer("Hello."),
        model("agent.gus.resolve", answer("Done.")),
        customer(STOP),
        customer("Address changed, then reverted."),
    ]


@given("a session out of steps, its archive holding two of the customer's three answers")
def ran_out(world: World) -> None:
    world.calls = [
        customer("Show me LGA again."),
        model("agent.dev.resolve", answer("Here they are.")),
        customer("The cheapest, please."),
        model("agent.dev.resolve", answer("I have the LGA results again.")),
        customer("The customer asked for a flight; nothing was booked."),
    ]


# When


@when("its lines are read with the archive's count")
def read_counted(world: World) -> None:
    world.lines = lines_of_calls(world.calls, customer_messages=2)


@then("the agent's last reply is a note, since nobody answered it")
def last_reply_note(world: World) -> None:
    before = world.lines[-2]
    assert (before.voice, before.kind, before.text) == (
        "reasoning",
        "thought",
        "I have the LGA results again.",
    )


@when("its lines are read")
def read(world: World) -> None:
    world.lines = lines_of_calls(world.calls)


@when("their lines are read")
def read_both(world: World) -> None:
    world.lines = lines_of_calls(world.calls)
    world.other = lines_of_calls(world.more)


@when("its lines are read from the archive")
def read_archive(world: World) -> None:
    world.lines = lines_of_transcript(world.transcript)


# Then


def _said(world: World) -> list[Line]:
    return [line for line in world.lines if line.voice == "agent"]


@then("the agent's line carries no reasoning count")
def no_count(world: World) -> None:
    (said,) = _said(world)
    assert said.reasoning_tokens is None


@then("the customer's words are a line without the stop mark")
def words_without_stop(world: World) -> None:
    said = [line for line in world.lines if line.voice == "customer"]
    assert said[-1].text == "Thank you for your help."


@then("the next line is the end")
def next_is_end(world: World) -> None:
    assert world.lines[-1].voice == "end"
    assert world.lines[-2].voice == "customer"


@then("no line holds the stop mark")
def no_stop(world: World) -> None:
    assert all(STOP not in (line.text or "") for line in world.lines)


@then("the tool's line has failed and holds the error's text")
def tool_failed(world: World) -> None:
    (found,) = [line for line in world.lines if line.voice == "tool"]
    assert found.failed
    assert found.result == "Error: Not enough seats on flight HAT213"


@then("every line's voice is one of customer, agent, reasoning, tool, handover or end")
def one_voice(world: World) -> None:
    assert world.lines
    assert {line.voice for line in world.lines} <= VOICES


@then("the first line is the customer's and the agent's first reply follows the sorting")
def first_lines(world: World) -> None:
    voices = [(line.voice, line.kind) for line in world.lines[:3]]
    assert voices == [("customer", "said"), ("reasoning", "sorted"), ("agent", None)]
    assert world.lines[2].text == "Could you please provide your email address?"
    assert world.lines[2].agent == "gus"


@then("the hand-over names the agent it went to and the note it gave")
def handed(world: World) -> None:
    (found,) = [line for line in world.lines if line.voice == "handover"]
    assert (found.agent, found.to, found.text) == ("gus", "jun", "Wants a new address.")
    after = world.lines[world.lines.index(found) + 1]
    assert (after.voice, after.kind, after.agent, after.text) == (
        "reasoning",
        "sorted",
        "jun",
        "modify",
    )


@then("the hop and the reply each carry their own count of reasoning tokens")
def counts(world: World) -> None:
    hop = next(line for line in world.lines if line.voice == "reasoning")
    (said,) = _said(world)
    assert (hop.reasoning_tokens, said.reasoning_tokens) == (159, 121)


@then("the tool's line holds its result and has failed")
def archive_tool(world: World) -> None:
    (found,) = [line for line in world.lines if line.voice == "tool"]
    assert found.failed
    assert found.result == "Error: Not enough seats on flight HAT213"
    assert found.tool == "book_reservation"
    assert found.arguments == {"cabin": "economy"}
    assert found.chain == 1


@then("the agent's words, the customer's words and the end are lines")
def archive_lines(world: World) -> None:
    assert [line.voice for line in world.lines] == [
        "agent",
        "customer",
        "tool",
        "agent",
        "customer",
        "end",
    ]
    assert world.lines[4].text == "Thanks."


@then("no line names a recorded call")
def no_spans(world: World) -> None:
    assert all(line.spans == () for line in world.lines)


@then("the two tool calls and the thoughts before them share one chain")
def one_chain(world: World) -> None:
    chained = [line for line in world.lines if line.chain is not None]
    assert [line.voice for line in chained] == ["reasoning", "tool", "reasoning", "tool"]
    assert {line.chain for line in chained} == {1}


@then("the reply written beside each tool call is a note in the chain")
def notes(world: World) -> None:
    thoughts = [line for line in world.lines if line.voice == "reasoning"]
    assert [(line.kind, line.text) for line in thoughts] == [
        ("thought", "I will search LGA."),
        ("thought", "Now EWR."),
    ]


@then("only the last answer's reply is said, outside the chain")
def only_last(world: World) -> None:
    (said,) = _said(world)
    assert said.text == "No direct flights from any of them."
    assert said.chain is None


@then("they are one reasoning line, unread, standing for three calls")
def folded(world: World) -> None:
    (found,) = [line for line in world.lines if line.voice == "reasoning"]
    assert (found.kind, found.count, found.output_tokens) == ("unread", 3, 3 * 2048)
    assert not _said(world)


@then("it names the three calls")
def three_spans(world: World) -> None:
    (found,) = [line for line in world.lines if line.voice == "reasoning"]
    assert found.spans == tuple(call.span for call in world.calls[1:4])


@then("the first is a sorted line naming the label")
def first_sorted(world: World) -> None:
    assert (world.lines[-1].voice, world.lines[-1].kind, world.lines[-1].text) == (
        "reasoning",
        "sorted",
        "cancel_order",
    )


@then("the second is a sorted line naming none")
def second_sorted(world: World) -> None:
    assert (world.other[-1].voice, world.other[-1].kind, world.other[-1].text) == (
        "reasoning",
        "sorted",
        None,
    )


@then("neither is said")
def neither_said(world: World) -> None:
    assert all(line.voice != "agent" for line in (*world.lines, *world.other))


@then("the last line is the customer's note")
def last_note(world: World) -> None:
    last = world.lines[-1]
    assert (last.voice, last.kind) == ("customer", "note")
