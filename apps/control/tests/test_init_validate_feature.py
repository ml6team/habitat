"""Step definitions for features/init_validate.feature (design note 017).

The grader tests run as a subprocess in the grader's environment, on the example library
pack: no τ data, no model and no network.
"""

from pathlib import Path

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control.cli import app

scenarios("init_validate.feature")


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.result: Result | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path / "my-workspace")


def invoke(*arguments: str) -> Result:
    return CliRunner().invoke(app, list(arguments))


def result(ctx: Ctx) -> Result:
    assert ctx.result is not None
    return ctx.result


@given("a directory that holds a file")
def occupied(ctx: Ctx) -> None:
    ctx.root.mkdir()
    (ctx.root / "notes.txt").write_text("mine")


@when("habitat init runs on it")
def init(ctx: Ctx) -> None:
    ctx.result = invoke("init", str(ctx.root))


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert result(ctx).exit_code != 0


@then("nothing else is written")
def untouched(ctx: Ctx) -> None:
    assert [p.name for p in ctx.root.iterdir()] == ["notes.txt"]


@given("a fresh workspace from habitat init")
def fresh(ctx: Ctx) -> None:
    assert invoke("init", str(ctx.root)).exit_code == 0


@given("its organisation file names an unknown pack")
def bad_pack(ctx: Ctx) -> None:
    path = ctx.root / "org.yaml"
    org = yaml.safe_load(path.read_text())
    org["departments"][0]["pack"] = "missing_pack"
    path.write_text(yaml.safe_dump(org))


@when("habitat validate runs on it")
def validate(ctx: Ctx) -> None:
    ctx.result = invoke("validate", str(ctx.root))


@then("it exits non-zero")
def non_zero(ctx: Ctx) -> None:
    assert result(ctx).exit_code != 0


@then("the grader tests did not start")
def no_grader(ctx: Ctx) -> None:
    assert "gate basis" not in result(ctx).output


@then("it exits non-zero naming the missing locks and the commands that draw them")
def missing_locks(ctx: Ctx) -> None:
    output = result(ctx).output
    assert result(ctx).exit_code != 0
    assert "habitat splits draw" in output
    assert "habitat baselines lock" in output


@when("its splits are drawn and its floor is locked")
def draw_and_lock(ctx: Ctx) -> None:
    assert invoke("splits", "draw", "--workspace", str(ctx.root)).exit_code == 0
    assert invoke("baselines", "lock", "--workspace", str(ctx.root)).exit_code == 0


@then("every stage passes")
def passes(ctx: Ctx) -> None:
    output = result(ctx).output
    assert result(ctx).exit_code == 0, output
    assert "FAIL" not in output


@given(parsers.parse('its envelope names the layer "{layer}"'))
def envelope_layer(ctx: Ctx, layer: str) -> None:
    path = ctx.root / "constitution" / "envelope.yaml"
    envelope = yaml.safe_load(path.read_text())
    envelope[layer] = {"gate": "strict"}
    path.write_text(yaml.safe_dump(envelope))


@then(parsers.parse('it exits non-zero naming "{first}" and "{second}"'))
def non_zero_naming(ctx: Ctx, first: str, second: str) -> None:
    assert result(ctx).exit_code != 0
    assert first in result(ctx).output
    assert second in result(ctx).output


@given(parsers.parse('its people file records the grader "{path}" as drafted by a learner'))
def learner_drafted(ctx: Ctx, path: str) -> None:
    people = ctx.root / "constitution" / "people.yaml"
    routing = yaml.safe_load(people.read_text())
    routing["origination"] = {"graders": {path: "learner"}, "sealed_tasks": {}}
    people.write_text(yaml.safe_dump(routing))
