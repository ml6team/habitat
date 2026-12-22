"""Step definitions for features/improver_configs.feature (design note 048). Offline."""

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.learning import ContextRequest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.harness import OBJECTIVE, background, objective
from habitat_learn.shell.gepa_round import reflection_template

from .archives import ACTIVE

scenarios("improver_configs.feature")

ENDPOINT = ModelEndpoint(role="reflect.gepa", model="scripted", base_url="http://x", governed=False)


class Ctx:
    def __init__(self) -> None:
        self.preamble: str | None = None
        self.template: str | None = None
        self.additions: tuple[str | None, str | None] = (None, None)
        self.texts: tuple[str, str] = ("", "")


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def context_request(preamble: str | None) -> ContextRequest:
    return ContextRequest(
        agent="ava",
        round="c1",
        active=ACTIVE,
        modules=("resolve",),
        train=(),
        validation=(),
        budget=4,
        reflection=ENDPOINT,
        jobs_url="http://jobs.invalid",
        reflection_preamble=preamble,
    )


@given("a context request without a reflection preamble")
def no_preamble(ctx: Ctx) -> None:
    ctx.preamble = context_request(None).reflection_preamble


@given(parsers.parse('a context request with the reflection preamble "{text}"'))
def with_preamble(ctx: Ctx, text: str) -> None:
    ctx.preamble = context_request(text).reflection_preamble


@when("the context round's GEPA arguments are built")
def gepa_arguments(ctx: Ctx) -> None:
    ctx.template = reflection_template(ctx.preamble)


@then("GEPA is given no reflection template")
def no_template(ctx: Ctx) -> None:
    assert ctx.template is None


@then(parsers.parse('GEPA\'s reflection template starts with "{text}"'))
def starts_with(ctx: Ctx, text: str) -> None:
    assert ctx.template is not None
    assert ctx.template.startswith(text)


@then(parsers.parse('the template holds "{first}" and "{second}"'))
def placeholders(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.template is not None
    assert first in ctx.template
    assert second in ctx.template


@given(
    parsers.parse(
        'a harness request with the objective addition "{goal}" and the background addition '
        '"{context}"'
    )
)
def harness_additions(ctx: Ctx, goal: str, context: str) -> None:
    ctx.additions = (goal, context)


@when("the harness round's objective and background are built")
def build_texts(ctx: Ctx) -> None:
    goal, context = ctx.additions
    ctx.texts = (objective(goal), background(HarnessEnvelope(), context))


@then(parsers.parse('the objective ends with "{text}"'))
def objective_ends(ctx: Ctx, text: str) -> None:
    assert ctx.texts[0].endswith(text)
    assert ctx.texts[0].startswith(OBJECTIVE)


@then(parsers.parse('the background ends with "{text}"'))
def background_ends(ctx: Ctx, text: str) -> None:
    assert ctx.texts[1].endswith(text)
    assert ctx.texts[1].startswith(background(HarnessEnvelope()))


@then("without additions both are the harness learner's own text")
def without_additions() -> None:
    assert objective(None) == OBJECTIVE
    assert background(HarnessEnvelope(), None) == background(HarnessEnvelope())
