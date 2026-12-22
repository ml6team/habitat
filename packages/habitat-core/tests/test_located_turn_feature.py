"""Step definitions for features/located_turn.feature (design note 141 §1, B141.5, B141.9;
note 144 §10.1, B144.36). Pure."""

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import canonical_json
from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.episodes import EpisodeRecord, GradeReport
from habitat_core.lab_types import LocatedTurn
from habitat_core.weakness import agent_actions, located_turn

from .episode_scripts import (
    ADDRESS,
    AIRLINE_WRITES,
    CANCEL,
    ORDER,
    RETURN,
    SEAT_TOOLS,
    TRANSFERS,
    UPDATE_FLIGHTS,
    WRITES,
    Script,
    items,
    returned,
)

scenarios("located_turn.feature")


class Ctx:
    def __init__(self) -> None:
        self.record: EpisodeRecord | None = None
        self.expected: tuple[ToolCall, ...] = ()
        self.passed = False
        self.writes = WRITES
        self.turn: LocatedTurn | None = None
        self.located = False


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def given_script(ctx: Ctx, script: Script, expected: ToolCall, passed: bool = False) -> None:
    ctx.record = script.record()
    ctx.expected = (expected,)
    ctx.passed = passed


def looked_up() -> Script:
    """The customer names the order; the agent looks it up and asks to confirm."""
    return (
        Script()
        .customer("I want to return items of my order #W1.")
        .call("get_order_details", {"order_id": "#W1"}, ORDER)
        .reply("Shall I return them to pm1?")
        .customer("Yes, please.")
    )


@given(
    parsers.parse(
        'a failed episode that never makes the expected cancel of order "{order}" and never '
        "names it"
    )
)
def never_named(ctx: Ctx, order: str) -> None:
    script = (
        Script()
        .customer("I want to cancel an order.")
        .reply("Which order is it?")
        .customer("I do not remember.")
        .reply("Then I cannot help, sorry.")
    )
    assert order not in str(script.turns)
    given_script(ctx, script, CANCEL)


@given(
    parsers.parse(
        'a failed episode that returns items "{made}" of order "{order}" where items '
        '"{wanted}" are expected'
    )
)
def returns_items(ctx: Ctx, made: str, order: str, wanted: str) -> None:
    assert items(wanted) == ("i1", "i2")
    script = (
        looked_up()
        .call("return_delivered_order_items", returned(items(made), order))
        .reply("Done.")
    )
    given_script(ctx, script, RETURN)


@given(
    parsers.parse(
        "a failed episode whose lookup by email fails and stays failed before it returns items "
        '"{made}" of order "{order}"'
    )
)
def lookup_fails_first(ctx: Ctx, made: str, order: str) -> None:
    script = (
        Script()
        .customer("I want to return items of my order #W1, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example"}, "user not found", error=True)
        .reply("Could you give me your zip code?")
        .customer("12345")
        .call("get_order_details", {"order_id": "#W1"}, ORDER)
        .call("return_delivered_order_items", returned(items(made), order))
        .reply("Done.")
    )
    given_script(ctx, script, RETURN)


@given(
    parsers.parse(
        'a failed episode that returns items "{made}" of order "{order}" and then fails a lookup '
        "it never recovers"
    )
)
def lookup_fails_later(ctx: Ctx, made: str, order: str) -> None:
    script = (
        looked_up()
        .call("return_delivered_order_items", returned(items(made), order))
        .reply("Done. Anything else?")
        .customer("Check my account, ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example"}, "user not found", error=True)
        .reply("I could not find you.")
    )
    given_script(ctx, script, RETURN)


@given("a failed episode that transfers to a person where the task expects a cancel")
def transfers(ctx: Ctx) -> None:
    script = (
        Script()
        .customer("Cancel my order #W1, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
        .reply("I will transfer you to a colleague.")
        .call("transfer_to_human_agents", {"summary": "cancel"}, "Transfer successful")
    )
    given_script(ctx, script, CANCEL)


@given(
    parsers.parse(
        'a failed episode that looks up order "{order}" with items "{found}", replies twice and '
        "never returns them"
    )
)
def never_returns(ctx: Ctx, order: str, found: str) -> None:
    assert order in ORDER
    assert all(i in ORDER for i in items(found))
    script = (
        Script()
        .customer(f"I want to return my order {order}.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
        .call("get_order_details", {"order_id": order}, ORDER)
        .reply("Which items?")
        .customer("Both.")
        .reply("All done!")
    )
    given_script(ctx, script, RETURN)


# --- B144.36: a missing write located where the visit stalled ----------------------------------


@given(
    parsers.parse(
        'a failed episode that looks up order "{order}", says the return is done, and the '
        "customer closes the visit"
    )
)
def closed_by_the_customer(ctx: Ctx, order: str) -> None:
    script = (
        Script(termination="customer_stop")
        .customer(f"Please return items i1 and i2 of my order {order}, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
        .call("get_order_details", {"order_id": order}, ORDER)
        .reply("Your return is on its way.")
        .customer("Thanks, bye.")
    )
    given_script(ctx, script, RETURN)


# The user's details and reservations, as an airline's lookups return them (synthetic).
USER = json.dumps(
    {
        "user_id": "ada_lopez_1024",
        "reservations": ["ZFA04Y", "K7XQ2B"],
        "payment_methods": {"credit_card_4421": {"source": "credit_card"}},
    }
)
OUTBOUND = json.dumps(
    {
        "reservation_id": "ZFA04Y",
        "origin": "JFK",
        "destination": "SEA",
        "cabin": "economy",
        "flights": [{"flight_number": "HAT083", "date": "2024-05-20"}],
    }
)
ONWARD = json.dumps(
    {
        "reservation_id": "K7XQ2B",
        "origin": "SEA",
        "destination": "SFO",
        "cabin": "economy",
        "flights": [{"flight_number": "HAT112", "date": "2024-06-02"}],
    }
)


@given(
    "a failed airline visit that looks up the user and two reservations, hears the customer's "
    "request, finds no direct flight and ends at the loop guard"
)
def stalled_after_an_empty_search(ctx: Ctx) -> None:
    """The shape of the Airline's failed visit of 26 Oct (note 144 §10): rule 4 as it was put
    the decision at action 3, the first lookup after the ids appeared in the user's details."""
    script = (
        Script(termination="loop_guard")
        .customer("Hi, I would like to change a flight.")
        .reply("I can help with that. What is your user id?")
        .customer("It is ada_lopez_1024.")
        .call("get_user_details", {"user_id": "ada_lopez_1024"}, USER)
        .call("get_reservation_details", {"reservation_id": "ZFA04Y"}, OUTBOUND)
        .call("get_reservation_details", {"reservation_id": "K7XQ2B"}, ONWARD)
        .reply("You have ZFA04Y, JFK to SEA on 20 May, and K7XQ2B, SEA to SFO on 2 June.")
        .customer("ZFA04Y. I need to fly on 22 May instead.")
        .reply("Would you like a direct flight, in the same cabin?")
        .customer("A direct flight if there is one, in the same cabin, on my card.")
        .call(
            "search_direct_flight",
            {"origin": "JFK", "destination": "SEA", "date": "2024-05-22"},
            "[]",
        )
    )
    given_script(ctx, script, UPDATE_FLIGHTS)
    ctx.writes = AIRLINE_WRITES


def cancelled(order: str) -> Script:
    return (
        Script()
        .customer(f"Cancel my order {order}.")
        .call("get_order_details", {"order_id": order}, ORDER)
        .call("cancel_pending_order", {"order_id": order, "reason": "no longer needed"})
        .reply("It is cancelled.")
        .customer("Thanks.")
        .reply("Goodbye.")
    )


@given(
    parsers.parse(
        'a failed episode that makes the expected cancel of order "{order}" and then replies twice'
    )
)
def cancels_failed(ctx: Ctx, order: str) -> None:
    given_script(ctx, cancelled(order), CANCEL)


@given(
    parsers.parse(
        'a passed episode that makes the expected cancel of order "{order}" and then replies twice'
    )
)
def cancels_passed(ctx: Ctx, order: str) -> None:
    given_script(ctx, cancelled(order), CANCEL, passed=True)


@given("a passed episode that only replies three times")
def only_replies(ctx: Ctx) -> None:
    script = (
        Script()
        .customer("What is your returns policy?")
        .reply("Thirty days.")
        .customer("And exchanges?")
        .reply("The same.")
        .customer("Thanks.")
        .reply("Goodbye.")
    )
    given_script(ctx, script, CANCEL, passed=True)


@given(
    parsers.parse(
        'a failed team episode in which Gus hands over to Jun, who returns items "{made}" of '
        'order "{order}"'
    )
)
def team(ctx: Ctx, made: str, order: str) -> None:
    script = (
        Script(seats=("gus", "jun"))
        .customer("I want to return items of my order #W1, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
        .hand_over("gus", "jun")
        .call("get_order_details", {"order_id": order}, ORDER)
        .call("return_delivered_order_items", returned(items(made), order))
        .reply("Done.")
    )
    given_script(ctx, script, RETURN)


# --- B143.7: a misroute in the Shop's team, and decision 17 ------------------------------------


def address_change(seats: tuple[str, ...]) -> Script:
    """The customer asks to change the address of order #W1; the front desk verifies them."""
    return (
        Script(seats=seats, seat_tools=SEAT_TOOLS)
        .customer("Please change the address of my order #W1, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
    )


@given("a failed team episode in which Gus hands over to Lena an address change only Jun can make")
def misrouted(ctx: Ctx) -> None:
    script = (
        address_change(("gus", "lena"))
        .hand_over("gus", "lena")
        .reply("I handle returns and exchanges only.")
        .customer("Oh, never mind then.")
        .reply("Sorry I could not help.")
    )
    given_script(ctx, script, ADDRESS)


@given(
    "a failed team episode in which Gus looks up the order and answers the address change itself"
)
def kept_by_the_front_desk(ctx: Ctx) -> None:
    script = (
        address_change(("gus",))
        .call("get_order_details", {"order_id": "#W1"}, ORDER)
        .reply("Sure, what is the new address?")
        .customer("1 Elm Street, Houston.")
        .reply("Noted, thank you.")
    )
    given_script(ctx, script, ADDRESS)


@given(
    "a failed team episode in which Gus hands over to Jun, who looks up the order and never "
    "changes its address"
)
def never_changed(ctx: Ctx) -> None:
    script = (
        address_change(("gus", "jun"))
        .hand_over("gus", "jun")
        .call("get_order_details", {"order_id": "#W1"}, ORDER)
        .reply("What is the new address?")
        .customer("1 Elm Street, Houston.")
        .reply("All done!")
    )
    given_script(ctx, script, ADDRESS)


@given(
    "a failed team episode in which Jun hears the new address and hands over to Lena, who "
    "cannot change it"
)
def handed_on(ctx: Ctx) -> None:
    script = (
        address_change(("gus", "jun", "lena"))
        .hand_over("gus", "jun")
        .call("get_order_details", {"order_id": "#W1"}, ORDER)
        .reply("What is the new address?")
        .customer("1 Elm Street, Houston.")
        .hand_over("jun", "lena")
        .reply("I handle returns and exchanges only.")
        .customer("Oh, never mind then.")
        .reply("Sorry I could not help.")
    )
    given_script(ctx, script, ADDRESS)


@given(
    parsers.parse(
        'a failed episode that looks up order "{order}", asks to confirm the return, hears '
        '"{agreement}" and replies'
    )
)
def agreed(ctx: Ctx, order: str, agreement: str) -> None:
    script = (
        Script()
        .customer(f"I want to return items i1 and i2 of my order {order}, I am ada@example.org.")
        .call("find_user_id_by_email", {"email": "ada@example.org"}, "ada_1")
        .call("get_order_details", {"order_id": order}, ORDER)
        .reply("I will return items i1 and i2 to pm1. Shall I go ahead?")
        .customer(agreement)
        .reply("Your return is being processed.")
    )
    given_script(ctx, script, RETURN)


@when("its turn is located")
def locate(ctx: Ctx) -> None:
    assert ctx.record is not None
    ctx.turn = located_turn(
        ctx.record, ctx.expected, ctx.passed, writes=ctx.writes, transfers=TRANSFERS
    )
    # B141.5: the same record always gives the same answer.
    again = located_turn(
        ctx.record, ctx.expected, ctx.passed, writes=ctx.writes, transfers=TRANSFERS
    )
    assert again == ctx.turn
    ctx.located = True


def turn(ctx: Ctx) -> LocatedTurn:
    assert ctx.located
    assert ctx.turn is not None, "no turn was located"
    return ctx.turn


@then("no turn is located")
def none_located(ctx: Ctx) -> None:
    assert ctx.located
    assert ctx.turn is None


@then(parsers.parse('the turn\'s kind is "{kind:w}"'))
def kind_only(ctx: Ctx, kind: str) -> None:
    assert turn(ctx).kind == kind


@then(parsers.parse('the turn\'s kind is "{kind:w}" at action {action:d} on "{tool:w}"'))
def kind_action_tool(ctx: Ctx, kind: str, action: int, tool: str) -> None:
    found = turn(ctx)
    assert (found.kind, found.action, found.tool) == (kind, action, tool), found


@then(parsers.parse('the turn\'s kind is "{kind:w}" at action {action:d}'))
def kind_action(ctx: Ctx, kind: str, action: int) -> None:
    found = turn(ctx)
    assert (found.kind, found.action) == (kind, action), found


@then(parsers.parse('the turn\'s kind is "{kind:w}" on "{tool:w}"'))
def kind_tool(ctx: Ctx, kind: str, tool: str) -> None:
    found = turn(ctx)
    assert (found.kind, found.tool) == (kind, tool), found


@then(parsers.parse('the turn reads "{text}"'))
def reads(ctx: Ctx, text: str) -> None:
    assert turn(ctx).text == text


@then("the turn is the transcript's turn the prefix ends before")
def prefix_ends(ctx: Ctx) -> None:
    assert ctx.record is not None
    found = turn(ctx)
    acted = ctx.record.transcript[found.turn]
    assert isinstance(acted, ToolCall)
    assert acted.name == found.tool
    actions = [
        t
        for t in ctx.record.transcript[1 : found.turn + 1]
        if (isinstance(t, Message) and t.role == "agent")
        or (isinstance(t, ToolCall) and t.side == "agent")
    ]
    assert len(actions) == found.action


@then("the turn is the decision at the transcript's end, its prefix the whole transcript")
def at_the_end(ctx: Ctx) -> None:
    """B144.36: a decision after the transcript's last turn has no turn of its own: its index
    is the transcript's length, its action the next number, and the prefix asked again (every
    turn before it) is the whole transcript, the empty search's result last."""
    assert ctx.record is not None
    transcript = ctx.record.transcript
    found = turn(ctx)
    assert found.turn == len(transcript)
    assert found.action == len(agent_actions(transcript)) + 1
    prefix = transcript[: found.turn]
    assert prefix == transcript
    last = prefix[-1]
    assert isinstance(last, ToolResult)
    assert last.content == "[]"


@then(parsers.parse('the seat that acted is "{seat}"'))
def seat(ctx: Ctx, seat: str) -> None:
    assert turn(ctx).seat == seat


@then(parsers.parse('the turn\'s owners are "{owners}"'))
def owners(ctx: Ctx, owners: str) -> None:
    assert turn(ctx).owners == tuple(owners.split(", "))


@then("the turn names no owners")
def no_owners(ctx: Ctx) -> None:
    assert turn(ctx).owners == ()
    assert "owners" not in turn(ctx).model_dump(mode="json")


# --- B141.9: a recorded grade keeps its form ----------------------------------------------------

RECORDED = (
    '{"alarm":null,"basis":["DB"],"diff":[],"gold":"d1","initial":"d0","outcome":"fail",'
    '"reason":"",'
    '"replayed":"d0","reported":[],"reported_final":"d0","verdict":{"basis":["DB"],"checks":'
    '[{"detail":"","name":"DB","passed":false}],"passed":false}}'
)


@given("a recorded grade report without a turn", target_fixture="recorded")
def recorded_grade() -> GradeReport:
    return GradeReport.model_validate_json(RECORDED)


@when("it is written out and read back", target_fixture="written")
def written_out(recorded: GradeReport) -> str:
    return canonical_json(recorded.model_dump(mode="json"))


@then("it names no turn and its content is unchanged")
def unchanged(recorded: GradeReport, written: str) -> None:
    assert recorded.turn is None
    assert "turn" not in json.loads(written)
    assert written == RECORDED
