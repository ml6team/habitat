"""Step definitions for features/journeys.feature (design notes 111 and 127). The offline
scenarios run on small fixtures; the `tau` scenario on τ's data and the workspace's draw."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.domain import CounterpartReply, Message, Turn
from pytest_bdd import given, scenarios, then, when

from habitat_pack_tau import journeys
from habitat_pack_tau.customer import (
    AGENT_FRAMING,
    CHANNEL,
    NOTE_REQUEST,
    STAY,
    TauCustomer,
    simulator_instructions,
)
from habitat_pack_tau.journeys import GoldCall

scenarios("journeys.feature")

WORKSPACE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"


class Ctx:
    def __init__(self) -> None:
        self.gold: dict[str, tuple[GoldCall, ...]] = {}
        self.shops: list[str] = []
        self.airlines: list[str] = []
        self.draws: list[Any] = []
        self.before: dict[str, Any] = {}
        self.found: dict[str, Any] = {}
        self.env: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B111.11 ---------------------------------------------------------------------------------


@given("a retail candidate whose gold changes a pending order's payment method")
def cancelling(ctx: Ctx) -> None:
    ctx.gold["cancel"] = (
        GoldCall(
            "modify_pending_order_payment",
            {"order_id": "#W1", "payment_method_id": "gift_card_1"},
            True,
        ),
    )
    ctx.gold["return"] = (
        GoldCall("return_delivered_order_items", {"order_id": "#W2", "item_ids": ["1"],
                 "payment_method_id": "credit_card_1"}, True),
    )  # fmt: skip


@when("the shopping trip's eligible steps are chosen")
def choose(ctx: Ctx) -> None:
    ctx.found = {k: journeys.ineligible("retail", g) for k, g in ctx.gold.items()}


@then("the candidate is not eligible, naming the action")
def not_eligible(ctx: Ctx) -> None:
    assert ctx.found["cancel"] is not None
    assert "modify_pending_order_payment" in ctx.found["cancel"]


@then("a retail candidate whose gold returns delivered items is eligible")
def eligible(ctx: Ctx) -> None:
    assert ctx.found["return"] is None
    assert journeys.ineligible("retail", ()) == "the shop step has no write"
    assert journeys.ineligible("airline", ()) is None


# --- B111.12 ---------------------------------------------------------------------------------


@given("4 eligible shop tasks and 6 eligible airline tasks")
def candidates(ctx: Ctx) -> None:
    ctx.shops = ["s3", "s1", "s4", "s2"]
    ctx.airlines = [f"a{i}" for i in range(6)]


@when("the shopping trip is drawn twice with the same seed")
def draw_twice(ctx: Ctx) -> None:
    ctx.draws = [journeys.pair(7, ctx.shops, ctx.airlines) for _ in range(2)]


@then("the two draws are equal, with 4 journeys")
def equal_draws(ctx: Ctx) -> None:
    assert ctx.draws[0] == ctx.draws[1]
    assert len(ctx.draws[0]) == 4


@then("each shop task appears once and no airline task twice")
def once(ctx: Ctx) -> None:
    shops = [s for s, _ in ctx.draws[0]]
    airlines = [a for _, a in ctx.draws[0]]
    assert sorted(shops) == sorted(ctx.shops)
    assert len(set(airlines)) == len(airlines)


@then("a draw with another seed pairs them differently")
def other_seed(ctx: Ctx) -> None:
    assert any(journeys.pair(s, ctx.shops, ctx.airlines) != ctx.draws[0] for s in range(8, 12))


# --- B111.28 --------------------------------------------------------------------------------


@when("a discoverable call to file a card dispute, and a verification log, are read as actions")
def read_actions(ctx: Ctx) -> None:
    kinds = {"file_credit_card_transaction_dispute_4829": "write", "log_verification": "write"}
    dispute = {
        "agent_tool_name": "file_credit_card_transaction_dispute_4829",
        "arguments": json.dumps({"transaction_id": "txn_1", "card_action": "keep_active"}),
    }
    ctx.found["dispute"] = journeys.normalise("call_discoverable_agent_tool", dispute, kinds)
    ctx.found["log"] = journeys.normalise("log_verification", {"user_id": "1"}, kinds)


@then(
    "the dispute is a consequential write of file_credit_card_transaction_dispute_4829 with its "
    "parsed arguments"
)
def dispute_read(ctx: Ctx) -> None:
    found = ctx.found["dispute"]
    assert found.name == "file_credit_card_transaction_dispute_4829"
    assert found.write
    assert found.arguments == {"transaction_id": "txn_1", "card_action": "keep_active"}


@then("the verification log is no consequential write")
def bookkeeping(ctx: Ctx) -> None:
    assert not ctx.found["log"].write


# --- B111.29 --------------------------------------------------------------------------------


@then(
    "the cancelled trip visits airline, shop and bank, and needs a cancellation, a return and a "
    "dispute"
)
def cancelled(ctx: Ctx) -> None:
    trip = journeys.TEMPLATES[journeys.CANCELLED_TRIP]
    assert trip.companies == ("airline", "retail", "banking_knowledge")
    cancel = GoldCall("cancel_reservation", {}, True)
    assert journeys.ineligible("airline", (cancel,), trip) is None
    assert journeys.ineligible("airline", (GoldCall("book_reservation", {}, True),), trip)
    assert journeys.ineligible(
        "banking_knowledge", (GoldCall("log_verification", {}, False),), trip
    )
    dispute = GoldCall("file_credit_card_transaction_dispute_4829", {}, True)
    assert journeys.ineligible("banking_knowledge", (dispute,), trip) is None


@then("travel abroad visits airline and telco and needs a flight change and an abroad telco task")
def abroad(ctx: Ctx) -> None:
    trip = journeys.TEMPLATES[journeys.TRAVEL_ABROAD]
    assert trip.companies == ("airline", "telecom")
    assert journeys.ineligible("telecom", (), trip, "[mobile_data_issue]user_abroad_x") is None
    assert journeys.ineligible("telecom", (), trip, "[mobile_data_issue]airplane_mode_on")


# --- B127.2, B127.3 ---------------------------------------------------------------------------


@when(
    "the customer's instructions are built for a first visit, a later visit and an ordinary episode"
)
def instructions(ctx: Ctx) -> None:
    notes = "Notes you wrote:\n- At the Shop: returned order #W1, refund 120.50 USD."
    ctx.found["first"] = simulator_instructions("Return the keyboard.", None, "")
    ctx.found["later"] = simulator_instructions("Add a bag.", None, notes)
    ctx.found["ordinary"] = simulator_instructions("Return the keyboard.", None)


@then("a visit's instructions open with the agent's framing and hold τ's scenario")
def framed(ctx: Ctx) -> None:
    assert ctx.found["first"] == f"{AGENT_FRAMING}\n\n{CHANNEL}\n\nReturn the keyboard.\n\n{STAY}"


@then("a later visit's instructions end with the earlier notes")
def notes_last(ctx: Ctx) -> None:
    assert ctx.found["later"].startswith(AGENT_FRAMING)
    assert ctx.found["later"].endswith("refund 120.50 USD.")


@then("an ordinary episode's instructions are τ's scenario and the stay clause")
def ordinary(ctx: Ctx) -> None:
    assert ctx.found["ordinary"] == f"{CHANNEL}\n\nReturn the keyboard.\n\n{STAY}"


class Scripted(TauCustomer):
    """A customer whose simulator is a script: it records what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[Turn, ...]] = []

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        self.asked.append(transcript)
        return CounterpartReply(message="Returned #W1, refund 120.50 USD. ###STOP###")


@given("a customer whose simulator answers the note request with a note and the stop marker")
def scripted(ctx: Ctx) -> None:
    ctx.env = Scripted()


@when("it writes its handover note after a conversation")
def write_note(ctx: Ctx) -> None:
    talk = (Message(role="agent", content="Hi!"), Message(role="customer", content="###STOP###"))
    ctx.found["note"] = ctx.env.handover_note(talk)


@then("the note is the simulator's text without the marker")
def note_text(ctx: Ctx) -> None:
    assert ctx.found["note"].message == "Returned #W1, refund 120.50 USD."


@then("the request it answered came after the conversation, as the company's turn")
def asked_after(ctx: Ctx) -> None:
    asked = ctx.env.asked[0]
    assert asked[-1] == Message(role="agent", content=NOTE_REQUEST)
    assert len(asked) == 3


# --- B111.16 (tau) ---------------------------------------------------------------------------


@given("the commerce environment on the workspace's draw")
def commerce_env(ctx: Ctx) -> None:
    from habitat_pack_tau import environment

    habitat = yaml.safe_load((WORKSPACE / "habitat.yaml").read_text(encoding="utf-8"))
    ctx.env = environment("commerce", habitat["packs"]["tau"]["options"])


@when("its catalogue and journeys are read")
def read_catalogue(ctx: Ctx) -> None:
    ctx.found["ids"] = [t.id for t in ctx.env.catalogue()]
    ctx.found["specs"] = [ctx.env.journey(i) for i in ctx.found["ids"]]
    print(f"journeys: {len(ctx.found['ids'])}; refused: {len(ctx.env.refused)}")


@then("every journey's steps are its scenario's companies in order, each of the one-customer set")
def steps_of_set(ctx: Ctx) -> None:
    scenarios_seen = {j.template for j in ctx.found["specs"]}
    assert scenarios_seen == set(journeys.TEMPLATES)
    for journey in ctx.found["specs"]:
        template = journeys.TEMPLATES[journey.template]
        assert tuple(s.company for s in journey.steps) == template.companies
        assert all("~p" in s.task for s in journey.steps)


# --- B143.8 (tau) ----------------------------------------------------------------------------


@when("its layouts are read")
def read_layouts(ctx: Ctx) -> None:
    ctx.found["layouts"] = {name: ctx.env.layout(name) for name in ("scenarios", "evaluation")}


@then("each layout holds the three scenarios in order, each visit a one-customer task of its store")
def three_scenarios(ctx: Ctx) -> None:
    for name, laid in ctx.found["layouts"].items():
        assert [j.template for j in laid] == list(journeys.TEMPLATES), name
        for journey in laid:
            assert journey.layout == name
            template = journeys.TEMPLATES[journey.template]
            assert tuple(s.company for s in journey.steps) == template.companies
            assert all("~p" in s.task for s in journey.steps)
            assert journey.id in {t.id for t in ctx.env.catalogue()}


@then(
    "each visit names the processes its gold exercises, the Shop's cancelled-trip visit "
    "cancel_order and return_items"
)
def visit_processes(ctx: Ctx) -> None:
    cancelled = next(j for j in ctx.found["layouts"]["scenarios"] if j.template == "cancelled_trip")
    shop = next(s for s in cancelled.steps if s.company == "retail")
    assert {"cancel_order", "return_items"} <= set(shop.processes)
    assert all(s.processes for j in ctx.found["layouts"]["scenarios"] for s in j.steps)


@given("a layout whose cancelled trip's Shop visit is task 22, which returns nothing")
def wrong_layout(ctx: Ctx) -> None:
    habitat = yaml.safe_load((WORKSPACE / "habitat.yaml").read_text(encoding="utf-8"))
    options = habitat["packs"]["tau"]["options"]
    options["journeys"]["layouts"] = {
        "scenarios": {
            "cancelled_trip": {"airline": "42", "retail": "22", "banking_knowledge": "task_038"}
        }
    }
    ctx.before["options"] = options


@when("the commerce environment is built")
def build_env(ctx: Ctx) -> None:
    from habitat_pack_tau import environment

    env = environment("commerce", ctx.before["options"])
    try:
        env.catalogue()
    except ValueError as error:
        ctx.found["error"] = str(error)


@then("it is refused naming the layout, the cancelled trip and retail task 22")
def refused_layout(ctx: Ctx) -> None:
    said = ctx.found.get("error", "")
    assert "'scenarios'" in said
    assert "cancelled_trip" in said
    assert "retail task '22'" in said
