"""Properties of the harness profile's pure parts (design note 041, B041.1 to B041.3)."""

import math
from typing import cast

from habitat_core.domain import ToolSpec
from habitat_core.harness import HarnessSettings
from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from habitat_rollout.core.harness import argument_repair, offered_tools
from habitat_rollout.core.loop import (
    LOOKUP_HOLDS,
    CallTools,
    LoopState,
    Proposal,
    ProposedCall,
    Say,
    Stop,
    after_results,
    next_action,
    settings_of,
    with_plan,
)

TOOL_NAMES = ("find", "cancel", "refund", "ghost")


def spec(name: str) -> ToolSpec:
    return ToolSpec(name=name, description=f"{name}.", parameters={}, kind="read")


SESSION = tuple(spec(n) for n in ("find", "cancel", "refund"))
names = st.sampled_from(TOOL_NAMES)
proposals = st.builds(
    Proposal,
    reply=st.sampled_from(("", "hello", "Is there anything else?", "Have a great day!")),
    calls=st.lists(
        st.builds(ProposedCall, name=names, arguments=st.sampled_from(({}, {"o": "W1"}))),
        max_size=2,
    ).map(tuple),
)
EVERY_MIDDLEWARE = (
    "argument_repair",
    "end_checklist",
    "follow_plan",
    "lookup_first",
    "loop_guard",
    "retry_before_reply",
)


@given(
    st.lists(proposals, max_size=50),
    st.lists(st.sampled_from(("find", "cancel", "refund")), max_size=3),
)
def test_b041_1_a_hidden_tool_is_never_called(steps: list[Proposal], hidden: list[str]) -> None:
    settings = HarnessSettings.model_validate(
        {"hidden_tools": hidden, "middleware": list(EVERY_MIDDLEWARE)}
    )
    offered = frozenset(t.name for t in offered_tools(SESSION, settings))
    assert offered.isdisjoint(hidden)
    state = LoopState()
    for proposal in steps:
        state, action = next_action(state, proposal, offered, settings_of(settings))
        if isinstance(action, CallTools):
            assert not {c.name for c in action.calls} & set(hidden)
            assert all(c.name in offered for c in action.calls)
        if isinstance(action, Stop):
            break


@given(
    st.lists(proposals, max_size=80),
    st.integers(min_value=1, max_value=30),
    st.lists(st.booleans(), max_size=80),
)
def test_b041_2_no_episode_takes_more_steps_than_its_limit(
    steps: list[Proposal], limit: int, errors: list[bool]
) -> None:
    settings = HarnessSettings.model_validate(
        {"max_steps": limit, "middleware": list(EVERY_MIDDLEWARE)}
    )
    loop = settings_of(settings)
    state = with_plan(LoopState(), ("find", "cancel"))
    for index, proposal in enumerate(steps):
        state, action = next_action(state, proposal, frozenset({"find", "cancel"}), loop)
        if isinstance(action, Stop):
            break
        if isinstance(action, CallTools):
            failed = errors[index] if index < len(errors) else False
            state = after_results(state, failed)
    assert state.steps <= limit


# --- argument_repair ----------------------------------------------------------------------

SCALAR_TYPES = ("string", "integer", "number", "boolean")
property_schemas = st.one_of(
    st.sampled_from(SCALAR_TYPES).map(lambda t: {"type": t, "title": "P"}),
    st.just({"type": "object"}),
    st.just({"anyOf": [{"type": "integer"}, {"type": "null"}]}),
    st.just({"type": ["string", "null"]}),
    st.just({"anyOf": [{"type": "string"}, {"type": "integer"}]}),
    st.just({"$ref": "#/$defs/Thing"}),
    st.just({}),
)
scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-1000, max_value=1000),
    st.floats(allow_nan=False, allow_infinity=False, width=32),
    st.sampled_from(("12", "-3", "1.5", "true", "False", "ada@example.org", "", " 7 ")),
)


# The garbled form a small model writes: the value packed into `type` with broken quotes.
garbled = st.builds(
    lambda kind, text: {"type": f'{kind}": "{text}'},
    st.sampled_from(("string", "integer", "query", "")),
    st.sampled_from(("M1005", "ada@example.org", "", '"', " 7 ", 'a": "b')),
)


def wrapped(inner: st.SearchStrategy[JsonValue]) -> st.SearchStrategy[JsonValue]:
    return st.one_of(
        inner,
        garbled,
        inner.map(lambda v: {"type": "string", "value": v}),
        inner.map(lambda v: {"title": "Query", "type": "string", "value": v, "format": "email"}),
        st.just({"title": "Query", "type": "string"}),
        st.just({"type": "integer", "description": "an id"}),
        st.dictionaries(st.sampled_from(("a", "value", "type")), inner, max_size=2),
    )


values: st.SearchStrategy[JsonValue] = st.recursive(
    scalars, lambda inner: wrapped(inner) | st.lists(inner, max_size=2), max_leaves=6
)
argument_names: st.SearchStrategy[str] = st.sampled_from(
    ("query", "order", "count", "flag", "extra")
)


@st.composite
def calls(draw: st.DrawFn) -> tuple[dict[str, JsonValue], dict[str, JsonValue]]:
    properties: dict[str, JsonValue] = dict(
        draw(st.dictionaries(argument_names, property_schemas, max_size=4))
    )
    arguments: dict[str, JsonValue] = dict(
        draw(st.dictionaries(argument_names, values, max_size=4))
    )
    schema: dict[str, JsonValue] = {"type": "object", "properties": cast(JsonValue, properties)}
    return arguments, schema


def unwrapped_chain(value: JsonValue) -> list[JsonValue]:
    """The value and every value nested under a `value` key inside it, outermost first."""
    chain = [value]
    while isinstance(chain[-1], dict) and "value" in chain[-1]:
        chain.append(cast(dict[str, JsonValue], chain[-1])["value"])
    return chain


def written_inside(output: JsonValue, chain: list[JsonValue]) -> bool:
    """A recovered garbled value: non-empty text the model wrote inside a schema's `type`."""
    return (
        isinstance(output, str)
        and output != ""
        and any(
            isinstance(node, dict)
            and isinstance(node.get("type"), str)
            and output in cast(str, node["type"])
            for node in chain
        )
    )


def derives_from(output: JsonValue, source: JsonValue) -> bool:
    """`output` is `source`, or a scalar coercion of it: never a value it does not hold."""
    if output == source and type(output) is type(source):
        return True
    if isinstance(source, str):
        text = source.strip()
        if isinstance(output, bool):
            return text.lower() == str(output).lower()
        if isinstance(output, int | float):
            try:
                return math.isclose(float(text), float(output))
            except ValueError:
                return False
    if isinstance(output, str) and isinstance(source, bool | int | float):
        return output in (str(source).lower(), str(source), repr(source))
    if isinstance(output, int) and isinstance(source, float):
        return float(output) == source
    return False


@given(calls())
def test_b041_3_argument_repair_never_invents_a_value(
    call: tuple[dict[str, JsonValue], dict[str, JsonValue]],
) -> None:
    arguments, schema = call
    repaired = argument_repair(arguments, schema)
    assert set(repaired) <= set(arguments)
    for key, value in repaired.items():
        chain = unwrapped_chain(arguments[key])
        assert any(derives_from(value, source) for source in chain) or written_inside(
            value, chain
        ), (key, arguments[key], value)


@given(calls())
def test_b041_3_argument_repair_is_idempotent(
    call: tuple[dict[str, JsonValue], dict[str, JsonValue]],
) -> None:
    arguments, schema = call
    once = argument_repair(arguments, schema)
    assert argument_repair(once, schema) == once


def test_a_schema_wrapped_value_is_unwrapped_and_an_integer_text_coerced() -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"query": {"type": "string"}, "count": {"type": "integer"}},
    }
    arguments: dict[str, JsonValue] = {
        "query": {"type": "string", "value": {"title": "Q", "type": "string", "value": "ada"}},
        "count": "12",
        "extra": {"type": "string", "value": "kept"},
    }
    assert argument_repair(arguments, schema) == {
        "query": "ada",
        "count": 12,
        "extra": {"type": "string", "value": "kept"},
    }


def test_an_object_property_is_left_alone() -> None:
    schema: dict[str, JsonValue] = {"type": "object", "properties": {"filter": {"type": "object"}}}
    arguments: dict[str, JsonValue] = {"filter": {"type": "string", "value": "x"}}
    assert argument_repair(arguments, schema) == arguments


def test_a_garbled_value_is_recovered_only_for_a_string_argument() -> None:
    garble: JsonValue = {"type": 'string": "M1005'}
    for kind, expected in (("string", {"query": "M1005"}), ("integer", {})):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"query": {"type": kind}},
        }
        assert argument_repair({"query": garble}, schema) == expected


plans = st.lists(st.sampled_from(("find", "cancel", "refund")), max_size=3, unique=True).map(tuple)


@given(st.lists(proposals, max_size=60), plans)
def test_b041_17_lookup_first_holds_at_most_three_times_and_never_after_a_call(
    steps: list[Proposal], plan: tuple[str, ...]
) -> None:
    settings = HarnessSettings.model_validate({"middleware": list(EVERY_MIDDLEWARE)})
    loop = settings_of(settings).model_copy(update={"lookup_tools": ("find",)})
    state = with_plan(LoopState(), plan)
    for proposal in steps:
        before = state
        state, action = next_action(state, proposal, frozenset({"find", "cancel"}), loop)
        if state.lookup_holds > before.lookup_holds:
            assert before.tool_calls == 0
        if isinstance(action, Stop):
            break
    assert state.lookup_holds <= LOOKUP_HOLDS


@given(st.lists(proposals, max_size=60), plans)
def test_b041_19_each_planned_step_holds_back_at_most_once(
    steps: list[Proposal], plan: tuple[str, ...]
) -> None:
    settings = HarnessSettings.model_validate({"middleware": ["follow_plan", "loop_guard"]})
    loop = settings_of(settings)
    state = with_plan(LoopState(), plan)
    for proposal in steps:
        state, action = next_action(state, proposal, frozenset({"find", "cancel", "refund"}), loop)
        if isinstance(action, Stop):
            break
    assert len(state.plan_held) == len(set(state.plan_held))
    assert set(state.plan_held) <= set(plan)


def test_without_a_plan_follow_plan_holds_nothing() -> None:
    loop = settings_of(HarnessSettings.model_validate({"middleware": ["follow_plan"]}))
    state, action = next_action(LoopState(), Proposal(reply="hello"), frozenset({"find"}), loop)
    assert action == Say(content="hello")
    assert state.plan_held == ()
