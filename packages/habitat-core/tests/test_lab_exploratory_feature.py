"""Step definitions for features/lab_exploratory.feature (design note 102). Pure functions on
built logs and specs; the documents are read as files."""

import json
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab import LabSpec, step_cost
from habitat_core.lab_report import (
    EXPLORATORY,
    campaign_report,
    lab_report,
    plan_header,
    render_campaign,
    render_campaign_markdown,
    render_markdown,
    render_text,
)
from tests.lab_logs import finished_run

scenarios("lab_exploratory.feature")

REPO = Path(__file__).resolve().parents[3]
DOCUMENTS = ("README.md",)


class Ctx:
    def __init__(self) -> None:
        self.texts: dict[str, str] = {}
        self.spec: LabSpec | None = None
        self.layer = ""
        self.cost: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a finished layers run on the synthetic world")
def finished(ctx: Ctx) -> None:
    ctx.texts = {}
    ctx.report = lab_report(finished_run("synthetic"))  # type: ignore[attr-defined]


@when("its report is rendered as markdown and as JSON")
def rendered(ctx: Ctx) -> None:
    report = ctx.report  # type: ignore[attr-defined]
    assert report is not None
    ctx.texts = {
        "markdown": render_markdown(report),
        "text": render_text(report),
        "json": json.dumps(report.model_dump(mode="json")),
    }


@then("both carry the exploratory line")
def carry(ctx: Ctx) -> None:
    for name, text in ctx.texts.items():
        assert EXPLORATORY in text or json.dumps(EXPLORATORY)[1:-1] in text, name


@then("neither calls a gain unbiased")
def not_unbiased(ctx: Ctx) -> None:
    for name, text in ctx.texts.items():
        assert "unbiased" not in text.lower(), name


@given("two finished layers runs of a campaign on the synthetic world")
def campaign(ctx: Ctx) -> None:
    run = lab_report(finished_run("synthetic"))
    assert run is not None
    ctx.reports = [run, run.model_copy(update={"seed": 1})]  # type: ignore[attr-defined]


@when("the campaign report and a run's plan are rendered")
def campaign_rendered(ctx: Ctx) -> None:
    found = campaign_report(ctx.reports)  # type: ignore[attr-defined]
    ctx.texts = {
        "campaign": render_campaign(found),
        "campaign markdown": render_campaign_markdown(found),
        "campaign json": json.dumps(found.model_dump(mode="json")),
        "plan": "\n".join(
            plan_header("layers-retail", "gus", ("retail",), "synthetic", publishable=False)
        ),
    }


@when("the README is read")
def documents(ctx: Ctx) -> None:
    ctx.texts = {name: (REPO / name).read_text(encoding="utf-8") for name in DOCUMENTS}


@then("it calls no first-step gain unbiased")
def none_unbiased(ctx: Ctx) -> None:
    for name, text in ctx.texts.items():
        lines = [line for line in text.splitlines() if "unbiased" in line.lower()]
        assert lines == [], (name, lines)


def spec(layers: dict[str, Any]) -> LabSpec:
    return LabSpec.model_validate(
        {
            "version": 0,
            "kind": "layers",
            "agent": "gus",
            "departments": ["retail"],
            "seeds": [0],
            "budget": {"tokens": 10_000_000},
            "panel": {"tasks": 10, "repeats": 1},
            "layers": layers,
            "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        }
    )


@given(
    parsers.parse(
        "a layers spec whose environment layer searches {targets:d} targets with {rollouts:d} "
        "rollouts and k of {k:d}, then runs a round of {budget:d} episodes"
    )
)
def environment_spec(ctx: Ctx, targets: int, rollouts: int, k: int, budget: int) -> None:
    ctx.spec = spec(
        {
            "environment": {
                "targets": targets, "rollouts": rollouts, "k": k, "budget": budget,
                "minibatch": 2, "validation_limit": 1,
            }
        }
    )  # fmt: skip
    ctx.layer = "environment"


@given(parsers.parse("a layers spec whose prompt layer runs a round of {budget:d} episodes"))
def prompt_spec(ctx: Ctx, budget: int) -> None:
    ctx.spec = spec({"prompt": {"budget": budget, "minibatch": 2, "validation_limit": 1}})
    ctx.layer = "prompt"


@when(parsers.parse("the {layer} step is estimated with a panel of {panel:d}"))
def estimated(ctx: Ctx, layer: str, panel: int) -> None:
    assert ctx.spec is not None
    ctx.cost = step_cost(
        layer,  # type: ignore[arg-type]
        ctx.spec,
        panel=panel,
        episode=(0.01, 1_000),
        option_episode=None,
        round_usd=0.5,
        round_tokens=100,
    )


@then(parsers.re(r"the estimate counts .* = (?P<n>\d+) episodes"))
def counts(ctx: Ctx, n: str) -> None:
    assert ctx.cost.episodes == int(n)


@then(parsers.parse("the estimate counts {n:d} episodes and one round's reflection"))
def counts_with_reflection(ctx: Ctx, n: int) -> None:
    assert ctx.cost.episodes == n
    assert ctx.cost.usd == pytest.approx(n * 0.01 + 0.5)
