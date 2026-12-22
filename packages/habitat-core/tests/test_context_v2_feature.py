"""Step definitions for features/context_v2.feature (design note 107 §1, §8). Pure."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import canonical_json
from habitat_core.context import (
    AgentContext,
    context_content,
    context_id,
    module_problems,
    section_tokens,
)
from tests.context_samples import AGENT, HARNESS, INSTRUCTIONS, context, digest, exemplar, item

scenarios("context_v2.feature")

FIXTURE = Path(__file__).parent / "fixtures" / "context-with-lessons.json"


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}
        self.error: ValidationError | None = None
        self.recorded = ""
        self.context: AgentContext | None = None
        self.modules: tuple[str, ...] = ()
        self.tokens: dict[str, int] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _base() -> dict[str, object]:
    return {"agent": AGENT, "harness": HARNESS, "instructions": dict(INSTRUCTIONS)}


def _item(item_id: str = "p1", **overrides: object) -> dict[str, object]:
    return {**item(item_id).model_dump(mode="json"), **overrides}


@given(parsers.parse('a context whose playbook holds two items with the id "{item_id}"'))
def duplicate_items(ctx: Ctx, item_id: str) -> None:
    ctx.data = {**_base(), "playbook": [_item(item_id), _item(item_id, text="Another text.")]}


@given(parsers.parse('a context whose playbook item "{item_id}" cites no episode'))
def no_citation(ctx: Ctx, item_id: str) -> None:
    ctx.data = {**_base(), "playbook": [_item(item_id, episodes=[])]}


@given(parsers.parse('a context whose retail digest has a rule "{rule}" citing no clause'))
def rule_without_clause(ctx: Ctx, rule: str) -> None:
    found = digest().model_dump(mode="json")
    found["rules"] = [{**found["rules"][0], "id": rule, "clauses": []}]
    ctx.data = {**_base(), "digests": {"retail": found}}


@given(parsers.parse('a context whose playbook item has the id "{item_id}"'))
def malformed_id(ctx: Ctx, item_id: str) -> None:
    ctx.data = {**_base(), "playbook": [_item(id=item_id)]}


@given(parsers.parse("a context whose exemplar has {steps:d} steps"))
def long_exemplar(ctx: Ctx, steps: int) -> None:
    found = exemplar().model_dump(mode="json")
    found["steps"] = [{"tool": f"tool_{i}", "arguments": "{}"} for i in range(steps)]
    ctx.data = {**_base(), "exemplars": [found]}


@given(parsers.parse("a context whose playbook holds {count:d} items"))
def many_items(ctx: Ctx, count: int) -> None:
    ctx.data = {**_base(), "playbook": [_item(f"p{i}") for i in range(1, count + 1)]}


@when("it is loaded")
def load(ctx: Ctx) -> None:
    try:
        ctx.context = AgentContext.model_validate(ctx.data)
    except ValidationError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.error is not None, ctx.context
    assert name in str(ctx.error)


@given("the context recorded with lessons before v2")
def recorded(ctx: Ctx) -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ctx.recorded = data["id"]
    ctx.data = data["context"]


@when("its id is computed now")
def id_now(ctx: Ctx) -> None:
    ctx.context = AgentContext.model_validate(ctx.data)


@then("it equals the id it was recorded with")
def same_id(ctx: Ctx) -> None:
    assert ctx.context is not None
    assert context_id(ctx.context) == ctx.recorded


@given("a context with instructions, a digest, a playbook, exemplars and tool guides")
def full(ctx: Ctx) -> None:
    ctx.context = context(
        digests={"retail": digest().model_dump(mode="json")},
        playbook=[item().model_dump(mode="json")],
        exemplars=[exemplar().model_dump(mode="json")],
        tool_guides={"get_order": "Use it after find_user."},
    )


@when("its id is computed twice")
def twice(ctx: Ctx) -> None:
    assert ctx.context is not None
    ctx.recorded = context_id(ctx.context)


@then("the ids are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.context is not None
    assert context_id(ctx.context) == ctx.recorded
    copy = AgentContext.model_validate(json.loads(context_content(ctx.context)))
    assert context_id(copy) == ctx.recorded


@then("changing any one section changes the id")
def any_change(ctx: Ctx) -> None:
    assert ctx.context is not None
    changes: dict[str, object] = {
        "instructions": {**INSTRUCTIONS, "resolve": "Follow the policy exactly."},
        "digests": {},
        "playbook": (item(text="Another text."),),
        "exemplars": (),
        "tool_guides": {"get_order": "Another guide."},
    }
    for field, value in changes.items():
        changed = ctx.context.model_copy(update={field: value})
        assert context_id(changed) != ctx.recorded, field


@given(parsers.parse('a context with instructions for "{first}" and "{second}" only'))
def only_instructions(ctx: Ctx, first: str, second: str) -> None:
    ctx.context = context()
    assert set(ctx.context.instructions) == {first, second}


@when("its content is serialised")
def serialised(ctx: Ctx) -> None:
    assert ctx.context is not None
    ctx.data = json.loads(context_content(ctx.context))


@then(
    parsers.parse(
        'it holds no "{a}", "{b}", "{c}" or "{d}" key',
    )
)
def no_keys(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    for key in (a, b, c, d):
        assert key not in ctx.data, canonical_json(ctx.data)


@given(parsers.parse('an agent with the modules "{first}" and "{second}"'))
def agent_modules(ctx: Ctx, first: str, second: str) -> None:
    ctx.modules = (first, second)


@when(
    parsers.parse(
        'a context with instructions for "{a}", "{b}", "{c}" and "{d}" is checked',
    )
)
def check_four(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    ctx.context = AgentContext(
        agent=AGENT, harness=HARNESS, instructions={m: f"{m} text" for m in (a, b, c, d)}
    )


@then("it fits the agent")
def fits(ctx: Ctx) -> None:
    assert ctx.context is not None
    assert module_problems(ctx.context, ctx.modules) == ()


@then(parsers.parse('a context with instructions for "{a}", "{b}" and "{c}" does not'))
def does_not_fit(ctx: Ctx, a: str, b: str, c: str) -> None:
    other = AgentContext(
        agent=AGENT, harness=HARNESS, instructions={m: f"{m} text" for m in (a, b, c)}
    )
    problems = module_problems(other, ctx.modules)
    assert problems
    assert any(c in p for p in problems)


@given(
    parsers.parse(
        "a context whose resolve instructions are {chars:d} characters and whose playbook "
        "item is {item_chars:d}"
    )
)
def sized(ctx: Ctx, chars: int, item_chars: int) -> None:
    ctx.context = AgentContext(
        agent=AGENT,
        harness=HARNESS,
        instructions={"resolve": "x" * chars},
        playbook=(item(text="y" * item_chars),),
    )


@when("its section tokens are computed")
def tokens(ctx: Ctx) -> None:
    assert ctx.context is not None
    ctx.tokens = section_tokens(ctx.context)


@then(
    parsers.parse(
        "the instructions count {instructions:d} tokens and the playbook {playbook:d} or more"
    )
)
def counted(ctx: Ctx, instructions: int, playbook: int) -> None:
    assert ctx.tokens["instructions"] == instructions
    assert ctx.tokens["playbook"] >= playbook
    assert ctx.tokens["exemplars"] == 0
