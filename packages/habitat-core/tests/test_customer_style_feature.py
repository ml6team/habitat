"""Step definitions for features/customer_style.feature (design note 122 §4, "Part 4 as
built"): a customer's style lives only in an environment variant, inside its id."""

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.comparison import load_comparison_spec
from habitat_core.environment import (
    CustomerVariant,
    EnvVariant,
    is_base,
    published_caveat,
    variant_id,
)
from habitat_core.problems import Problem

from .test_comparison_run import spec_data

scenarios("customer_style.feature")


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}
        self.refusal = ""
        self.variant: EnvVariant | None = None
        self.ids: tuple[str, str] = ("", "")


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def styled(style: str | None) -> dict[str, object]:
    customer: dict[str, object] = {"patience": 4}
    if style is not None:
        customer["style"] = style
    return {"department": "retail", "task_id": "1", "customer": customer}


@given("a comparison spec that sets a customer style")
def spec_with_style(ctx: Ctx) -> None:
    ctx.data = spec_data(customers={"pool": ["e4b"], "style": "Impatient."})


@given(parsers.parse("an environment variant whose customer style has {length:d} characters"))
def long_style(ctx: Ctx, length: int) -> None:
    ctx.data = styled("x" * length)


@given(parsers.parse('an environment variant with the customer style "{style}"'))
def with_style(ctx: Ctx, style: str) -> None:
    ctx.variant = EnvVariant.model_validate(styled(style))


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    if "kind" in ctx.data:
        found = load_comparison_spec(ctx.data, "experiments/comparison.yaml")
        assert isinstance(found, tuple), "the spec loaded"
        ctx.refusal = " ".join(f"{p.path} {p.message}" for p in found if isinstance(p, Problem))
        return
    try:
        EnvVariant.model_validate(ctx.data)
    except ValidationError as error:
        ctx.refusal = " ".join(
            ".".join(str(part) for part in e["loc"]) + " " + e["msg"] for e in error.errors()
        )


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert name in ctx.refusal, ctx.refusal


@when("its id is computed")
def ids(ctx: Ctx) -> None:
    assert ctx.variant is not None
    plain = ctx.variant.model_copy(
        update={"customer": CustomerVariant(patience=ctx.variant.customer.patience)}
    )
    ctx.ids = (variant_id(ctx.variant), variant_id(plain))


@then("it differs from the same variant without the style")
def differs(ctx: Ctx) -> None:
    styled_id, plain_id = ctx.ids
    assert styled_id != plain_id
    # A variant whose only change is a style is still a variant, not the base task.
    only_style = EnvVariant(department="retail", task_id="1", customer=CustomerVariant(style="V."))
    assert not is_base(only_style)


@then("a result on it is marked as not comparable to τ's published results")
def marked(ctx: Ctx) -> None:
    assert ctx.variant is not None
    caveat = published_caveat(ctx.variant)
    assert caveat is not None
    assert "not comparable" in caveat
    assert "style" in caveat
    plain = ctx.variant.model_copy(update={"customer": CustomerVariant(patience=4)})
    assert published_caveat(plain) is None


def test_a_variant_without_a_style_keeps_its_id() -> None:
    """Omitted when unset (note 122 §4): the id a variant had before styles existed."""
    found = EnvVariant.model_validate(styled(None))
    assert "style" not in found.model_dump(mode="json")["customer"]
