"""Step definitions for features/process_simulation.feature (design note 112)."""

import itertools
import math
from datetime import UTC, datetime
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.organisation import Organisation
from habitat_core.problems import Problem
from habitat_core.process_sim import (
    SimRun,
    SimSpec,
    process_measures,
    simulate,
    to_ocel,
)

scenarios("process_simulation.feature")

DAY = 24 * 60
START = datetime(2026, 10, 19, tzinfo=UTC)  # a Monday


def document(
    agents: int, people: int, limit: float, calendar: str = "office_hours"
) -> dict[str, Any]:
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
                "capacity": {"supervisor": {"people": people, "minutes_per_review": 8,
                                            "calendar": calendar}},
            }
        },
    }  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.spec: dict[str, Any] = {}
        self.refusal: tuple[Problem, ...] = ()
        self.runs: list[SimRun] = []
        self.erlang = 0.0

    def organisation(self, data: dict[str, Any] | None = None) -> Organisation:
        return Organisation.model_validate(data or self.data)

    def run(self, data: dict[str, Any] | None = None) -> SimRun:
        found = simulate(self.organisation(data), SimSpec.model_validate(self.spec))
        assert isinstance(found, SimRun), found
        return found


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def base_spec(days: int, seed: int) -> dict[str, Any]:
    return {
        "seed": seed,
        "minutes": days * DAY,
        "arrivals_per_hour": {"retail": 3.0},
        "attributes": {"refund_eur": {"low": 0, "high": 300}},
        "service": {"resolver": {"mean_minutes": 12, "cv": 0.8}},
        "sla_minutes": 8 * 60,
    }


@given(
    parsers.parse(
        "a retail unit with a resolver of {agents:d} agents and a supervisor of {people:d} person "
        "on office hours"
    )
)
def unit(ctx: Ctx, agents: int, people: int) -> None:
    ctx.data = document(agents, people, 100)


@given(
    parsers.parse(
        'steps: resolve on the resolver, then approve on the supervisor when "{when}" with a '
        "limit of {limit:d}"
    )
)
def steps(ctx: Ctx, when: str, limit: int) -> None:
    unit_ = ctx.data["units"]["retail"]
    assert unit_["steps"][1]["when"] == when
    assert unit_["roles"]["resolver"]["limits"]["refund_eur"] == limit
    ctx.spec = base_spec(2, 1)


@given(parsers.parse("a simulation spec where {change}"))
def changed(ctx: Ctx, change: str) -> None:
    match change:
        case 'arrivals are set for the unit "warehouse"':
            ctx.spec["arrivals_per_hour"]["warehouse"] = 1.0
        case 'a service time is set for the role "nobody"':
            ctx.spec["service"]["nobody"] = {"mean_minutes": 5}
        case 'the supervisor\'s calendar is "night_shift"':
            ctx.data["units"]["retail"]["capacity"]["supervisor"]["calendar"] = "night_shift"
        case "retail's arrival rate is -1":
            ctx.spec["arrivals_per_hour"]["retail"] = -1
        case 'the rework chance of "resolve" is 1.5':
            ctx.spec["rework"] = {"resolve": 1.5}
        case _:
            raise AssertionError(change)


@when("the simulation is asked for")
def asked(ctx: Ctx) -> None:
    try:
        spec = SimSpec.model_validate(ctx.spec)
    except ValueError as error:
        ctx.refusal = (Problem(code="invalid_spec", message=str(error)),)
        return
    found = simulate(ctx.organisation(), spec)
    assert isinstance(found, tuple), "it simulated"
    ctx.refusal = found


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    text = " ".join(f"{p.path} {p.message}" for p in ctx.refusal)
    assert name in text, text


@given(parsers.parse("a simulation spec over {days:d} days with seed {seed:d}"))
def spec_days(ctx: Ctx, days: int, seed: int) -> None:
    ctx.spec = base_spec(days, seed)


@given(
    parsers.parse(
        "a simulation spec over {days:d} days with seed {seed:d} and a rework chance of "
        '{chance:g} on "{step}"'
    )
)
def spec_rework(ctx: Ctx, days: int, seed: int, chance: float, step: str) -> None:
    ctx.spec = {**base_spec(days, seed), "rework": {step: chance}}


@when("the design and the design without its approval step are simulated")
def two_designs(ctx: Ctx) -> None:
    without = document(2, 1, 100)
    without["units"]["retail"]["steps"] = without["units"]["retail"]["steps"][:1]
    ctx.runs = [ctx.run(), ctx.run(without), ctx.run()]


@then("both runs have the same arrivals and the same case attributes")
def same_cases(ctx: Ctx) -> None:
    first, second, _ = ctx.runs
    assert first.cases
    assert [(c.id, c.arrived, c.attributes) for c in first.cases] == [
        (c.id, c.arrived, c.attributes) for c in second.cases
    ]


@then("simulating the design again gives an equal run")
def equal_again(ctx: Ctx) -> None:
    assert ctx.runs[0] == ctx.runs[2]


@when("the design is simulated")
def simulated(ctx: Ctx) -> None:
    ctx.runs = [ctx.run()]


@then("the cases with refund_eur above 100 visit approve and the others do not")
def conditional(ctx: Ctx) -> None:
    (run,) = ctx.runs
    visited = {a.case for a in run.activities if a.step == "approve"}
    finished = {c.id for c in run.cases if c.finished is not None}
    above = {c.id for c in run.cases if c.attributes["refund_eur"] > 100}
    assert visited
    assert visited == above & (visited | finished)
    assert not visited & {c.id for c in run.cases if c.attributes["refund_eur"] <= 100}


def open_at(minute: float) -> bool:
    day, within = divmod(minute % (7 * DAY), DAY)
    return day < 5 and 9 * 60 <= within < 17 * 60


@then("no approve activity starts outside Monday to Friday, 09:00 to 17:00")
def office_hours(ctx: Ctx) -> None:
    (run,) = ctx.runs
    starts = [a.started for a in run.activities if a.step == "approve"]
    assert starts
    assert all(open_at(t) for t in starts)


@given(
    parsers.parse(
        "a single agent step served by {servers:d} agents at {load:d}% utilisation with "
        "exponential service"
    )
)
def queue(ctx: Ctx, servers: int, load: int) -> None:
    ctx.data = document(servers, 1, 1e9)
    ctx.data["units"]["retail"]["steps"] = ctx.data["units"]["retail"]["steps"][:1]
    mean = 10.0
    rate = load / 100 * servers / mean  # per minute
    ctx.spec = {
        "seed": 0, "minutes": DAY,
        "arrivals_per_hour": {"retail": rate * 60},
        "service": {"resolver": {"mean_minutes": mean, "kind": "exponential"}},
    }  # fmt: skip
    a = rate * mean
    rho = a / servers
    tail = a**servers / math.factorial(servers) / (1 - rho)
    p_wait = tail / (sum(a**k / math.factorial(k) for k in range(servers)) + tail)
    ctx.erlang = p_wait * mean / (servers * (1 - rho))


@when(parsers.parse("it is simulated over {days:d} days with seed {seed:d}"))
def long_run(ctx: Ctx, days: int, seed: int) -> None:
    ctx.spec.update({"minutes": days * DAY, "seed": seed})
    ctx.runs = [ctx.run()]


@then("the mean waiting time is within 15% of the Erlang C value")
def erlang(ctx: Ctx) -> None:
    (run,) = ctx.runs
    waits = [a.started - a.queued for a in run.activities]
    mean = sum(waits) / len(waits)
    assert len(waits) > 10_000
    assert abs(mean - ctx.erlang) <= 0.15 * ctx.erlang, (mean, ctx.erlang)


@when("the design is simulated and measured")
def measured(ctx: Ctx) -> None:
    ctx.runs = [ctx.run()]


@then("every case's lead time equals its touch time plus its waiting time")
def lead_time(ctx: Ctx) -> None:
    (run,) = ctx.runs
    found = process_measures(run, SimSpec.model_validate(ctx.spec))
    assert found.cases
    for case in found.cases:
        assert case.lead == pytest.approx(case.touch + case.waiting)


@then("every role's utilisation is between 0 and 1")
def utilisation(ctx: Ctx) -> None:
    (run,) = ctx.runs
    found = process_measures(run, SimSpec.model_validate(ctx.spec))
    assert found.utilisation
    assert all(0 <= u <= 1 for u in found.utilisation.values())


@then("handoffs per case count the changes of role along each case")
def handoffs(ctx: Ctx) -> None:
    (run,) = ctx.runs
    found = process_measures(run, SimSpec.model_validate(ctx.spec))
    for case in found.cases:
        roles = [
            a.role for a in sorted(run.activities, key=lambda a: a.started) if a.case == case.id
        ]
        assert case.handoffs == sum(1 for x, y in itertools.pairwise(roles) if x != y)


@then(
    parsers.parse(
        "about {share:d}% of completed approvals send the case back to resolve, within sampling "
        "error"
    )
)
def rework(ctx: Ctx, share: int) -> None:
    (run,) = ctx.runs
    approvals = [a for a in run.activities if a.step == "approve"]
    back = [a for a in approvals if a.rework]
    n = len(approvals)
    assert n > 200
    p = share / 100
    assert abs(len(back) / n - p) <= 3 * math.sqrt(p * (1 - p) / n)
    for activity in back:
        later = [
            a for a in run.activities
            if a.case == activity.case and a.step == "resolve" and a.queued >= activity.completed
        ]  # fmt: skip
        assert later


@when("the design is simulated and exported to OCEL 2.0")
def exported(ctx: Ctx) -> None:
    ctx.runs = [ctx.run()]


@then("every activity has a start and a complete event related to its case and its role")
def ocel_events(ctx: Ctx) -> None:
    (run,) = ctx.runs
    log = to_ocel(run, START)
    assert {t["name"] for t in log["objectTypes"]} == {"case", "role"}
    events = log["events"]
    assert len(events) == 2 * len(run.activities)
    objects = {o["id"] for o in log["objects"]}
    for event in events:
        related = {r["qualifier"]: r["objectId"] for r in event["relationships"]}
        assert related["case"] in objects
        assert related["resource"] in objects


@then("the events' times are ISO 8601 and in order")
def ocel_times(ctx: Ctx) -> None:
    (run,) = ctx.runs
    times = [datetime.fromisoformat(e["time"]) for e in to_ocel(run, START)["events"]]
    assert times == sorted(times)
    assert times[0] >= START


def test_a_design_differing_where_no_case_goes_compares_equal() -> None:
    """Note 112 §5: a step no case reaches changes nothing, case by case."""
    from habitat_core.process_sim import DesignComparison, compare_designs

    a = document(2, 1, 1e9)  # no refund ever exceeds the limit: approve is never visited
    b = document(2, 1, 1e9)
    b["units"]["retail"]["capacity"]["supervisor"]["people"] = 5
    spec = SimSpec.model_validate(base_spec(3, 2))
    found = compare_designs(Organisation.model_validate(a), Organisation.model_validate(b), spec)
    assert isinstance(found, DesignComparison)
    assert found.lead_differences
    assert set(found.lead_differences.values()) == {0.0}
