"""Step definitions for features/information_rule.feature (ADR information-rule; design
note 107 §2, §7). Pure."""

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import AgentContext, with_default_instructions
from habitat_core.envelope import EnvelopePolicy, harness_envelope_problems
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_content, profile_id
from habitat_core.learning import context_components
from tests.context_samples import AGENT, HARNESS, context

scenarios("information_rule.feature")

# A profile with one tool note and its id, as computed before the information rule.
RECORDED_NOTE_ID = "sha256:8f5a8e6a6ea59d2f2e08c4631af85bcc48835262a5009cbf9ea4197596bbe492"
RECORDED_NOTE_PROFILE = {
    "agent": AGENT,
    "harness": HARNESS,
    "settings": {"tool_notes": {"get_order": "Pass the order id with its #."}},
}


class Ctx:
    def __init__(self) -> None:
        self.policy: EnvelopePolicy | None = None
        self.incumbent: HarnessProfile | None = None
        self.problems: tuple[str, ...] = ()
        self.recorded = ""
        self.profile: HarnessProfile | None = None
        self.content: dict[str, object] = {}
        self.modules: tuple[str, ...] = ()
        self.processes = False
        self.sub_agents: tuple[str, ...] = ()
        self.components: tuple[str, ...] = ()
        self.context: AgentContext | None = None
        self.defaults: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a workspace envelope whose harness may change "{field}"'))
def envelope(ctx: Ctx, field: str) -> None:
    ctx.policy = EnvelopePolicy.model_validate(
        {"version": 0, "harness": {"may_change": [field, "max_steps"]}}
    )


@given("an incumbent profile without tool notes")
def incumbent(ctx: Ctx) -> None:
    ctx.incumbent = HarnessProfile(agent=AGENT, harness=HARNESS)


@when(parsers.parse('a harness candidate adds a note for "{tool}" and is checked'))
def check(ctx: Ctx, tool: str) -> None:
    assert ctx.incumbent is not None
    assert ctx.policy is not None
    candidate = ctx.incumbent.model_copy(
        update={"settings": HarnessSettings(tool_notes={tool: "Pass the id."})}
    )
    ctx.problems = harness_envelope_problems(candidate, ctx.incumbent, ctx.policy)


@then("it is refused saying tool notes are context")
def refused(ctx: Ctx) -> None:
    assert any("tool notes are context" in p for p in ctx.problems), ctx.problems


@given(parsers.parse('a profile recorded with a tool note for "{tool}"'))
def recorded(ctx: Ctx, tool: str) -> None:
    ctx.recorded = RECORDED_NOTE_ID
    ctx.content = RECORDED_NOTE_PROFILE


@when("it is loaded now")
def loaded(ctx: Ctx) -> None:
    ctx.profile = HarnessProfile.model_validate(ctx.content)


@then("its id is unchanged")
def same_id(ctx: Ctx) -> None:
    assert ctx.profile is not None
    # The canonical content is exactly the recorded JSON: no new key appears.
    assert json.loads(profile_content(ctx.profile))["settings"]["tool_notes"] == {
        "get_order": "Pass the order id with its #."
    }
    assert "playbook_k" not in profile_content(ctx.profile)
    assert profile_id(ctx.profile) == ctx.recorded


@given("a harness profile with the default settings")
def default_profile(ctx: Ctx) -> None:
    ctx.profile = HarnessProfile(agent=AGENT, harness=HARNESS)


@when("its content is serialised")
def serialised(ctx: Ctx) -> None:
    assert ctx.profile is not None
    ctx.content = json.loads(profile_content(ctx.profile))


@then(parsers.parse('it holds no "{first}" or "{second}" key'))
def no_keys(ctx: Ctx, first: str, second: str) -> None:
    settings = ctx.content["settings"]
    assert isinstance(settings, dict)
    assert first not in settings
    assert second not in settings


@then(parsers.parse("a profile with playbook_k {k:d} holds it"))
def holds_k(ctx: Ctx, k: int) -> None:
    profile = HarnessProfile(agent=AGENT, harness=HARNESS, settings=HarnessSettings(playbook_k=k))
    assert json.loads(profile_content(profile))["settings"]["playbook_k"] == k


@given(
    parsers.parse(
        'an agent with the modules "{first}" and "{second}" in a department {which} processes'
    )
)
def agent(ctx: Ctx, first: str, second: str, which: str) -> None:
    ctx.modules = (first, second)
    ctx.processes = which == "with"


@given("a profile that turns on the planner")
def planner_on(ctx: Ctx) -> None:
    ctx.sub_agents = ("planner",)


@given("a profile with no sub-agents")
def no_sub_agents(ctx: Ctx) -> None:
    ctx.sub_agents = ()


@when("the context round's components are computed")
def components(ctx: Ctx) -> None:
    ctx.components = context_components(ctx.modules, ctx.processes, ctx.sub_agents)


@then(
    parsers.parse(
        'they are "{a}", "{b}", "{c}", "{d}", "{e}" and "{f}" in that order',
    )
)
def six(ctx: Ctx, a: str, b: str, c: str, d: str, e: str, f: str) -> None:
    assert ctx.components == (a, b, c, d, e, f)


@then(parsers.parse('they are "{a}", "{b}", "{c}" and "{d}" in that order'))
def four(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    assert ctx.components == (a, b, c, d)


@given(parsers.parse('a context with instructions for "{first}" and "{second}"'))
def a_context(ctx: Ctx, first: str, second: str) -> None:
    ctx.context = context()
    assert set(ctx.context.instructions) == {first, second}


@given(parsers.parse('the harness\'s default for "{module}" is "{text}"'))
def default(ctx: Ctx, module: str, text: str) -> None:
    ctx.defaults[module] = text


@when(parsers.parse('its instructions are filled for the components "{first}" and "{second}"'))
def fill(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.context is not None
    ctx.context = with_default_instructions(ctx.context, (first, second), ctx.defaults)


@then(parsers.parse('the planner\'s instructions are "{text}"'))
def planner_text(ctx: Ctx, text: str) -> None:
    assert ctx.context is not None
    assert ctx.context.instructions["planner"] == text
    assert ctx.context.instructions["resolve"] == "Follow the policy."
