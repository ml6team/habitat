"""Step definitions for features/edit_plans.feature (design note 108 §4). Pure."""

import pytest
from hypothesis import given as given_
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.edits import (
    CLEARED,
    PINNED_TAIL,
    Clear,
    Edit,
    Note,
    Summarise,
    TurnView,
    apply_edits,
    edit_problems,
    pinned_turns,
)

scenarios("edit_plans.feature")


def turns() -> tuple[TurnView, ...]:
    """0 customer, 1 call, 2 result, 3 agent, 4 call, 5 result, then 4 more turns."""
    base = [
        TurnView(index=0, kind="message", role="customer", text="Cancel order #W1 please."),
        TurnView(
            index=1,
            kind="call",
            role="agent",
            text='find_user_id_by_email({"email": "a"})',
            pair="c1",
        ),
        TurnView(index=2, kind="result", role="tool", text="sara_doe_496 " * 40, pair="c1"),
        TurnView(index=3, kind="message", role="agent", text="I found your account."),
        TurnView(
            index=4,
            kind="call",
            role="agent",
            text='get_order_details({"order_id": "#W1"})',
            pair="c2",
        ),
        TurnView(
            index=5, kind="result", role="tool", text='{"status": "pending"} ' * 30, pair="c2"
        ),
    ]
    tail = [
        TurnView(index=6, kind="message", role="agent", text="Shall I cancel it?"),
        TurnView(index=7, kind="message", role="customer", text="Yes."),
        TurnView(index=8, kind="call", role="agent", text="cancel_pending_order(...)", pair="c3"),
        TurnView(index=9, kind="result", role="tool", text="cancelled", pair="c3"),
    ]
    return (*base, *tail)


class Ctx:
    def __init__(self) -> None:
        self.turns = turns()
        self.plans: list[tuple[Edit, ...]] = []
        self.problems: list[tuple[str, ...]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def summarise(start: int, end: int, text: str) -> Summarise:
    return Summarise.model_validate({"from": start, "to": end, "text": text})


def judge(ctx: Ctx) -> None:
    ctx.problems = [edit_problems(ctx.turns, plan) for plan in ctx.plans]


@given(
    'turns of a customer message, a call to "find_user_id_by_email", its result, an agent '
    'message, a call to "get_order_details", its result, and four more turns'
)
def the_turns(ctx: Ctx) -> None:
    assert len(ctx.turns) == 10


@when(parsers.parse("the plan summarises turns {start:d} to {end:d}"))
def plan_summarise(ctx: Ctx, start: int, end: int) -> None:
    ctx.plans.append((summarise(start, end, "Earlier: the account was found."),))
    judge(ctx)


@when("the plan clears the last tool result")
def plan_clear_last(ctx: Ctx) -> None:
    ctx.plans.append((Clear(turn=9),))
    judge(ctx)


@when(parsers.parse("the plan clears turn {turn:d}"))
def plan_clear(ctx: Ctx, turn: int) -> None:
    ctx.plans.append((Clear(turn=turn),))
    judge(ctx)


@when(parsers.parse("the plan summarises turns {start:d} to {end:d} and clears turn {turn:d}"))
def plan_overlap(ctx: Ctx, start: int, end: int, turn: int) -> None:
    ctx.plans.append((summarise(start, end, "Short."), Clear(turn=turn)))


@when(parsers.parse("another plan clears turn {turn:d}"))
def plan_out_of_range(ctx: Ctx, turn: int) -> None:
    ctx.plans.append((Clear(turn=turn),))
    judge(ctx)


@when(
    parsers.parse(
        "the plan summarises turns {start:d} to {end:d} with a text longer than the turns"
    )
)
def plan_longer(ctx: Ctx, start: int, end: int) -> None:
    ctx.plans.append((summarise(start, end, "y" * 499 + "."),))
    judge(ctx)


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    (problems,) = ctx.problems
    assert any(name in p for p in problems), problems


@then("both are refused")
def both_refused(ctx: Ctx) -> None:
    assert len(ctx.problems) == 2
    assert all(ctx.problems)


@then("it is accepted")
def accepted(ctx: Ctx) -> None:
    assert ctx.problems == [()]


@then(
    parsers.parse(
        'the edited view holds the call to "{name}" and "[cleared]" in place of its result'
    )
)
def view(ctx: Ctx, name: str) -> None:
    (plan,) = ctx.plans
    edited = apply_edits(ctx.turns, plan)
    assert name in edited[1].text
    assert edited[2].text == CLEARED
    assert len(edited) == len(ctx.turns)


@then("the original turns are unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.turns == turns()


# --- Property: an accepted plan never raises tokens or touches a pinned turn -----------------

edits = st.lists(
    st.one_of(
        st.builds(Clear, turn=st.integers(0, 11)),
        st.tuples(st.integers(0, 11), st.integers(0, 11), st.text(min_size=1, max_size=60)).map(
            lambda t: summarise(min(t[0], t[1]), max(t[0], t[1]), t[2])
        ),
        st.builds(Note, text=st.text(min_size=1, max_size=60)),
    ),
    max_size=4,
)


@settings(max_examples=400, deadline=None)
@given_(edits)
def test_an_accepted_plan_keeps_pinned_turns_and_never_raises_tokens(plan) -> None:
    found = turns()
    if edit_problems(found, plan):
        return
    edited = apply_edits(found, plan, notes=False)
    assert sum(len(t.text) for t in edited) // 4 <= sum(len(t.text) for t in found) // 4
    kept = {t.index: t for t in edited}
    for index in pinned_turns(found):
        assert kept.get(index) == found[index]
    assert len(pinned_turns(found)) >= PINNED_TAIL


def test_a_plan_s_notes_add_at_most_500_characters_in_all() -> None:
    """Note 108 §4: a step's notes may add at most 500 characters, however many there are."""
    found = turns()
    assert edit_problems(found, (Note(text="x" * 300),)) == ()
    assert edit_problems(found, (Note(text="x" * 300), Note(text="y" * 300)))
