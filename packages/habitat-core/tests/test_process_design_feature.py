"""Step definitions for features/process_design.feature (design note 113, part 1)."""

import copy
import re
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.organisation import (
    Organisation,
    invariant_problems,
    organisation_problems,
)
from habitat_core.problems import Problem
from habitat_core.process_design import (
    AcceptRule,
    Arm,
    Diagnosis,
    Evaluation,
    Proposal,
    Tolerance,
    apply_row,
    diagnose,
    evaluate_arms,
    evaluate_change,
    fired_rows,
    merge_steps,
    parallelise,
    random_change,
    set_limit,
    set_people,
)
from habitat_core.process_sim import SimRun, SimSpec, process_measures, simulate

scenarios("process_design.feature")

GRANTS = {"retail": ("get_order_details", "get_user_details", "refund")}
BADGES = {f"a{i}": ("retail",) for i in range(6)}
DAY = 24 * 60


def document(agents: int, limit: float) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "organisation",
        "objectives": {"disclosure": "You are talking to an AI agent."},
        "invariants": [
            "maker_is_not_checker", "human_path_on_every_case", "ai_disclosure",
            "checker_evidence_from_record",
        ],
        "units": {
            "retail": {
                "roles": {
                    "resolver": {"charter": "Resolve", "agents": [f"a{i}" for i in range(agents)],
                                 "limits": {"refund_eur": limit}},
                    "supervisor": {"person": True},
                },
                "steps": [
                    {"id": "resolve", "role": "resolver"},
                    {"id": "approve", "role": "supervisor", "after": "resolve",
                     "when": "refund_eur > limits.refund_eur", "packet": ["get_order_details"]},
                ],
                "capacity": {"supervisor": {"people": 1, "minutes_per_review": 8,
                                            "calendar": "office_hours"}},
            }
        },
    }  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.spec: dict[str, Any] = {}
        self.result: Organisation | Problem | None = None
        self.diagnosis: Diagnosis | None = None
        self.run: SimRun | None = None
        self.evaluation: Evaluation | None = None
        self.candidate: Organisation | None = None
        self.redesign: Organisation | None = None
        self.arms: tuple[Arm, ...] = ()

    def base(self) -> Organisation:
        return Organisation.model_validate(self.data)

    def sim(self) -> SimSpec:
        return SimSpec.model_validate(self.spec)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        "a retail unit whose resolver has {agents:d} agents and whose supervisor is 1 person on "
        "office hours, approving refunds above {limit:d}"
    )
)
def unit(ctx: Ctx, agents: int, limit: int) -> None:
    ctx.data = document(agents, limit)


@given(parsers.parse("a simulation of {days:d} days at {rate:d} cases an hour with seed {seed:d}"))
def simulation(ctx: Ctx, days: int, rate: int, seed: int) -> None:
    ctx.spec = {
        "seed": seed, "minutes": days * DAY, "arrivals_per_hour": {"retail": rate},
        "attributes": {"refund_eur": {"low": 0, "high": 300}},
        "service": {"resolver": {"mean_minutes": 12, "cv": 0.8}},
    }  # fmt: skip


@when(parsers.parse("the operator {operator} is applied"))
def operator(ctx: Ctx, operator: str) -> None:
    name, *args = re.findall(r'^\w+|"([^"]+)"', operator)
    args = [a for a in args if a]
    base = ctx.base()
    match operator.split()[0]:
        case "set_people":
            ctx.result = set_people(base, args[0], args[1], 2)
        case "set_limit":
            ctx.result = set_limit(base, args[0], args[1], args[2], 100)
        case "merge_steps":
            ctx.result = merge_steps(base, args[0], args[1], args[2])
        case "parallelise":
            ctx.result = parallelise(base, args[0], args[1])
    del name


@then(parsers.parse('it is refused naming "{name}" and the document is unchanged'))
def refused_unchanged(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.result, Problem), ctx.result
    assert name in f"{ctx.result.path} {ctx.result.message}"
    assert ctx.base() == Organisation.model_validate(document(3, 50))


@when("the designer evaluates add_capacity on retail's supervisor")
def evaluates_capacity(ctx: Ctx) -> None:
    proposal = Proposal(row="add_capacity", target="retail.supervisor", adoption="person")
    candidate = apply_row(ctx.base(), proposal)
    assert isinstance(candidate, Organisation)
    ctx.evaluation = evaluate_change(
        ctx.base(), candidate, ctx.sim(), AcceptRule(objective="lead_mean"),
        grants=GRANTS, badges=BADGES,
    )  # fmt: skip


@then(
    parsers.parse('it is not simulated and is reported as a proposal for a person naming "{path}"')
)
def for_a_person(ctx: Ctx, path: str) -> None:
    assert ctx.evaluation is not None
    assert ctx.evaluation.verdict == "for_a_person", ctx.evaluation
    assert ctx.evaluation.base is None
    assert any(path in r for r in ctx.evaluation.reasons)


@given(parsers.parse('a rework chance of {chance:g} on "{step}"'))
def rework(ctx: Ctx, chance: float, step: str) -> None:
    ctx.spec["rework"] = {step: chance}


@when("the base design is simulated and diagnosed")
def diagnosed(ctx: Ctx) -> None:
    run = simulate(ctx.base(), ctx.sim())
    assert isinstance(run, SimRun), run
    ctx.run = run
    ctx.diagnosis = diagnose(ctx.base(), run, process_measures(run, ctx.sim()))


@then(parsers.parse('the capacity constraint is "{resource}"'))
def capacity_constraint(ctx: Ctx, resource: str) -> None:
    assert ctx.diagnosis is not None
    assert ctx.diagnosis.capacity_constraint == resource, ctx.diagnosis.resources


@then("every activity's waiting is its unavailability plus its contention")
def waiting_split(ctx: Ctx) -> None:
    assert ctx.diagnosis is not None
    assert ctx.diagnosis.waiting
    assert any(w.unavailability > 0 for w in ctx.diagnosis.waiting)
    for split in ctx.diagnosis.waiting:
        assert split.waiting == pytest.approx(split.unavailability + split.contention)
        assert split.unavailability >= -1e-9
        assert split.contention >= -1e-9


@then(parsers.parse('the quality constraint is "{step}"'))
def quality_constraint(ctx: Ctx, step: str) -> None:
    assert ctx.diagnosis is not None
    assert ctx.diagnosis.quality_constraint == step


@then(parsers.parse('the rows that fire are "{a}" and "{b}"'))
def rows_fire(ctx: Ctx, a: str, b: str) -> None:
    assert ctx.diagnosis is not None
    assert {p.row for p in fired_rows(ctx.base(), ctx.diagnosis)} == {a, b}


def two_agent_steps() -> Organisation:
    data = document(3, 50)
    unit_ = data["units"]["retail"]
    unit_["roles"]["intake"] = {"charter": "Identify the case", "agents": ["a4"],
                                "tools": ["get_user_details"]}  # fmt: skip
    unit_["steps"] = [
        {"id": "intake", "role": "intake"},
        {"id": "resolve", "role": "resolver", "after": "intake"},
        {"id": "approve", "role": "supervisor", "after": "resolve",
         "when": "refund_eur > limits.refund_eur", "packet": ["get_order_details"]},
    ]  # fmt: skip
    return Organisation.model_validate(data)


@when("each of the four operators is applied where it can be")
def applied(ctx: Ctx) -> None:
    pass


@then("each result loads, keeps its invariants and differs from the base only at its target")
def operators_valid(ctx: Ctx) -> None:
    flat = two_agent_steps()
    cases = {
        "add_capacity": (
            flat,
            Proposal(row="add_capacity", target="retail.supervisor", adoption="person"),
            ("capacity",),
        ),
        "exception_routing": (
            flat,
            Proposal(row="exception_routing", target="retail.supervisor", adoption="automatic"),
            ("roles",),
        ),
        "case_ownership": (
            flat,
            Proposal(row="case_ownership", target="retail.resolve", adoption="automatic"),
            ("roles", "steps"),
        ),
        "parallelise": (
            flat,
            Proposal(row="parallelise", target="retail.resolve", adoption="automatic"),
            ("steps",),
        ),
    }
    for row, (base, proposal, sections) in cases.items():
        found = apply_row(base, proposal)
        assert isinstance(found, Organisation), (row, found)
        assert organisation_problems(found, GRANTS, BADGES, "x") == (), row
        assert invariant_problems(found, "x") == (), row
        before, after = base.units["retail"], found.units["retail"]
        changed = {
            k
            for k in ("roles", "steps", "controls", "capacity")
            if getattr(before, k) != getattr(after, k)
        }
        assert changed == set(sections), (row, changed)
        assert found.objectives == base.objectives
        assert found.invariants == base.invariants


def rule(tolerance: float) -> AcceptRule:
    return AcceptRule(
        objective="lead_mean",
        tolerances=(Tolerance(measure="person_share", relative=tolerance),),
    )


@when(
    parsers.parse(
        "exception_routing raises the resolver's limit to {value:d} and is evaluated on lead time "
        "with a tolerance of {tolerance:d}% on the share of cases a person decides"
    )
)
def routing_evaluated(ctx: Ctx, value: int, tolerance: int) -> None:
    proposal = Proposal(row="exception_routing", target="retail.supervisor", adoption="automatic")
    found = apply_row(ctx.base(), proposal, raise_to=value)
    assert isinstance(found, Organisation), found
    ctx.candidate = found
    ctx.evaluation = evaluate_change(
        ctx.base(), found, ctx.sim(), rule(tolerance / 100), grants=GRANTS, badges=BADGES
    )


@then("both designs met the same cases")
def same_cases(ctx: Ctx) -> None:
    assert ctx.evaluation is not None
    assert ctx.evaluation.same_cases


@then("it is rejected naming the share of cases a person decides")
def rejected(ctx: Ctx) -> None:
    assert ctx.evaluation is not None
    assert ctx.evaluation.verdict == "rejected", ctx.evaluation
    assert any("person_share" in r for r in ctx.evaluation.reasons)
    assert not any("lead_mean" in r for r in ctx.evaluation.reasons)


@when(parsers.parse("the tolerance on the share of cases a person decides is {tolerance:d}%"))
def wider(ctx: Ctx, tolerance: int) -> None:
    assert ctx.candidate is not None
    ctx.evaluation = evaluate_change(
        ctx.base(), ctx.candidate, ctx.sim(), rule(tolerance / 100), grants=GRANTS, badges=BADGES
    )


@then("it is accepted")
def accepted(ctx: Ctx) -> None:
    assert ctx.evaluation is not None
    assert ctx.evaluation.verdict == "accepted", ctx.evaluation


@given("a person's redesign that adds a second reviewer")
def redesign(ctx: Ctx) -> None:
    data = copy.deepcopy(ctx.data)
    data["units"]["retail"]["capacity"]["supervisor"]["people"] = 2
    ctx.redesign = Organisation.model_validate(data)


@when("the arms are evaluated")
def arms(ctx: Ctx) -> None:
    run = simulate(ctx.base(), ctx.sim())
    assert isinstance(run, SimRun)
    diagnosis = diagnose(ctx.base(), run, process_measures(run, ctx.sim()))
    chosen = next(p for p in fired_rows(ctx.base(), diagnosis) if p.adoption == "automatic")
    designer = apply_row(ctx.base(), chosen)
    random = random_change(ctx.base(), seed=1)
    assert isinstance(designer, Organisation)
    assert random is not None
    assert ctx.redesign is not None
    found = evaluate_arms(
        {"base": ctx.base(), "designer": designer, "random": random[1], "person": ctx.redesign},
        ctx.sim(),
    )
    assert isinstance(found, tuple), found
    assert all(isinstance(a, Arm) for a in found), found
    ctx.arms = found  # type: ignore[assignment]


@then(
    "the base, the designer's change, a random change and the person's redesign are each "
    "reported with lead time and the share of cases a person decides, on the same cases"
)
def arms_reported(ctx: Ctx) -> None:
    assert [a.name for a in ctx.arms] == ["base", "designer", "random", "person"]
    assert all(a.same_cases for a in ctx.arms)
    assert all(a.lead_mean > 0 for a in ctx.arms)
    person = next(a for a in ctx.arms if a.name == "person")
    base = next(a for a in ctx.arms if a.name == "base")
    assert person.lead_mean < base.lead_mean


def test_a_limit_above_a_control_is_refused() -> None:
    """Decision 3: exception routing never lifts a limit above a control on the same role."""
    data = document(3, 50)
    data["units"]["retail"]["controls"] = [
        {"actions": ["refund"], "above_eur": 100, "requires": "supervisor"}
    ]
    found = set_limit(Organisation.model_validate(data), "retail", "resolver", "refund_eur", 150)
    assert isinstance(found, Problem)
    assert "control" in found.message
