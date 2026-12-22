"""Step definitions for features/agents.feature (design note 159, B159.42 and B159.45).
Offline: the learn service is a function that keeps what it was asked, and the run's meter
reads no stream, so its reading is control's own records of admitted and finished work."""

import dataclasses
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from click import unstyle
from habitat_core.episodes import Usage
from habitat_core.meter import parse_tag
from habitat_core.traces import meter_tag_of
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.shell.agents import AgentCaps, AgentRun, run_agent
from habitat_control.shell.meter import Cap, RunMeter, Units
from habitat_control.shell.runner import Settings, meter_price

from .fake_services import copy_reference, settings_for

scenarios("agents.feature")

BODY: dict[str, object] = {
    "scope": "department:billing",
    "question": "Where does billing fail?",
    "servers": [{"name": "traces", "url": "http://dataset-traces:8080/mcp"}],
}
DIAGNOSES = [{"failure_class": "refunds issued without a lookup"}, {"failure_class": "other"}]


class Ctx:
    def __init__(self, tmp: Path) -> None:
        found = settings_for(copy_reference(tmp), tmp / "runs")
        keys = {role: f"hab-key-{role}" for role in found.workspace.models.roles}
        # The stub profile's routes are priced, so a cap has a cost on the meter.
        self.settings: Settings = dataclasses.replace(
            found, profile="stub", transport="gateway",
            gateway_url="http://gateway:3000", keys=keys,
        )  # fmt: skip
        self.data = tmp / "runs"
        self.meter: RunMeter | None = None
        self.agent = ""
        self.loop = ""
        self.caps = AgentCaps()
        self.asked: list[tuple[str, Mapping[str, object]]] = []
        self.answer: dict[str, object] | None = None
        self.reported: tuple[Usage, ...] = ()
        self.ran: AgentRun | None = None

    def post(self, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        self.asked.append((path, body))
        if self.answer is None:
            raise httpx.ConnectError("no route to the learn service")
        # The agent reports each model's usage under the role of the endpoint it was given.
        roles = dict.fromkeys(
            str(_endpoint(body, name)["role"]) for name in ("model", "second_model")
        )
        self.reported = tuple(
            Usage(role=role, calls=4, input_tokens=90_000, output_tokens=6_000) for role in roles
        )
        return {**self.answer, "usage": [u.model_dump(mode="json") for u in self.reported]}

    def open_meter(self, run: str, budget: float | None) -> None:
        self.meter = RunMeter.open(self.data / run, run, None, self.settings.workspace.prices)
        if budget is not None:
            self.meter.caps = (Cap("run", budget),)


def _endpoint(body: Mapping[str, object], name: str) -> dict[str, Any]:
    found = body[name]
    assert isinstance(found, dict)
    return found  # type: ignore[return-value]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def ran(ctx: Ctx) -> AgentRun:
    assert ctx.ran is not None
    return ctx.ran


def request(ctx: Ctx) -> Mapping[str, object]:
    assert len(ctx.asked) == 1
    return ctx.asked[0][1]


@given(parsers.parse('a metered run "{run}" with a budget of {budget:f}'))
def budgeted(ctx: Ctx, run: str, budget: float) -> None:
    ctx.open_meter(run, budget)


@given(parsers.parse('a metered run "{run}" on a lab runner model, with no budget'))
def on_lab_runner(ctx: Ctx, run: str) -> None:
    ctx.settings = dataclasses.replace(
        ctx.settings, profile="workstation_fast", lab_runner="claude-code"
    )
    ctx.open_meter(run, None)


@given("no run beside the agent")
def no_run(ctx: Ctx) -> None:
    ctx.meter = None


@given(parsers.parse('an agent "{agent}" for the loop "{loop}" capped at {tokens:d} tokens'))
def agent(ctx: Ctx, agent: str, loop: str, tokens: int) -> None:
    ctx.agent, ctx.loop, ctx.caps = agent, loop, AgentCaps(tokens=tokens)


@given("a learn service that answers with two diagnoses and the usage of both models")
def answers(ctx: Ctx) -> None:
    ctx.answer = {"diagnoses": DIAGNOSES, "refused": [], "iterations": 4, "error": None}


@given(parsers.parse('a learn service that answers with the error "{text}" and its usage'))
def answers_error(ctx: Ctx, text: str) -> None:
    ctx.answer = {"diagnoses": [], "refused": [], "iterations": 7, "error": text}


@given("a learn service that does not answer")
def silent(ctx: Ctx) -> None:
    ctx.answer = None


@when("control runs the agent beside the run")
def runs(ctx: Ctx) -> None:
    ctx.ran = run_agent(
        ctx.settings, ctx.meter, agent=ctx.agent, loop=ctx.loop, caps=ctx.caps,
        body=BODY, post=ctx.post,
    )  # fmt: skip


@then(parsers.parse('the agent is not admitted, with the meter\'s reason "{reason}"'))
def not_admitted(ctx: Ctx, reason: str) -> None:
    found = ran(ctx)
    assert not found.admitted
    assert found.reason.startswith("not admitted: ")
    assert reason in found.reason
    assert found.result is None
    assert found.usage == ()


@then("the agent is admitted")
def admitted(ctx: Ctx) -> None:
    assert ran(ctx).admitted, ran(ctx).reason
    assert ran(ctx).reason == ""


@then("the learn service was asked nothing")
def asked_nothing(ctx: Ctx) -> None:
    assert ctx.asked == []


@then(parsers.parse('the learn service was asked once at "{path}"'))
def asked_once(ctx: Ctx, path: str) -> None:
    assert [p for p, _ in ctx.asked] == [path]


@then(parsers.parse('the request\'s model and second model each send the tag "{tag}"'))
def both_tagged(ctx: Ctx, tag: str) -> None:
    from habitat_core.domain import ModelEndpoint

    wanted = parse_tag(tag)
    assert wanted is not None
    for name in ("model", "second_model"):
        endpoint = ModelEndpoint.model_validate(_endpoint(request(ctx), name))
        sent = meter_tag_of(endpoint)
        assert sent == tag, f"{name} sends {sent!r}"
        assert parse_tag(sent) == wanted
    if ctx.meter is not None:
        assert wanted.account == ctx.meter.account, "the tag is the run's own account's"


@then(
    "the request's model is on the lab runner model and its second model on the profile's own route"
)
def routes(ctx: Ctx) -> None:
    found = request(ctx)
    assert _endpoint(found, "model")["role"] == "reflect.gepa@claude-code"
    # Design note 164: the profile's own route for the agent's reading role.
    assert _endpoint(found, "second_model")["role"] == "read.diagnostic"


@then(parsers.parse("the request's caps hold {tokens:d} tokens"))
def caps_hold(ctx: Ctx, tokens: int) -> None:
    assert request(ctx)["caps"] == {
        "tokens": tokens, "iterations": 20, "second_model_calls": 50,
    }  # fmt: skip


@then("the request holds the body control was given")
def body_kept(ctx: Ctx) -> None:
    found = request(ctx)
    assert {key: found[key] for key in BODY} == BODY


@then("the agent's answer is the learn service's")
def answer_kept(ctx: Ctx) -> None:
    found = ran(ctx)
    assert found.result is not None
    assert found.result["diagnoses"] == DIAGNOSES
    assert found.error is None
    assert found.usage == ctx.reported


@then(parsers.parse('the agent\'s error is "{text}"'))
def error_is(ctx: Ctx, text: str) -> None:
    assert ran(ctx).error == text
    assert ran(ctx).usage == ctx.reported


@then("the agent's error names the learn service")
def error_names(ctx: Ctx) -> None:
    found = ran(ctx)
    assert found.result is None
    assert found.error is not None
    assert "the learn service did not answer" in found.error


def _learner_spend(ctx: Ctx, work: str) -> float:
    assert ctx.meter is not None
    spend = ctx.meter.spend(Units(works=(work,)))
    assert spend.usd == spend.by_family.get("learners", 0.0), "all of it is learner spend"
    return spend.usd


@then(parsers.parse('the run\'s learner spend for the work "{work}" is {usd:f}'))
def spend_is(ctx: Ctx, work: str, usd: float) -> None:
    assert _learner_spend(ctx, work) == usd


@then(
    parsers.parse(
        'the run\'s learner spend for the work "{work}" is the price of the usage it reported'
    )
)
def spend_is_usage(ctx: Ctx, work: str) -> None:
    assert ctx.reported
    prices = [meter_price(ctx.settings, usage) for usage in ctx.reported]
    assert all(price is not None and price > 0 for price in prices)
    wanted = round(sum(price or 0.0 for price in prices), 6)
    assert _learner_spend(ctx, work) == wanted
    assert ran(ctx).work == work
    assert ran(ctx).usd == pytest.approx(wanted)  # pyright: ignore[reportUnknownMemberType]


@when("the diagnose command's options are listed", target_fixture="listed")
def listed() -> str:
    found = CliRunner().invoke(cli.app, ["diagnose", "--help"], env={"COLUMNS": "200"})
    assert found.exit_code == 0, found.output
    return unstyle(found.output)  # GitHub's runners make Typer colour its help


@then(parsers.parse('they include "{option}"'))
def includes(listed: str, option: str) -> None:
    assert option in listed
