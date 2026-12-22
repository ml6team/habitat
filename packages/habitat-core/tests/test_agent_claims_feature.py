"""Step definitions for features/agent_claims.feature (design note 171, parts 1 to 3: the
agents say what would show them wrong). Synthetic records only."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.agent_claims import (
    diagnosis_line,
    diagnosis_problem,
    plan_line,
    plan_problem,
    unplayable,
)
from habitat_core.dataset import Diagnosis, Symptom, record_of
from habitat_core.evidence_rank import RevertedWork, SourceCandidate, rank_on_source
from habitat_core.harness_records import ImprovementPlan, PlannedChange, SliceRisk
from habitat_core.lab_types import LocatedTurn, VisitFailure, VisitRecord

scenarios("../features/agent_claims.feature")

DIAGNOSIS: dict[str, Any] = {
    "scope": "telecom", "agent": "kai", "failure_class": "hands over cases it could resolve",
    "class_query": "SELECT case_id FROM cases", "cases": ("c1",), "cause": "a broad rule",
    "lever": "context", "reason": "the rule is in the prompt", "covers": 4,
    "refuted_by": "a passing case that hands over",
}  # fmt: skip
PLAN: dict[str, Any] = {
    "diagnoses": ("sha256:d",),
    "predicts": "the class's failed cases pass",
}


@dataclass
class Ctx:
    source: list[VisitRecord] = field(default_factory=list[VisitRecord])
    diagnosis: Diagnosis | None = None
    plan: ImprovementPlan | None = None
    tools: tuple[str, ...] | None = None
    reverted: list[RevertedWork] = field(default_factory=list[RevertedWork])
    said: str = ""
    lines: dict[str, str] = field(default_factory=dict[str, str])
    left: dict[str, str] = field(default_factory=dict[str, str])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(n: int, outcome: str, handovers: int, kind: str | None) -> VisitRecord:
    return VisitRecord(
        store="telecom", task=str(n), agent="kai", episode=f"e{n}", run="r", outcome=outcome,  # type: ignore[arg-type]
        handovers=handovers,
        failure=None if kind is None else VisitFailure(
            agent="kai", turn=LocatedTurn(kind=kind, action=1, turn=1, text="synthetic"),  # type: ignore[arg-type]
        ),
    )  # fmt: skip


def _names(text: str) -> tuple[str, ...]:
    return tuple(n.strip() for n in text.split(",") if n.strip())


# --- Diagnoses -----------------------------------------------------------------------------------


@given(
    parsers.parse(
        "Kai's source holds {passing:d} passing cases that hand over and {failed:d} failed "
        "cases that transfer"
    )
)
def source(ctx: Ctx, passing: int, failed: int) -> None:
    ctx.source = [_visit(n, "pass", 1, None) for n in range(passing)]
    ctx.source += [_visit(100 + n, "fail", 1, "transfer") for n in range(failed)]


def _diagnose(ctx: Ctx, **fields: Any) -> None:
    ctx.diagnosis = Diagnosis.model_validate({**DIAGNOSIS, **fields})
    ctx.said = diagnosis_problem(ctx.diagnosis, "kai", ctx.source) or ""
    ctx.lines["diagnosis"] = diagnosis_line(ctx.diagnosis, "kai", ctx.source)


@when(parsers.parse('a diagnosis of Kai claims every "{kind}" is a mistake'))
def claims_every(ctx: Ctx, kind: str) -> None:
    _diagnose(ctx, symptom=Symptom(kind=kind, every=True))


@when(parsers.parse('a diagnosis of Kai claims most "{kind}" cases are mistakes'))
def claims_most(ctx: Ctx, kind: str) -> None:
    _diagnose(ctx, symptom=Symptom(kind=kind))


@when(parsers.parse('a diagnosis of Kai has the lever "{lever}"'))
def tooling(ctx: Ctx, lever: str) -> None:
    _diagnose(ctx, lever=lever)


@then(parsers.parse('the diagnosis is no candidate, saying "{words}"'))
def no_candidate(ctx: Ctx, words: str) -> None:
    assert words.replace('\\"', '"') in ctx.said, ctx.said


@then("the diagnosis is a candidate")
def candidate(ctx: Ctx) -> None:
    assert not ctx.said, ctx.said


@then(parsers.parse('its line says "{words}"'))
def line_says(ctx: Ctx, words: str) -> None:
    assert any(words in line for line in ctx.lines.values()), ctx.lines


@then("a plan of it may give a recommendation and no change")
def recommendation(ctx: Ctx) -> None:
    ctx.plan = ImprovementPlan.model_validate(
        {"diagnoses": ("sha256:d",), "recommendation": "the platform restores the tool"}
    )
    assert not ctx.plan.changes


@then(parsers.parse('implementing that plan is refused, saying "{words}"'))
def implement_refused(ctx: Ctx, words: str) -> None:
    assert ctx.plan is not None
    assert words in unplayable(ctx.plan, None)


# --- Plans ---------------------------------------------------------------------------------------


def _plan(ctx: Ctx, **fields: Any) -> None:
    ctx.plan = ImprovementPlan.model_validate({**PLAN, **fields})
    ctx.said = plan_problem(ctx.plan) or unplayable(ctx.plan, ctx.tools)
    ctx.lines["plan"] = plan_line(ctx.plan, ctx.tools)


def _hides(tool: str) -> dict[str, Any]:
    return {"changes": (PlannedChange(lever="harness", change="hide a tool", hides=(tool,)),)}


@when(parsers.parse('a plan hides "{tool}" and names no slice about it'))
def hides_bare(ctx: Ctx, tool: str) -> None:
    _plan(ctx, **_hides(tool))


@when(parsers.parse('a plan hides "{tool}" with a slice about it and no test naming it'))
def hides_untested(ctx: Ctx, tool: str) -> None:
    _plan(ctx, **_hides(tool), slices=(SliceRisk(name="cancellations", tool=tool, drop=5),))


@when(parsers.parse('a plan hides "{tool}" with a slice about it and a test naming it'))
def hides_tested(ctx: Ctx, tool: str) -> None:
    _plan(
        ctx, **_hides(tool), slices=(SliceRisk(name="cancellations", tool=tool, drop=5),),
        preserves=(f"every cancellation that requires {tool} still passes",),
    )  # fmt: skip


@given(parsers.parse('Kai\'s tools are "{tools}"'))
def tools_are(ctx: Ctx, tools: str) -> None:
    ctx.tools = _names(tools)


@given("Kai's tools are not known")
def tools_unknown(ctx: Ctx) -> None:
    ctx.tools = None


@when(parsers.parse('a plan for Kai needs "{tool}"'))
def needs(ctx: Ctx, tool: str) -> None:
    _plan(ctx, changes=(PlannedChange(lever="context", change="book the flight"),), needs=(tool,))


@then(parsers.parse('the plan is refused, saying "{words}"'))
def plan_refused(ctx: Ctx, words: str) -> None:
    assert ctx.plan is not None
    assert words in (plan_problem(ctx.plan) or ""), ctx.said


@then(parsers.parse('the plan is a capability request, saying "{words}"'))
def capability(ctx: Ctx, words: str) -> None:
    assert ctx.plan is not None
    assert plan_problem(ctx.plan) is None
    assert words in unplayable(ctx.plan, ctx.tools)


@then("the plan is not refused")
def not_refused(ctx: Ctx) -> None:
    assert not ctx.said, ctx.said


# --- The retry rule ------------------------------------------------------------------------------


@given(
    parsers.parse(
        'a reverted result of Dev\'s context for the failed work "{work}" with the symptom "{kind}"'
    )
)
def reverted(ctx: Ctx, work: str, kind: str) -> None:
    ctx.reverted.append(
        RevertedWork(agent="dev", lever="context", failed_work=_names(work), mechanism=kind)
    )


@when(
    parsers.parse(
        'Dev\'s context is a candidate for the same failed work with the symptom "{kind}"'
    )
)
def candidate_again(ctx: Ctx, kind: str) -> None:
    found = rank_on_source(
        [
            SourceCandidate(
                name="again", agent="dev", lever="context",
                failed_work=ctx.reverted[0].failed_work, held_out_groups=5, mechanism=kind,
            )
        ],
        work_total=20, reverted=ctx.reverted,
    )  # fmt: skip
    ctx.lines = dict(found.lines)
    ctx.left = {item.name: item.why for item in found.ranking.left_out}


@then(parsers.parse('the candidate is left out, saying "{words}"'))
def left_out(ctx: Ctx, words: str) -> None:
    assert words in ctx.left.get("again", ""), ctx.left


@then(parsers.parse('the candidate is ranked, saying "{words}"'))
def ranked(ctx: Ctx, words: str) -> None:
    assert words in ctx.lines.get("again", ""), ctx.lines


# --- Records -------------------------------------------------------------------------------------


@then("a diagnosis without the new fields has the record id it had before note 171")
def same_record(ctx: Ctx) -> None:
    del ctx
    found = Diagnosis.model_validate(DIAGNOSIS)
    assert set(found.model_dump(mode="json")) == {*DIAGNOSIS, "department"}
    assert record_of(found) == record_of(Diagnosis.model_validate({**DIAGNOSIS}))


@then("a plan without the new fields serialises as it did before note 171")
def same_plan(ctx: Ctx) -> None:
    del ctx
    found = ImprovementPlan.model_validate(
        {**PLAN, "changes": (PlannedChange(lever="context", change="a rule"),)}
    )
    assert set(found.model_dump(mode="json")) == {
        "diagnoses", "supported", "evidence", "changes", "predicts", "at_risk",
    }  # fmt: skip
    assert found.model_dump(mode="json")["changes"] == [{"lever": "context", "change": "a rule"}]
