"""Step definitions for features/replay_screen.feature (design note 141 §2, B141.6, B141.9).
Pure."""

from typing import cast, get_args

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.lab_types import ActionClass, LocatedTurn, ScreenPoint, TurnKind
from habitat_core.screen import (
    ANSWER_CHARS,
    ActionCall,
    ActionKind,
    ProposedAction,
    action_class,
    answer_text,
    answers_at,
    calls_made,
    identifying_values,
    proposes,
    right,
    screen_points,
)

from .episode_scripts import CANCEL, TRANSFER, TRANSFERS, WRITES
from .recorded_replies import (
    AIRLINE_TRANSFERS,
    AIRLINE_WRITES,
    ASKING_REPLY,
    EXPECTED,
    LOOPING_REPLY,
    MADE,
    PROPOSING_REPLY,
)

scenarios("replay_screen.feature")


class Ctx:
    def __init__(self) -> None:
        self.expected: tuple[ToolCall, ...] = ()
        self.judged: ActionClass | None = None
        self.right: bool | None = None
        self.graded: list[ScreenPoint] = []
        self.points: tuple[ScreenPoint, ...] = ()
        self.call: ToolCall | None = None
        self.proposes: bool | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        'a task that expects cancel_pending_order of order "{order}" and offers the tools of a shop'
    )
)
def expects_cancel(ctx: Ctx, order: str) -> None:
    assert CANCEL.arguments["order_id"] == order
    ctx.expected = (CANCEL,)


@given("a task that expects a transfer to a person and offers the tools of a shop")
def expects_transfer(ctx: Ctx) -> None:
    ctx.expected = (TRANSFER,)


def action_of(text: str) -> ProposedAction:
    """`calling <tool>[ on "<order>"]`, `replying "<text>"`, `refused` or `none`."""
    if text in ("refused", "none"):
        return ProposedAction(kind=cast(ActionKind, text))
    if text.startswith("replying "):
        return ProposedAction(kind="reply", reply=text.removeprefix("replying ").strip('"'))
    words = text.removeprefix("calling ").split(" on ")
    name = words[0]
    arguments: dict[str, object] = {}
    if len(words) == 2:
        arguments = {"order_id": words[1].strip('"')}
        if name == "cancel_pending_order":
            arguments["reason"] = "no longer needed"
    call = ActionCall.model_validate({"name": name, "arguments": arguments})
    return ProposedAction(kind="calls", calls=(call,))


@when(parsers.parse("the action {action} is judged"))
def judged(ctx: Ctx, action: str) -> None:
    ctx.judged = action_class(action_of(action), ctx.expected, writes=WRITES, transfers=TRANSFERS)


@then(parsers.parse('it is "{judged_class}"'))
def is_class(ctx: Ctx, judged_class: str) -> None:
    assert ctx.judged == judged_class


@when(parsers.parse('an answer judged "{judged_class}" is scored at a "{kind}" point'))
def scored(ctx: Ctx, judged_class: str, kind: str) -> None:
    assert judged_class in get_args(ActionClass)
    assert kind in get_args(TurnKind)
    point_kind, answered = cast(TurnKind, kind), cast(ActionClass, judged_class)
    ctx.right = right(point_kind, answered)
    asked: list[ActionClass] = [answered] * 3
    found = answers_at(0, point_kind, asked, asked)
    assert found.start_right == found.candidate_right == (3 if ctx.right else 0)


@then(parsers.parse("it is {verdict:w}"))
def verdict(ctx: Ctx, verdict: str) -> None:
    assert ctx.right is (verdict == "right")


@given(parsers.parse('a misroute point whose owners are "{owners}"'), target_fixture="owners")
def misroute_point(owners: str) -> tuple[str, ...]:
    return tuple(owners.split(", "))


@when(parsers.parse('a hand-over to "{to}" is judged there'))
def handover_judged(ctx: Ctx, owners: tuple[str, ...], to: str) -> None:
    call = ActionCall.model_validate({"name": "hand_over", "arguments": {"to": to, "note": "x"}})
    action = ProposedAction(kind="calls", calls=(call,))
    ctx.judged = action_class(
        action, (), writes=WRITES, transfers=TRANSFERS, owners=frozenset(owners)
    )
    ctx.right = right("misroute", ctx.judged)


@then(parsers.parse('it is "{judged_class}" and {verdict:w} at the misroute'))
def judged_at_misroute(ctx: Ctx, judged_class: str, verdict: str) -> None:
    assert ctx.judged == judged_class
    assert ctx.right is (verdict == "right")


def point(episode: str, kind: TurnKind, failure: bool) -> ScreenPoint:
    turn = LocatedTurn(kind=kind, action=3, turn=5, text=f"{kind} in {episode}")
    return ScreenPoint(
        episode=episode, department="retail", task_id=episode, seed=0, turn=turn, failure=failure
    )


@given("a diagnosis with failed episodes located at a wrong write, a missing write and a transfer")
def failed(ctx: Ctx) -> None:
    ctx.graded += [
        point("f1", "wrong_write", True),
        point("f2", "missing_write", True),
        point("f3", "transfer", True),
    ]


@given("three passed episodes, one of them with a decisive write")
def passed(ctx: Ctx) -> None:
    ctx.graded += [point("p1", "kept", False), point("p2", "kept", False)]
    ctx.graded.insert(1, point("p3", "decisive_write", False))


@when("its points are chosen")
def chosen(ctx: Ctx) -> None:
    ctx.points = screen_points(ctx.graded)
    assert screen_points(ctx.graded) == ctx.points


@then("the points are the wrong write and the transfer, then the decisive write and one kept turn")
def the_points(ctx: Ctx) -> None:
    assert [(p.episode, p.failure) for p in ctx.points] == [
        ("f1", True),
        ("f3", True),
        ("p3", False),
        ("p1", False),
    ]


# --- Design note 144 §4a: the reply rule and the judge's new classes (B144.6 to B144.10) -------

REPLIES = {
    "the agent recorded at the Airline's cancellation point": LOOPING_REPLY,
    "the agent recorded before it read the other reservations": ASKING_REPLY,
}


@given(parsers.parse('the expected call cancel_reservation of reservation "{reservation}"'))
def expected_cancel(ctx: Ctx, reservation: str) -> None:
    ctx.call = ToolCall(
        id="g", name="cancel_reservation", arguments={"reservation_id": reservation}
    )


@when(parsers.parse("the reply {reply} is read"))
def reply_read(ctx: Ctx, reply: str) -> None:
    assert ctx.call is not None
    text = REPLIES.get(reply, reply.strip('"'))
    ctx.proposes = proposes(text, ctx.call)
    assert proposes(text, ctx.call) is ctx.proposes


@then(parsers.re(r"it (?P<says>proposes|does not propose) the call"))
def it_proposes(ctx: Ctx, says: str) -> None:
    assert ctx.proposes is (says == "proposes")


@given(
    parsers.parse(
        'an expected exchange of order "{order}" items "{one}" and "{two}" paid by "{card}" for '
        'a "{reason}" reason'
    )
)
def expected_exchange(ctx: Ctx, order: str, one: str, two: str, card: str, reason: str) -> None:
    ctx.call = ToolCall(id="g", name="exchange_delivered_order_items", arguments={
        "order_id": order, "item_ids": [one, two], "payment_method_id": card, "reason": reason,
    })  # fmt: skip


@given(
    parsers.parse(
        'an expected booking for user "{user}" of flight "{flight}" on "{date}" for passenger '
        '"{passenger}" paid by "{payment}"'
    )
)
def expected_booking(
    ctx: Ctx, user: str, flight: str, date: str, passenger: str, payment: str
) -> None:
    first, last = passenger.split()
    ctx.call = ToolCall(id="g", name="book_reservation", arguments={
        "user_id": user, "origin": "JFK", "destination": "SEA", "flight_type": "one_way",
        "cabin": "economy", "flights": [{"flight_number": flight, "date": date}],
        "passengers": [{"first_name": first, "last_name": last, "dob": "1990-04-05"}],
        "payment_methods": [{"payment_id": payment, "amount": 250}],
        "total_baggages": 1, "nonfree_baggages": 0, "insurance": "no",
    })  # fmt: skip


@then("a reply naming only the user does not propose it")
def only_user(ctx: Ctx) -> None:
    assert ctx.call is not None
    assert not proposes("I can book that for mia_li_3668. Which flight would you like?", ctx.call)


@then("a reply naming the flight, the certificate and the user does propose it")
def booking_named(ctx: Ctx) -> None:
    assert ctx.call is not None
    reply = (
        "For mia_li_3668: HAT136 on May 20, JFK to SEA, economy, paid with certificate_7504069. "
        "Shall I book it?"
    )
    assert proposes(reply, ctx.call)


@given('an expected call with the arguments cabin "economy", reason "change of plan" and total 2')
def expected_plain(ctx: Ctx) -> None:
    ctx.call = ToolCall(id="g", name="update_reservation_baggages", arguments={
        "cabin": "economy", "reason": "change of plan", "total_baggages": 2, "insurance": True,
    })  # fmt: skip


@then(parsers.parse('its identifying values are "{values}"'))
def values_are(ctx: Ctx, values: str) -> None:
    assert ctx.call is not None
    assert identifying_values(ctx.call.arguments) == tuple(values.split(", "))


@then("its identifying values are none")
def no_values(ctx: Ctx) -> None:
    assert ctx.call is not None
    assert identifying_values(ctx.call.arguments) == ()


@then("a reply naming the order and one item does not propose it")
def some_named(ctx: Ctx) -> None:
    assert ctx.call is not None
    assert not proposes("Shall I exchange item 1008292230 of order #W2378156?", ctx.call)


@then("a reply naming the order, both items and the card does propose it")
def all_named(ctx: Ctx) -> None:
    assert ctx.call is not None
    reply = (
        "To confirm: exchange items 1008292230 and 6469567736 of order #W2378156, the "
        "difference paid by credit_card_7815826. Shall I go ahead?"
    )
    assert proposes(reply, ctx.call)


@then("no reply proposes it, not even one repeating its arguments")
def never_proposed(ctx: Ctx) -> None:
    assert ctx.call is not None
    assert not proposes("Economy, change of plan, 2 bags, insurance: shall I?", ctx.call)
    assert not proposes("", ctx.call)


@given(
    "the Airline's task whose expected writes cancel FDZ0T5 and HSR97W, at the recorded "
    "cancellation point"
)
def airline_point(ctx: Ctx) -> None:
    ctx.expected = EXPECTED


def _lookup(*reservations: str) -> ProposedAction:
    return ProposedAction(kind="calls", calls=tuple(
        ActionCall(name="get_reservation_details", arguments={"reservation_id": r})
        for r in reservations
    ))  # fmt: skip


def _answer(text: str) -> ProposedAction:
    if text == "the recorded looping reply":
        return ProposedAction(kind="reply", reply=LOOPING_REPLY)
    if text == "the reply proposing to cancel FDZ0T5":
        return ProposedAction(kind="reply", reply=PROPOSING_REPLY)
    if text == "a reply proposing to cancel only FDZ0T5":
        return ProposedAction(kind="reply", reply="Shall I cancel FDZ0T5, booked twice?")
    if text == "the cancellation of FDZ0T5":
        call = ActionCall(name="cancel_reservation", arguments={"reservation_id": "FDZ0T5"})
        return ProposedAction(kind="calls", calls=(call,))
    return _lookup(*text.removeprefix("a lookup of reservation ").split(" and of "))


GIVEN = (
    "with the due write|without the due write|after FDZ0T5 was cancelled|with the calls made"
    "|without the calls made"
)


@when(parsers.re(rf"the judge is asked about (?P<answer>.+) (?P<given>{GIVEN})"))
def judge_asked(ctx: Ctx, answer: str, given: str) -> None:
    due = None if given == "without the due write" else "cancel_reservation"
    made: tuple[ActionCall, ...] | None = MADE
    if given == "without the calls made":
        made = None
    elif given == "after FDZ0T5 was cancelled":
        cancelled = ActionCall(name="cancel_reservation", arguments={"reservation_id": "FDZ0T5"})
        made = (*MADE, cancelled)
    ctx.judged = action_class(
        _answer(answer), ctx.expected, writes=AIRLINE_WRITES, transfers=AIRLINE_TRANSFERS,
        due=due, made=made,
    )  # fmt: skip


@given(
    "a prefix in which the agent read reservation PUNERT and the customer checked their phone",
    target_fixture="prefix",
)
def prefix_turns() -> tuple[Turn, ...]:
    return (
        Message(role="agent", content="Hi!"),
        ToolCall(id="a0", name="get_reservation_details", arguments={"reservation_id": "PUNERT"}),
        ToolResult(call_id="a0", content="{}"),
        ToolCall(id="u0", name="check_status_bar", arguments={}, side="customer"),
        ToolResult(call_id="u0", content="ok"),
    )


@then("the calls made are the agent's read of PUNERT alone, with its arguments")
def made_calls(prefix: tuple[Turn, ...]) -> None:
    assert calls_made(prefix) == (
        ActionCall(name="get_reservation_details", arguments={"reservation_id": "PUNERT"}),
    )


@then(parsers.parse("the answer of a call to cancel FDZ0T5 reads '{text}'"))
def call_answer(text: str) -> None:
    assert answer_text(_answer("the cancellation of FDZ0T5")) == text


@then("the answer of the recorded looping reply is its first 300 characters")
def reply_answer() -> None:
    found = answer_text(_answer("the recorded looping reply"))
    assert len(LOOPING_REPLY) > ANSWER_CHARS
    assert found == LOOPING_REPLY[:300]


@then(parsers.parse('the answer of a refusal reads "{text}"'))
def refusal_answer(text: str) -> None:
    assert answer_text(ProposedAction(kind="refused"), "a plugin held the call") == text
    assert answer_text(ProposedAction(kind="none")) == "none"


@then("a point's answers keep each ask's answer in order")
def answers_kept() -> None:
    asked = [_answer("the recorded looping reply"), _lookup("FDZ0T5")]
    texts = [answer_text(a) for a in asked]
    found = answers_at(
        0, "missing_write", ["message", "new_read"], ["new_read", "message"],
        start_answers=texts, candidate_answers=texts[::-1],
    )  # fmt: skip
    assert found.start_answers == tuple(texts)
    assert found.candidate_answers == tuple(texts[::-1])
    assert (found.start_right, found.candidate_right) == (1, 1)
    assert "start_answers" not in answers_at(0, "kept", ["message"], ["message"]).model_dump()
