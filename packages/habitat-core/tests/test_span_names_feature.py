"""Step definitions for features/span_names.feature (design note 163 §2): the derived columns
read the GenAI conventions' current names and their older ones, and an agent's or a tool's
operation is no model call."""

from typing import Any

import pytest
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.trace_record import Derived, Span, derive

scenarios("span_names.feature")


def _value(value: object) -> dict[str, JsonValue]:
    if isinstance(value, int):
        return {"intValue": str(value)}
    return {"stringValue": str(value)}


class Ctx:
    def __init__(self) -> None:
        self.attributes: list[JsonValue] = []
        self.derived: Derived | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _given(ctx: Ctx, **pairs: Any) -> None:
    ctx.attributes = [{"key": k, "value": _value(v)} for k, v in pairs.items()]


@given(parsers.parse('a span with gen_ai.operation.name "{operation}"'))
def _(ctx: Ctx, operation: str) -> None:
    _given(ctx, **{"gen_ai.operation.name": operation})


@given(
    'a span carrying gen_ai.system "acme", gen_ai.usage.reasoning_tokens 7 and '
    "gen_ai.usage.cache_creation.input_tokens 3"
)
def _(ctx: Ctx) -> None:
    _given(
        ctx,
        **{
            "gen_ai.operation.name": "chat",
            "gen_ai.system": "acme",
            "gen_ai.usage.reasoning_tokens": 7,
            "gen_ai.usage.cache_creation.input_tokens": 3,
        },
    )


@given(
    'a span carrying gen_ai.provider.name "new" and gen_ai.system "old", '
    "gen_ai.usage.reasoning.output_tokens 9 and gen_ai.usage.reasoning_tokens 7"
)
def _(ctx: Ctx) -> None:
    _given(
        ctx,
        **{
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "new",
            "gen_ai.system": "old",
            "gen_ai.usage.reasoning.output_tokens": 9,
            "gen_ai.usage.reasoning_tokens": 7,
        },
    )


def _span(ctx: Ctx) -> Span:
    return Span(
        trace_id="0" * 32, span_id="1" * 16, name="x", start_time_unix_nano=1,
        end_time_unix_nano=2, attributes=tuple(ctx.attributes),
    )  # fmt: skip


@when("its derived columns are computed")
def _(ctx: Ctx) -> None:
    ctx.derived = derive(_span(ctx))


@then(parsers.parse('its call is "{call}"'))
def _(ctx: Ctx, call: str) -> None:
    assert ctx.derived is not None
    assert ctx.derived.call == call


@then('its provider is "acme", its reasoning tokens 7 and its cache writes 3')
def _(ctx: Ctx) -> None:
    assert ctx.derived is not None
    found = (ctx.derived.provider, ctx.derived.reasoning_tokens, ctx.derived.cache_write_tokens)
    assert found == ("acme", 7, 3)


@then("its attributes are the ones it was given, name for name")
def _(ctx: Ctx) -> None:
    span = _span(ctx)
    assert [a["key"] for a in span.attributes] == [a["key"] for a in ctx.attributes]  # type: ignore[index]
    assert "gen_ai.provider.name" not in {a["key"] for a in span.attributes}  # type: ignore[index]


@then('its provider is "new" and its reasoning tokens 9')
def _(ctx: Ctx) -> None:
    assert ctx.derived is not None
    assert (ctx.derived.provider, ctx.derived.reasoning_tokens) == ("new", 9)
