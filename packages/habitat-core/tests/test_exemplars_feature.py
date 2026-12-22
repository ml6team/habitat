"""Step definitions for features/exemplars.feature (design note 107 §5). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import Exemplar, exemplar_chain
from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.exemplars import (
    Played,
    deduplicated,
    demonstration,
    next_exemplars,
    select_exemplars,
)
from tests.context_samples import exemplar

scenarios("exemplars.feature")


class Ctx:
    def __init__(self) -> None:
        self.played: list[Played] = []
        self.built: list[Exemplar | None] = []
        self.pool: list[Exemplar] = []
        self.selections: list[tuple[Exemplar, ...]] = []
        self.current: tuple[Exemplar, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _transcript(calls: list[tuple[str, dict[str, object], bool]]) -> tuple[Turn, ...]:
    turns: list[Turn] = [Message(role="customer", content="Please cancel order #12.")]
    for index, (name, arguments, error) in enumerate(calls):
        turns.append(ToolCall(id=f"c{index}", name=name, arguments=arguments))  # type: ignore[arg-type]
        turns.append(ToolResult(call_id=f"c{index}", content="ok", error=error))
    turns.append(Message(role="agent", content="Your order is cancelled."))
    return tuple(turns)


def _played(
    episode: str, *, split: str = "train", passed: bool = True, calls: list | None = None
) -> Played:
    return Played(
        episode=episode,
        split=split,
        passed=passed,
        department="retail",
        process="cancel_order",
        transcript=_transcript(calls or [("find_user", {"email": "a@b.c"}, False)]),
    )


@given("a train episode that failed")
def failed(ctx: Ctx) -> None:
    ctx.played.append(_played("t1", passed=False))


@given("a validation episode that passed")
def validation(ctx: Ctx) -> None:
    ctx.played.append(_played("v1", split="validation"))


@when("demonstrations are built from them")
def build_all(ctx: Ctx) -> None:
    ctx.built = [demonstration(p) for p in ctx.played]


@then("there are none")
def none_built(ctx: Ctx) -> None:
    assert all(b is None for b in ctx.built)


@given(
    'a passing train episode whose agent called "find_user" with an error, "find_user", '
    '"get_order", "get_order" again with the same arguments and "cancel_order"'
)
def messy(ctx: Ctx) -> None:
    ctx.played.append(
        _played(
            "t2",
            calls=[
                ("find_user", {"email": "x"}, True),
                ("find_user", {"email": "a@b.c"}, False),
                ("get_order", {"order_id": "#12"}, False),
                ("get_order", {"order_id": "#12"}, False),
                ("cancel_order", {"order_id": "#12", "reason": "no longer needed"}, False),
            ],
        )
    )


@when("its demonstration is built")
def build_one(ctx: Ctx) -> None:
    ctx.built = [demonstration(ctx.played[-1])]


@then(parsers.parse('its steps are "{a}", "{b}" and "{c}"'))
def steps(ctx: Ctx, a: str, b: str, c: str) -> None:
    built = ctx.built[0]
    assert built is not None
    assert exemplar_chain(built) == (a, b, c)


@then("its request is the customer's first message and its closing the agent's last")
def request_closing(ctx: Ctx) -> None:
    built = ctx.built[0]
    assert built is not None
    assert built.request == "Please cancel order #12."
    assert built.closing == "Your order is cancelled."
    assert built.episode == "t2"
    assert built.scope.process == "cancel_order"


@given(parsers.parse("a passing train episode with {n:d} distinct calls"))
def long_path(ctx: Ctx, n: int) -> None:
    ctx.played.append(_played("t3", calls=[(f"tool_{i}", {}, False) for i in range(n)]))


@then("there is none")
def none_one(ctx: Ctx) -> None:
    assert ctx.built == [None]


@given(
    'two passing train demonstrations of "find_user", "get_order" and "cancel_order" in the '
    "scope retail and cancel_order"
)
def two_same(ctx: Ctx) -> None:
    tools = ("find_user", "get_order", "cancel_order")
    ctx.pool = [
        exemplar(
            "e-00000001",
            tools,
            process="cancel_order",
            request="Please cancel my order now.",
            episode="t1",
        ),
        exemplar("e-00000002", tools, process="cancel_order", request="Cancel it.", episode="t2"),
    ]


@given("the second has the shorter request")
def shorter(ctx: Ctx) -> None:
    assert len(ctx.pool[1].request) < len(ctx.pool[0].request)


@when("they are deduplicated")
def dedupe(ctx: Ctx) -> None:
    ctx.selections = [deduplicated(tuple(ctx.pool))]


@then("only the second remains")
def second_remains(ctx: Ctx) -> None:
    assert ctx.selections[0] == (ctx.pool[1],)


@given(
    parsers.parse(
        "passing train demonstrations with {chains:d} distinct tool chains over {processes:d} "
        "processes"
    )
)
def varied(ctx: Ctx, chains: int, processes: int) -> None:
    names = [f"process_{p}" for p in range(processes)]
    ctx.pool = [
        exemplar(
            f"e-{i:08x}",
            (*tuple(f"tool_{j}" for j in range(i % 3 + 1)), f"write_{i}"),
            process=names[i % processes],
            episode=f"t{i}",
        )
        for i in range(chains)
    ]


@when("exemplars are selected twice from them")
def select_twice(ctx: Ctx) -> None:
    ctx.selections = [select_exemplars(tuple(ctx.pool)), select_exemplars(tuple(ctx.pool))]


@then(
    parsers.parse(
        "each selection holds {k:d} exemplars with distinct tool chains covering all "
        "{processes:d} processes"
    )
)
def selection_shape(ctx: Ctx, k: int, processes: int) -> None:
    for chosen in ctx.selections:
        assert len(chosen) == k
        assert len({exemplar_chain(e) for e in chosen}) == k
        assert len({e.scope.process for e in chosen}) == processes


@then("the two selections are equal")
def equal_selections(ctx: Ctx) -> None:
    assert ctx.selections[0] == ctx.selections[1]


@given(parsers.parse('a selection of 4 exemplars of which two share the process "{process}"'))
def current_four(ctx: Ctx, process: str) -> None:
    ctx.current = (
        exemplar("e-00000011", ("a", "b"), process="cancel_order", episode="t1"),
        exemplar("e-00000012", ("c", "d"), process="address", episode="t2"),
        exemplar("e-00000013", ("e", "f"), process=process, episode="t3"),
        exemplar("e-00000014", ("g", "h", "i"), process=process, episode="t4"),
    )


@given(parsers.parse('an unused demonstration for the process "{process}"'))
def unused(ctx: Ctx, process: str) -> None:
    ctx.pool = [*ctx.current, exemplar("e-00000015", ("j", "k"), process=process, episode="t5")]


@when("the next selection is proposed")
def propose(ctx: Ctx) -> None:
    ctx.selections = [next_exemplars(ctx.current, tuple(ctx.pool))]


@then(parsers.parse('the longer of the two "{process}" exemplars is replaced by the "{other}" one'))
def replaced(ctx: Ctx, process: str, other: str) -> None:
    chosen = ctx.selections[0]
    ids = {e.id for e in chosen}
    assert "e-00000014" not in ids
    assert "e-00000015" in ids
    assert len(chosen) == 4
    assert {e.scope.process for e in chosen} == {"cancel_order", "address", process, other}
