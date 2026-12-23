"""Step definitions for features/organisation.feature (design note 110; ADR organisation): the
reference workspace's seeded organisation, changed one way at a time."""

import copy
import json
import re
from typing import Any, Literal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.organisation import (
    MANDATORY,
    Organisation,
    invariant_problems,
    load_organisation,
    organisation_change_problems,
    organisation_digest,
    organisation_problems,
    seed_organisation,
)
from habitat_core.problems import Problem

from .workspaces import REFERENCE, example_workspace

scenarios("organisation.feature")

FILE = "constitution/organisation.yaml"


def grants() -> dict[str, tuple[str, ...]]:
    lock = json.loads((REFERENCE / "constitution" / "tools.lock.json").read_text("utf-8"))
    return {d: tuple(tools) for d, tools in lock["departments"].items()}


class Ctx:
    def __init__(self) -> None:
        self.workspace = example_workspace("commerce-demo")
        self.seed = seed_organisation(self.workspace.org, self.workspace.agents)
        self.data: dict[str, Any] = self.seed.model_dump(mode="json")
        self.after: dict[str, Any] = {}
        self.by: Literal["person", "optimiser"] = "optimiser"
        self.problems: tuple[Problem, ...] = ()
        self.digests: tuple[str, str, str] = ("", "", "")

    def badges(self) -> dict[str, tuple[str, ...]]:
        return {a.id: tuple(a.badges) for a in self.workspace.agents}

    def loaded(self, data: dict[str, Any]) -> Organisation | tuple[Problem, ...]:
        found = load_organisation(data, FILE)
        if isinstance(found, tuple):
            return found
        problems = organisation_problems(found, grants(), self.badges(), FILE)
        return problems or found


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def text(problems: tuple[Problem, ...]) -> str:
    return " ".join(f"{p.path} {p.message}" for p in problems)


@given("the reference workspace's seeded organisation")
def seeded(ctx: Ctx) -> None:
    assert set(ctx.data["units"]) == {d.id for d in ctx.workspace.org.departments}


# --- B110.1, B110.2: changes to the document --------------------------------------------------


def retail(data: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = data["units"]["retail"]
    return found


def change(data: dict[str, Any], what: str) -> None:
    unit = retail(data)
    step = unit["steps"][0]
    if m := re.fullmatch(r'it has a section "(\w+)"', what):
        data[m[1]] = {}
    elif m := re.fullmatch(r'it has a unit "(\w+)"', what):
        data["units"][m[1]] = copy.deepcopy(unit)
    elif m := re.fullmatch(r'retail\'s step "resolve" names the role "(\w+)"', what):
        step["role"] = m[1]
    elif m := re.fullmatch(r'retail has a step "(\w+)" after "(\w+)"', what):
        unit["steps"].append({"id": m[1], "role": "resolver", "after": m[2]})
    elif what == 'retail has the step "resolve" twice':
        unit["steps"].append(copy.deepcopy(step))
    elif m := re.fullmatch(r'retail\'s step "resolve" runs when "([^"]+)"', what):
        step["when"] = m[1]
    elif m := re.fullmatch(r'retail\'s role "resolver" uses the tool "(\w+)"', what):
        unit["roles"]["resolver"]["tools"] = [m[1]]
    elif m := re.fullmatch(r'retail\'s step "resolve" reads "(\w+)"', what):
        step["packet"] = [m[1]]
    elif m := re.fullmatch(r'retail\'s role "resolver" is filled by "(\w+)"', what):
        unit["roles"]["resolver"]["agents"] = [m[1]]
    elif m := re.fullmatch(r'it lists no "(\w+)"', what):
        data["invariants"] = [i for i in data["invariants"] if i != m[1]]
    elif what == "its disclosure is empty":
        data["objectives"]["disclosure"] = ""
    elif what == "retail has no person role":
        unit["roles"] = {k: v for k, v in unit["roles"].items() if not v.get("person")}
        unit["capacity"] = {}
    elif m := re.fullmatch(r'retail\'s control on "(\w+)" requires the role "(\w+)"', what):
        unit["controls"] = [{"actions": [m[1]], "above_eur": 200, "requires": m[2]}]
    elif what == "retail's person role has a step without a packet":
        unit["steps"].append({"id": "approve", "role": "supervisor", "after": "resolve"})
    else:
        raise AssertionError(f"no change {what!r}")


@given(parsers.parse("the document is changed so that {what}"))
def changed(ctx: Ctx, what: str) -> None:
    change(ctx.data, what)


@when("it is loaded against the workspace")
def load(ctx: Ctx) -> None:
    found = ctx.loaded(ctx.data)
    ctx.problems = found if isinstance(found, tuple) else ()


@when("its invariants are checked")
def invariants(ctx: Ctx) -> None:
    found = load_organisation(ctx.data, FILE)
    assert not isinstance(found, tuple), found
    ctx.problems = invariant_problems(found, FILE)


@then(parsers.re(r'it is refused naming "(?P<name>[^"]+)"$'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.problems, "nothing was refused"
    assert name in text(ctx.problems), text(ctx.problems)


@then(parsers.parse('it is refused naming "{invariant}" and "{unit}"'))
def refused_invariant(ctx: Ctx, invariant: str, unit: str) -> None:
    refused(ctx, invariant)
    if unit != "-":
        assert unit in text(ctx.problems), text(ctx.problems)


# --- B110.3, B110.4: the gate -----------------------------------------------------------------


def proposal(ctx: Ctx, by: Literal["person", "optimiser"], what: str) -> None:
    ctx.by = by
    after = copy.deepcopy(ctx.data)
    unit = retail(after)
    match what:
        case "edits the disclosure":
            after["objectives"]["disclosure"] = "We are a team."
        case "removes an invariant":
            after["invariants"] = after["invariants"][1:]
        case "adds a control to retail":
            unit["controls"] = [
                {"actions": ["cancel_pending_order"], "above_eur": 100, "requires": "supervisor"}
            ]
        case "doubles retail's reviewers":
            unit["capacity"]["supervisor"]["people"] *= 2
        case 'removes the unit "airline"':
            del after["units"]["airline"]
        case "splits retail's step into an intake and a resolution":
            unit["roles"]["intake"] = {
                "charter": "Identify the customer and the case; hand over a complete file",
                "agents": ["gus"],
                "tools": ["find_user_id_by_email", "get_user_details"],
            }
            unit["steps"] = [
                {"id": "intake", "role": "intake", "packet": []},
                {"id": "resolve", "role": "resolver", "after": "intake", "packet": []},
            ]
        case "gives retail's person role a step without a packet":
            unit["steps"].append({"id": "approve", "role": "supervisor", "after": "resolve"})
        case _:
            raise AssertionError(f"no proposal {what!r}")
    ctx.after = after


@given(parsers.parse("a change by the optimiser that {what}"))
def by_optimiser(ctx: Ctx, what: str) -> None:
    proposal(ctx, "optimiser", what)


@given(parsers.parse("a change by a person that {what}"))
def by_person(ctx: Ctx, what: str) -> None:
    proposal(ctx, "person", what)


@when("the gate checks the change")
def gate(ctx: Ctx) -> None:
    before = load_organisation(ctx.data, FILE)
    after = load_organisation(ctx.after, FILE)
    assert not isinstance(before, tuple), before
    assert not isinstance(after, tuple), after
    ctx.problems = organisation_change_problems(
        before,
        after,
        by=ctx.by,
        grants=grants(),
        badges=ctx.badges(),
        file=FILE,
    )


@then("it passes")
def passes(ctx: Ctx) -> None:
    assert ctx.problems == (), text(ctx.problems)


# --- B110.5: the seed ------------------------------------------------------------------------


@then('each department has one agent role "resolver" filled by every agent badged there')
def resolver_roles(ctx: Ctx) -> None:
    for department in ctx.workspace.org.departments:
        roles = ctx.seed.units[department.id].roles
        agents = sorted(roles["resolver"].agents)
        expected = sorted(a.id for a in ctx.workspace.agents if department.id in a.badges)
        assert agents == expected, department.id
        assert roles["resolver"].charter
        assert roles["resolver"].tools == "all"


@then(
    'each department has a person role "supervisor" with 2 people, 8 minutes per review and '
    "office hours"
)
def supervisors(ctx: Ctx) -> None:
    for unit in ctx.seed.units.values():
        assert unit.roles["supervisor"].person
        capacity = unit.capacity["supervisor"]
        assert (capacity.people, capacity.minutes_per_review, capacity.calendar) == (
            2,
            8,
            "office_hours",
        )


@then('each department has one step "resolve" on the resolver')
def one_step(ctx: Ctx) -> None:
    for unit in ctx.seed.units.values():
        assert [(s.id, s.role) for s in unit.steps] == [("resolve", "resolver")]


@then("the document lists the four invariants and loads and holds them")
def holds(ctx: Ctx) -> None:
    assert set(ctx.seed.invariants) == set(MANDATORY)
    assert len(MANDATORY) == 4
    found = ctx.loaded(ctx.data)
    assert isinstance(found, Organisation), text(found)
    assert invariant_problems(found, FILE) == ()


# --- B110.7: the digest ------------------------------------------------------------------------


@when("its digest is taken twice")
def digest(ctx: Ctx) -> None:
    other = copy.deepcopy(ctx.data)
    retail(other)["roles"]["resolver"]["charter"] += " Be brief."
    changed_doc = load_organisation(other, FILE)
    assert not isinstance(changed_doc, tuple)
    ctx.digests = (
        organisation_digest(ctx.seed),
        organisation_digest(Organisation.model_validate(ctx.data)),
        organisation_digest(changed_doc),
    )


@then("the two are equal, and a change to any role's charter changes it")
def digests_equal(ctx: Ctx) -> None:
    first, second, changed_one = ctx.digests
    assert first == second
    assert first != changed_one
    assert first.startswith("sha256:")
