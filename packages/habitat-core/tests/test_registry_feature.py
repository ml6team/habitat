"""Step definitions for features/registry.feature (design note 020)."""

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import Lesson, context_id
from habitat_core.events import Log
from habitat_core.jsonl import Loaded, load
from habitat_core.registry import Registry, active_artefact, registry
from habitat_core.state import check
from tests.registry_logs import (
    FIRST,
    PERSON,
    SECOND,
    SEED,
    SYSTEM,
    context,
    decide,
    decision_seq,
    promote,
    propose,
    register,
    roll_back,
    seed_active,
    started,
)

scenarios("registry.feature")

SAMPLE_RUN = Path(__file__).resolve().parents[3] / "fixtures" / "sample-run" / "events.jsonl"


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.text = ""
        self.loaded: Loaded | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a run in which agent "{agent}" has the seed context active'))
def seed_is_active(ctx: Ctx, agent: str) -> None:
    ctx.log = seed_active()


@given(parsers.parse('a run with a registered seed context for "{agent}"'))
def seed_registered(ctx: Ctx, agent: str) -> None:
    ctx.log = register(started(), SEED)


@given(parsers.parse('a candidate context proposed for "{agent}"'))
def one_candidate(ctx: Ctx, agent: str) -> None:
    ctx.log = propose(ctx.log, FIRST)


@given(parsers.parse('two candidate contexts proposed for "{agent}"'))
def two_candidates(ctx: Ctx, agent: str) -> None:
    ctx.log = propose(propose(ctx.log, FIRST), SECOND)


@given("the gate recommends promoting it in supervised mode")
def recommends(ctx: Ctx) -> None:
    ctx.log = decide(ctx.log, FIRST, "promote", "supervised")


@given("the gate holds it in autonomous mode")
def holds(ctx: Ctx) -> None:
    ctx.log = decide(ctx.log, FIRST, "hold", "autonomous")


@given("the gate recommends both in supervised mode")
def recommends_both(ctx: Ctx) -> None:
    ctx.log = decide(
        decide(ctx.log, FIRST, "promote", "supervised"), SECOND, "promote", "supervised"
    )


@when("the system promotes the candidate without a gate decision")
def promote_without_gate(ctx: Ctx) -> None:
    ctx.log = promote(ctx.log, FIRST, SYSTEM, reason="seed")


@when("the system promotes it as the seed")
def promote_seed(ctx: Ctx) -> None:
    ctx.log = promote(ctx.log, SEED, SYSTEM, previous=None, reason="seed")


@when("the system promotes the candidate")
def system_promotes(ctx: Ctx) -> None:
    ctx.log = promote(ctx.log, FIRST, SYSTEM, gate=decision_seq(ctx.log, FIRST))


@when("a person promotes the candidate")
@when("a person promotes the first candidate")
def person_promotes_first(ctx: Ctx) -> None:
    ctx.log = promote(ctx.log, FIRST, PERSON, gate=decision_seq(ctx.log, FIRST))


@when("a person promotes the second candidate")
def person_promotes_second(ctx: Ctx) -> None:
    ctx.log = promote(ctx.log, SECOND, PERSON, previous=FIRST, gate=decision_seq(ctx.log, SECOND))


@when(parsers.parse('a person rolls "{agent}" back to the candidate'))
def roll_back_to_candidate(ctx: Ctx, agent: str) -> None:
    ctx.log = roll_back(ctx.log, SEED, FIRST)


@when(parsers.parse('a person rolls "{agent}" back'))
def roll_back_once(ctx: Ctx, agent: str) -> None:
    ctx.log = roll_back(ctx.log, FIRST, SEED)


@then(parsers.parse('the log check reports "{code}"'))
def reports(ctx: Ctx, code: str) -> None:
    codes = [p.code for p in check(ctx.log)]
    assert code in codes, codes


@then("the log check reports nothing")
def reports_nothing(ctx: Ctx) -> None:
    assert check(ctx.log) == ()


@then(parsers.parse('the active context of "{agent}" is the seed'))
def seed_active_again(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.log), agent, "context") == context_id(SEED)


@then(parsers.parse('the history of "{agent}" lists promote, promote and rollback in order'))
def history_in_order(ctx: Ctx, agent: str) -> None:
    kinds = [h.kind for h in registry(ctx.log).history if h.agent == agent]
    assert kinds == ["promote", "promote", "rollback"]


@given(parsers.parse('a context for "{agent}" with instructions and one lesson'))
def a_context(ctx: Ctx, agent: str) -> None:
    ctx.text = agent


@then("computing its id twice gives the same id")
def same_id(ctx: Ctx) -> None:
    lesson = Lesson(text="Quote order ids with #.", cites=("e1",))
    assert context_id(context(ctx.text, "Be exact.", (lesson,))) == context_id(
        context(ctx.text, "Be exact.", (lesson,))
    )


@then("changing the agent, the harness, an instruction or a lesson changes the id")
def ids_differ(ctx: Ctx) -> None:
    lesson = Lesson(text="Quote order ids with #.", cites=("e1",))
    base = context(ctx.text, "Be exact.", (lesson,))
    variants = (
        base.model_copy(update={"agent": "ben"}),
        base.model_copy(update={"harness": "other"}),
        base.model_copy(update={"instructions": {**base.instructions, "resolve": "Be kind."}}),
        base.model_copy(update={"lessons": (Lesson(text="Other.", cites=("e1",)),)}),
    )
    ids = {context_id(base), *(context_id(v) for v in variants)}
    assert len(ids) == 5


@given("a log written before Phase 2")
def old_log(ctx: Ctx) -> None:
    ctx.text = SAMPLE_RUN.read_text(encoding="utf-8")


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    result = load(ctx.text)
    assert isinstance(result, Loaded), result
    ctx.loaded = result


@then("every hash verifies")
def hashes_verify(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    assert any(e.payload.type == "EpisodeStarted" for e in ctx.loaded.log)


@then("folding the registry twice gives equal registries")
def fold_twice(ctx: Ctx) -> None:
    first: Registry = registry(ctx.log)
    assert first == registry(ctx.log)
    assert first.model_dump_json() == registry(ctx.log).model_dump_json()
