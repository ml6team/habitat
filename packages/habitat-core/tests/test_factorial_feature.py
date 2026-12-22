"""Step definitions for features/factorial.feature (design note 105 §6), and the Shapley sum
as a Hypothesis property (B105.12)."""

import itertools

import pytest
from hypothesis import given as given_example
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.factorial import (
    Candidate,
    Cell,
    CellMeans,
    cells,
    compose,
    interactions,
    main_effects,
    shapley,
)
from habitat_core.problems import Problems

scenarios("factorial.feature")


class Ctx:
    def __init__(self) -> None:
        self.candidates: tuple[Candidate, ...] = ()
        self.built: tuple[Cell, ...] | Problems = ()
        self.means: CellMeans = {}
        self.main: dict[str, float] = {}
        self.interactions: dict[tuple[str, str], float] = {}
        self.shapley: dict[str, float] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a context candidate and a harness candidate that both change the context")
def clashing(ctx: Ctx) -> None:
    ctx.candidates = (
        Candidate(layer="context", changes={"context": "instructions-v2"}),
        Candidate(layer="harness", changes={"harness": "profile-v3", "context": "tools-first"}),
    )


@given(
    parsers.parse(
        'a model candidate choosing "{option}" for {module} and a context candidate with new '
        "instructions"
    )
)
def composable(ctx: Ctx, option: str, module: str) -> None:
    ctx.candidates = (
        Candidate(layer="model", changes={f"model_options.{module}": option}),
        Candidate(layer="context", changes={"context": "instructions-v2"}),
    )


@when("the factorial is built")
def build(ctx: Ctx) -> None:
    ctx.built = cells(ctx.candidates)


@then(parsers.parse('it is refused naming the field "{field}"'))
def refused(ctx: Ctx, field: str) -> None:
    assert isinstance(ctx.built, tuple)
    problems = [p for p in ctx.built if not isinstance(p, Cell)]
    assert any(f"field {field!r}" in p.message for p in problems), ctx.built


@then(
    parsers.parse("it has {count:d} cells: the baseline, each candidate alone, and both together")
)
def four_cells(ctx: Ctx, count: int) -> None:
    built = [c for c in ctx.built if isinstance(c, Cell)]
    assert len(built) == count == len(ctx.built)
    assert [c.layers for c in built] == [(), ("model",), ("context",), ("model", "context")]
    model, context = ctx.candidates
    assert built[0].changes == {}
    assert built[1].changes == model.changes
    assert built[2].changes == context.changes
    assert built[3].changes == {**model.changes, **context.changes}


def test_a_cell_composes_onto_the_baseline() -> None:
    model = Candidate(layer="model", changes={"model_options.resolve": "lite-low"})
    baseline = {"model_options.resolve": "flash-low", "context": "instructions-v1"}
    built = cells((model,))
    assert not any(not isinstance(c, Cell) for c in built)
    both = [c for c in built if isinstance(c, Cell)][-1]
    assert compose(baseline, both) == {
        "model_options.resolve": "lite-low",
        "context": "instructions-v1",
    }


def test_two_candidates_of_one_layer_are_refused() -> None:
    first = Candidate(layer="context", changes={"context": "a"})
    second = Candidate(layer="context", changes={"memory": "b"})
    refused = cells((first, second))
    assert any("context" in p.message for p in refused if not isinstance(p, Cell))


@given(parsers.parse("cell success rates: {rates}"))
def cell_rates(ctx: Ctx, rates: str) -> None:
    names = {"baseline": frozenset(), "model": frozenset({"model"})}
    names |= {"context": frozenset({"context"}), "both": frozenset({"model", "context"})}
    parsed = (part.split(" ") for part in rates.split(", "))
    ctx.means = {names[name]: float(rate) for name, rate in parsed}


@when("the effects are estimated")
def estimate(ctx: Ctx) -> None:
    layers = ("model", "context")
    ctx.main = main_effects(layers, ctx.means)
    ctx.interactions = interactions(layers, ctx.means)
    ctx.shapley = shapley(layers, ctx.means)


@then(parsers.parse("the model's main effect is {model:g} and the context's {context:g}"))
def main_effect(ctx: Ctx, model: float, context: float) -> None:
    assert ctx.main == pytest.approx({"model": model, "context": context})


@then(parsers.parse("the interaction is {value:g}"))
def interaction(ctx: Ctx, value: float) -> None:
    assert ctx.interactions == pytest.approx({("model", "context"): value})


@then(
    parsers.parse(
        "the Shapley values are {model:g} for the model and {context:g} for the context, "
        "summing to {total:g}"
    )
)
def shapley_values(ctx: Ctx, model: float, context: float, total: float) -> None:
    assert ctx.shapley == pytest.approx({"model": model, "context": context})
    assert sum(ctx.shapley.values()) == pytest.approx(total)


LAYERS = ("model", "context", "harness", "organisation")


@given_example(
    st.integers(min_value=1, max_value=4).flatmap(
        lambda k: st.lists(st.floats(min_value=0, max_value=1), min_size=2**k, max_size=2**k).map(
            lambda rates: (LAYERS[:k], rates)
        )
    )
)
def test_shapley_values_sum_to_the_full_configurations_gain(
    example: tuple[tuple[str, ...], list[float]],
) -> None:
    """B105.12: for any k layers and any cell means, the Shapley values sum to the full
    configuration's mean minus the baseline's (efficiency)."""
    layers, rates = example
    subsets = [
        frozenset(chosen)
        for size in range(len(layers) + 1)
        for chosen in itertools.combinations(layers, size)
    ]
    means = dict(zip(subsets, rates, strict=True))
    values = shapley(layers, means)
    assert sum(values.values()) == pytest.approx(
        means[frozenset(layers)] - means[frozenset()], abs=1e-9
    )
