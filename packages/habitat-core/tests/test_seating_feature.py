"""Step definitions for features/seating.feature (design note 174, B174.1)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab import LabSpec, lab_problems, load_lab_spec

scenarios("../features/seating.feature")

SPEC = (
    Path(__file__).resolve().parents[3]
    / "examples/commerce-demo/constitution/experiments/harness-commerce-lab-v2-workstation-1.yaml"
)


@dataclass
class Ctx:
    spec: LabSpec | None = None
    seats: dict[str, str] = field(default_factory=dict[str, str])
    problems: tuple[Any, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse("the overnight harness spec naming {a} and {b}"))
def overnight(ctx: Ctx, a: str, b: str) -> None:
    data = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    data["harness"]["agents"] = [a, b]
    loaded = load_lab_spec(data, "experiments/harness-commerce-lab-v2-workstation-1.yaml")
    assert isinstance(loaded, LabSpec), loaded
    ctx.spec = loaded


@given("an environment where kai serves telecom alone and gus, jun and lena serve retail")
def environment(ctx: Ctx) -> None:
    ctx.seats = {"kai": "telecom", "gus": "retail", "jun": "retail", "lena": "retail"}


@given(
    "an environment where kai serves telecom alone, fatima banking_knowledge alone and gus, jun "
    "and lena serve retail"
)
def environment_with_fatima(ctx: Ctx) -> None:
    ctx.seats = {
        "kai": "telecom", "fatima": "banking_knowledge",
        "gus": "retail", "jun": "retail", "lena": "retail",
    }  # fmt: skip


def _check(ctx: Ctx, seats: Mapping[str, str] | None) -> None:
    assert ctx.spec is not None
    ctx.problems = lab_problems(
        ctx.spec, "experiments/harness-commerce-lab-v2-workstation-1.yaml",
        badges={}, options=(), priced=True, validation={}, seats=seats,
    )  # fmt: skip


@when("the spec is checked against the environment's seating")
def checked(ctx: Ctx) -> None:
    _check(ctx, ctx.seats)


@when("the spec is checked with no seating")
def checked_without(ctx: Ctx) -> None:
    _check(ctx, None)


@then(parsers.parse('it is refused naming "{path}" with "{words}"'))
def refused(ctx: Ctx, path: str, words: str) -> None:
    assert any(p.path == path and words in p.message for p in ctx.problems), ctx.problems


@then("it is accepted")
def accepted(ctx: Ctx) -> None:
    assert ctx.problems == (), ctx.problems
