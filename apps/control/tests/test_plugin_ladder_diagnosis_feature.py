"""Step definitions for features/plugin_ladder_diagnosis.feature (design note 156, D9)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.lab_stack import diagnosis_for

scenarios("plugin_ladder_diagnosis.feature")

START = "config:start"
AFTER = "config:after-context"
# Stand-ins for the recorded episodes, clusters and tools of each diagnosis.
START_EVIDENCE: Any = (("episode-start",), ("cluster-start",), ("tool",))
AFTER_EVIDENCE: Any = (("episode-after",), ("cluster-after",), ("tool",))


@dataclass
class Ctx:
    diagnosed: dict[str, Any] = field(default_factory=dict[str, Any])
    found: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a loop that diagnosed nothing")
def nothing(ctx: Ctx) -> None:
    ctx.diagnosed = {}


@given("a loop that diagnosed its start and then the configuration after the context step")
def both(ctx: Ctx) -> None:
    ctx.diagnosed = {START: START_EVIDENCE, AFTER: AFTER_EVIDENCE}


@given("a loop that diagnosed its start only")
def start_only(ctx: Ctx) -> None:
    ctx.diagnosed = {START: START_EVIDENCE}


@when("the plugin ladder looks up the diagnosis of the configuration after the context step")
def look_up(ctx: Ctx) -> None:
    ctx.found = diagnosis_for(ctx.diagnosed, AFTER)


@then("it reads no episodes, clusters or tools")
def none_read(ctx: Ctx) -> None:
    assert ctx.found == ((), (), ())


@then("it reads the diagnosis of the configuration after the context step")
def after_read(ctx: Ctx) -> None:
    assert ctx.found == AFTER_EVIDENCE


@then("it reads the diagnosis of the start")
def start_read(ctx: Ctx) -> None:
    assert ctx.found == START_EVIDENCE
