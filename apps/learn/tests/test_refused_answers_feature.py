"""Step definitions for features/refused_answers.feature (design note 159, "An answer the
record refuses is returned to the agent once", B159.126 to B159.131). Offline: the agents on
the real `dspy.RLM` and the local interpreter, their models scripted and their asks kept."""

from dataclasses import dataclass
from typing import Any

import pytest
from habitat_core.harness_asks import ImplementAnswer, PlanAnswer
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.diagnose import DiagnoseCaps, DiagnoseRequest, DiagnoseResult
from habitat_learn.shell.diagnose import run_diagnosis
from habitat_learn.shell.performance import run_implement, run_plan

from .harness_agents import READER, RUNNER, Agents, action, bench, implement_ask, plan_ask
from .test_diagnose_feature import SCOPE, VALID, diagnosis
from .test_performance_feature import PLAN, RESOLVE, SUMMARY

scenarios("refused_answers.feature")

OTHER = "orders changed before they are read"


@dataclass
class Ctx(Agents):
    diagnosed: DiagnoseResult | None = None
    plan: PlanAnswer | None = None
    change: ImplementAnswer | None = None

    @property
    def asks(self) -> list[str]:
        return self.main().prompts


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def submit(**fields: Any) -> str:
    return action("Answer.", "SUBMIT(" + ", ".join(f"{k}={v!r}" for k, v in fields.items()) + ")")


# --- The diagnostic agent --------------------------------------------------------------------


@given(
    parsers.parse(
        'a diagnostic agent that submits a diagnosis with the unknown field "{name}" every time'
    )
)
def always_unknown(ctx: Ctx, name: str) -> None:
    ctx.scripts[RUNNER.role] = (submit(diagnoses=[diagnosis(VALID, **{name: "about 7"})]),)


@given("a diagnostic agent that submits a diagnosis the record takes")
def taken(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (submit(diagnoses=[diagnosis(VALID)]),)


@given(
    parsers.parse(
        'a diagnostic agent that submits a diagnosis with the unknown field "{name}" and then '
        "without it"
    )
)
def unknown_then_without(ctx: Ctx, name: str) -> None:
    ctx.scripts[RUNNER.role] = (
        submit(diagnoses=[diagnosis(VALID, **{name: "about 7"})]),
        submit(diagnoses=[diagnosis(VALID)]),
    )


@given(
    "a diagnostic agent that keeps its diagnosis in a variable, submits it with an unknown "
    "field and then removes the field"
)
def kept_in_a_variable(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Answer.",
            f"found = {diagnosis(VALID, covers_note='about 7')!r}\nSUBMIT(diagnoses=[found])",
        ),
        action("Correct it.", "del found['covers_note']\nSUBMIT(diagnoses=[found])"),
    )


@given(
    "a diagnostic agent that submits one diagnosis the record takes and one with no cases, "
    "and then both corrected"
)
def one_of_two(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        submit(diagnoses=[diagnosis(VALID), diagnosis(OTHER, cases=[])]),
        submit(diagnoses=[diagnosis(VALID), diagnosis(OTHER)]),
    )


@when("the diagnosis is run")
def run(ctx: Ctx) -> None:
    request = DiagnoseRequest(
        scope=SCOPE,
        question="Which failure classes does the scope hold?",
        model=RUNNER,
        second_model=READER,
        caps=DiagnoseCaps(iterations=4),
    )
    ctx.diagnosed = run_diagnosis(request, **ctx.options())


def diagnosed(ctx: Ctx) -> DiagnoseResult:
    assert ctx.diagnosed is not None
    return ctx.diagnosed


@then("the result holds no diagnosis")
def holds_none(ctx: Ctx) -> None:
    assert diagnosed(ctx).diagnoses == ()


@then(parsers.parse('the result\'s refused item {item:d} says "{text}"'))
def refused_says(ctx: Ctx, item: int, text: str) -> None:
    found = {r.item: r.reason for r in diagnosed(ctx).refused}
    assert text in found[item]


@then(parsers.re(r"the result holds (?P<count>\d+) diagnos[ie]s and nothing refused"))
def holds(ctx: Ctx, count: str) -> None:
    assert diagnosed(ctx).error is None
    assert len(diagnosed(ctx).diagnoses) == int(count)
    assert diagnosed(ctx).refused == ()


# --- The performance agent -------------------------------------------------------------------


@given("a performance agent that submits a plan that predicts nothing and then a whole plan")
def plan_twice(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        submit(plan={k: v for k, v in PLAN.items() if k != "predicts"}),
        submit(plan=PLAN),
    )


@when("the plan is asked for")
def ask_plan(ctx: Ctx) -> None:
    ctx.plan = run_plan(plan_ask(held=bench()), **ctx.options())


@then("the answer holds the plan and no error")
def plan_held(ctx: Ctx) -> None:
    assert ctx.plan is not None
    assert ctx.plan.error is None
    assert ctx.plan.plan is not None
    assert ctx.plan.plan.predicts == PLAN["predicts"]


@given(
    parsers.parse(
        "a performance agent that submits a change set for a module the agent does not have "
        'and then one for "{module}"'
    )
)
def change_twice(ctx: Ctx, module: str) -> None:
    assert module == RESOLVE["surface"]
    ctx.scripts[RUNNER.role] = (
        submit(change_set=[{"surface": "escalate", "instructions": "Name it."}], summary=SUMMARY),
        submit(change_set=[RESOLVE], summary=SUMMARY),
    )


@when("the change set is asked for")
def ask_change(ctx: Ctx) -> None:
    ctx.change = run_implement(implement_ask(held=bench()), **ctx.options())


@then(parsers.parse("the answer holds {count:d} change and no error"))
def change_held(ctx: Ctx, count: int) -> None:
    assert ctx.change is not None
    assert ctx.change.error is None
    assert len(ctx.change.changes) == count


# --- The asks --------------------------------------------------------------------------------


@then(parsers.re(r"the main model was asked (?P<count>\d+) times?"))
def asked(ctx: Ctx, count: str) -> None:
    assert len(ctx.asks) == int(count)


@then(parsers.parse('ask {number:d} of the main model holds "{text}"'))
def ask_holds(ctx: Ctx, number: int, text: str) -> None:
    assert text in ctx.asks[number - 1]


@then(parsers.parse('ask {number:d} of the main model does not hold "{text}"'))
def ask_lacks(ctx: Ctx, number: int, text: str) -> None:
    assert text not in ctx.asks[number - 1]
