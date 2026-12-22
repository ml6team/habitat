"""Step definitions for features/persona_panels.feature (design note 122 §3, "Part 3 as
built"): the family rule over a profile's routes, a persona's own role, and a panel's
verdict, unanimous or split, on a log."""

import re
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Actor, Log, PanelAnswered, PanelSplit
from habitat_core.people import PeopleRouting, answer_request, request_rows
from habitat_core.problems import Problem
from habitat_core.simulated import (
    PanelSplitFound,
    PanelUnanimous,
    Persona,
    PersonaAnswerer,
    Voice,
    panel_family_problems,
    panel_outcome,
    persona_problems,
    plan,
)
from habitat_core.workspace import ModelsManifest
from tests import layer_logs as lg
from tests import people_logs as pl

scenarios("persona_panels.feature")

PROFILE = "local_fast"
JUDGE = "judge.completion"


def persona(name: str, route: str = "review_desk") -> Persona:
    return Persona(
        version=0, name=name, title=name.replace("_", " ").title(), role=f"person.{name}",
        routes=(route,), prompt=f"You are {name}.",  # type: ignore[arg-type]
    )  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.judge_family: str | None = None
        self.routes: dict[str, dict[str, Any]] = {}
        self.personas: list[Persona] = []
        self.problems: tuple[Problem, ...] = ()
        self.persona_data: dict[str, Any] = {}
        self.routing = pl.LAB
        self.log: Log = ()
        self.request = 0

    def models(self) -> ModelsManifest:
        judge: dict[str, Any] = {"backend": "ollama", "model": "judge-model"}
        if self.judge_family is not None:
            judge["family"] = self.judge_family
        return ModelsManifest.model_validate(
            {
                "version": 0,
                "backends": {"ollama": {"kind": "ollama", "base_url_env": "OLLAMA_BASE_URL"}},
                "roles": [JUDGE, *(p.role for p in self.personas)],
                "profiles": {PROFILE: {"judge.*": judge, **self.routes}},
            }
        )


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


# --- B122.6, B122.21: the family rule ---------------------------------------------------------


@given(parsers.parse('the judges route to the family "{family}"'))
def judges_family(ctx: Ctx, family: str) -> None:
    ctx.judge_family = family


@given("the judges route to no family")
def judges_no_family(ctx: Ctx) -> None:
    ctx.judge_family = None


@given(parsers.parse('the review desk\'s panel is "{a}" and "{b}", both on the family "{family}"'))
def panel_in_family(ctx: Ctx, a: str, b: str, family: str) -> None:
    for name in (a, b):
        ctx.personas.append(persona(name))
        ctx.routes[f"person.{name}"] = {"backend": "ollama", "model": name, "family": family}


@given(parsers.parse('the persona "{name}" routes to a model without a family'))
def without_family(ctx: Ctx, name: str) -> None:
    ctx.personas.append(persona(name))
    ctx.routes[f"person.{name}"] = {"backend": "ollama", "model": name}


@when("the workspace loads")
def loads(ctx: Ctx) -> None:
    ctx.problems = panel_family_problems(ctx.models(), tuple(ctx.personas), ctx.routing)


@then(parsers.parse('it is refused naming the route "{route}"'))
def refused_route(ctx: Ctx, route: str) -> None:
    assert ctx.problems, "nothing was refused"
    assert any(route in f"{p.path} {p.message}" for p in ctx.problems), ctx.problems


@then(parsers.parse('it is refused naming the role "{role}"'))
def refused_role(ctx: Ctx, role: str) -> None:
    assert ctx.problems, "nothing was refused"
    assert any(role in f"{p.path} {p.message}" for p in ctx.problems), ctx.problems


@then("nothing is refused")
def nothing_refused(ctx: Ctx) -> None:
    assert ctx.problems == (), ctx.problems


# --- B122.20: a persona's own role --------------------------------------------------------------


@given(parsers.parse('the persona "{name}" with the role "{role}"'))
def persona_with_role(ctx: Ctx, name: str, role: str) -> None:
    ctx.persona_data = {
        "version": 0, "name": name, "title": "Lead", "role": role, "routes": ["review_desk"],
        "prompt": "You lead the desk.",
    }  # fmt: skip


@when("it is read")
def read(ctx: Ctx) -> None:
    roles = ("person.reviewer", "person.desk_reviewer")
    found = persona_problems(f"{ctx.persona_data['name']}.yaml", ctx.persona_data, roles)
    ctx.problems = found if isinstance(found, tuple) else ()


@then(parsers.parse('it is refused naming "{a}" and "{b}"'))
def refused_both(ctx: Ctx, a: str, b: str) -> None:
    text = " ".join(f"{p.path} {p.message}" for p in ctx.problems)
    assert a in text, text
    assert b in text, text


# --- B122.7, B122.8: the panel's verdict --------------------------------------------------------


def voice(name: str) -> Voice:
    return Voice(persona=persona(name), digest=f"sha256:{name}")


@given(parsers.parse('a panel of "{a}" on "{fa}" and "{b}" on "{fb}"'))
def panel(ctx: Ctx, a: str, fa: str, b: str, fb: str) -> None:
    del fa, fb  # the families matter to the rule, not to the verdict
    ctx.personas = [persona(a), persona(b)]
    log = pl.handed_off_case(lg.started(), "ava")
    ctx.log = pl.raise_due(log)
    ctx.request = pl.request_on(ctx.log, "case")


@given("people.yaml lets a real person answer on the review desk")
def real_person_too(ctx: Ctx) -> None:
    row = next(r for r in request_rows(ctx.log) if r.seq == ctx.request)
    assert "human" in row.answerers


def answers(ctx: Ctx, given_: dict[str, str]) -> None:
    members = tuple(p.name for p in ctx.personas)
    for name, word in given_.items():
        actor = Actor(kind="simulated_person", id=f"person.{name}", digest=f"sha256:{name}")
        ctx.log = lg.add(ctx.log, PanelAnswered(request=ctx.request, verdict=word), actor)
        match panel_outcome(ctx.log, ctx.request, members):
            case PanelUnanimous(answer=answer, actor=by):
                payload = answer_request(ctx.log, ctx.request, answer, "simulated_person")
                assert not isinstance(payload, Problem), payload
                ctx.log = lg.add(ctx.log, payload, by)
            case PanelSplitFound(split=split):
                ctx.log = lg.add(ctx.log, split)
            case None:
                pass


@when(parsers.parse('"{a}" answers "{va}" and "{b}" answers "{vb}"'))
def split_answers(ctx: Ctx, a: str, va: str, b: str, vb: str) -> None:
    answers(ctx, {a: va, b: vb})


@when(parsers.parse('both answer "{word}"'))
def both_answer(ctx: Ctx, word: str) -> None:
    answers(ctx, {p.name: word for p in ctx.personas})


@then("the request is recorded as split with both verdicts")
def recorded_split(ctx: Ctx) -> None:
    (found,) = [e.payload for e in ctx.log if isinstance(e.payload, PanelSplit)]
    assert found.request == ctx.request
    assert found.verdicts == {"desk_reviewer": "ok", "desk_checker": "rework"}


@then("it stays open for a real person")
def open_for_person(ctx: Ctx) -> None:
    row = next(r for r in request_rows(ctx.log) if r.seq == ctx.request)
    assert row.state == "open"
    answerer = PersonaAnswerer(voices=tuple(voice(p.name) for p in ctx.personas))
    planned = plan(ctx.log, answerer, {})
    assert not [t for t in planned.tasks if t.request == ctx.request]
    assert any(s.request == ctx.request and "split" in s.why for s in planned.skipped)


@then(parsers.parse('the verdict is "{word}"'))
def verdict_is(ctx: Ctx, word: str) -> None:
    row = next(r for r in request_rows(ctx.log) if r.seq == ctx.request)
    assert row.state == "answered", row
    assert row.verdict == word, row
    assert not any(isinstance(e.payload, PanelSplit) for e in ctx.log)


@then("each answer is recorded with its persona's digest")
def digests_recorded(ctx: Ctx) -> None:
    found = {e.actor.id: e.actor.digest for e in ctx.log if isinstance(e.payload, PanelAnswered)}
    assert found == {f"person.{p.name}": f"sha256:{p.name}" for p in ctx.personas}


def test_a_routing_without_simulated_review_has_no_panel_to_check() -> None:
    """The rule reads only the routes a simulated person may answer (people.yaml)."""
    ctx = Ctx()
    ctx.judge_family = "gemma"
    ctx.routing = PeopleRouting.model_validate({"version": 0, "routes": {}})
    panel_in_family(ctx, "desk_reviewer", "desk_checker", "gemma")
    loads(ctx)
    assert ctx.problems == ()
