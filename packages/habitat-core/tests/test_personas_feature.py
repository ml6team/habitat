"""Step definitions for features/personas.feature (design note 084)."""

import json
import re

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Log, RequestRoute
from habitat_core.people import (
    Acknowledge,
    Approve,
    Decline,
    Keep,
    PersonAnswer,
    Review,
    RollBack,
)
from habitat_core.problems import Problem
from habitat_core.simulated import (
    VERDICTS,
    Persona,
    PersonaAnswerer,
    PersonPlan,
    PersonView,
    Task,
    Voice,
    answer_of,
    persona_digest,
    persona_problems,
    plan,
    verdict,
    view_of,
    view_text,
)
from habitat_core.workspace import Route
from tests import layer_logs as lg
from tests import people_logs as pl

scenarios("personas.feature")

DESK = {
    "version": 0,
    "name": "desk_reviewer",
    "title": "Senior librarian on the review desk",
    "role": "person.desk_reviewer",
    "routes": ["review_desk"],
    "prompt": "You review the desk's handed-off cases.",
}
ROUTE = Route(backend="ollama", model="gemma4:e2b-16k", temperature=0)
SUBJECTS = {
    "an episode": "episode",
    "a case": "case",
    "a decision": "decision",
    "a promotion": "promotion",
    "an alarm": "alarm",
}


def persona(name: str, routes: tuple[RequestRoute, ...]) -> Persona:
    return Persona.model_validate(
        {**DESK, "name": name, "routes": list(routes), "prompt": f"You are {name}."}
    )


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.loaded: Persona | tuple[Problem, ...] | None = None
        self.parsed: PersonAnswer | str | None = None
        self.view: PersonView | Problem | None = None
        self.personas: list[Persona] = []
        self.plan: PersonPlan | None = None
        self.archives: dict[str, object] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def built_view(ctx: Ctx) -> PersonView:
    assert isinstance(ctx.view, PersonView), ctx.view
    return ctx.view


# --- B084.1 ----------------------------------------------------------------------------------


@when(
    parsers.re(
        r'the persona file "(?P<file>[^"]+)" is loaded with (?P<change>.+), against the declared '
        r'roles "(?P<roles>[^"]+)"'
    )
)
def load_persona(ctx: Ctx, file: str, change: str, roles: str) -> None:
    data: dict[str, object] = dict(DESK)
    if found := re.fullmatch(r'the (name|role) "([^"]+)"', change):
        data[found.group(1)] = found.group(2)
    elif found := re.fullmatch(r'the routes "([^"]+)"', change):
        data["routes"] = found.group(1).split(",")
    elif change == "an empty prompt":
        data["prompt"] = "  "
    else:
        raise AssertionError(change)
    ctx.loaded = persona_problems(file, data, tuple(roles.split(",")))


@then(parsers.parse('it is refused naming "{field}"'))
def refused_naming(ctx: Ctx, field: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(p.path == field or (p.path or "").startswith(f"{field}.") for p in ctx.loaded), [
        (p.path, p.message) for p in ctx.loaded
    ]
    assert all(p.file == "personas/desk_reviewer.yaml" for p in ctx.loaded)


# --- B084.2, B084.4, B084.9 ------------------------------------------------------------------


@when(parsers.parse("the answer {answer} to a request on {subject} is parsed"))
def parse_answer(ctx: Ctx, answer: str, subject: str) -> None:
    ctx.parsed = verdict(answer[1:-1], SUBJECTS[subject])


@then(parsers.parse('there is no answer, and the reason says "{reason}"'))
def no_answer(ctx: Ctx, reason: str) -> None:
    assert isinstance(ctx.parsed, str), ctx.parsed
    assert reason in ctx.parsed, ctx.parsed


@given("any text a model might answer with")
def any_text(ctx: Ctx) -> None:
    """The property below draws the texts."""


@when("it is parsed as an answer to a request on an episode, a decision or a promotion")
def parsed_property(ctx: Ctx) -> None:
    words = sorted({w for kind in VERDICTS.values() for w in kind} | {"maybe", "yes", ""})

    def objects() -> st.SearchStrategy[str]:
        return st.builds(
            lambda word, note, noise, fence: (
                f"{noise}```json\n{json.dumps({'verdict': word, 'note': note})}\n```"
                if fence
                else f"{noise}{json.dumps({'verdict': word, 'note': note})}{noise}"
            ),
            st.one_of(st.sampled_from(words), st.integers(), st.none()),
            st.text(max_size=20),
            st.text(max_size=10).filter(lambda s: "{" not in s and "}" not in s),
            st.booleans(),
        )

    @settings(max_examples=200, deadline=None)
    @hypothesis_given(
        st.one_of(st.text(max_size=60), objects()),
        st.sampled_from(("episode", "decision", "promotion")),
    )
    def law(text: str, kind: str) -> None:
        found = verdict(text, kind)
        if isinstance(found, str):
            return
        word = said(found)
        assert word in VERDICTS[kind]
        assert word in text

    law()


def said(answer: PersonAnswer) -> str:
    match answer:
        case Approve():
            return "approve"
        case Decline():
            return "decline"
        case Keep():
            return "keep"
        case RollBack():
            return "roll_back"
        case Review(verdict=v):
            return v
        case Acknowledge():
            return "acknowledge"
        case _:
            raise AssertionError(answer)


@then("a parsed verdict is one the text contains and the subject allows")
def law_holds(ctx: Ctx) -> None:
    """Asserted by the property."""


@when(parsers.parse('the verdict "{word}" with the note "{note}" answers a request on {subject}'))
def verdict_answers(ctx: Ctx, word: str, note: str, subject: str) -> None:
    ctx.parsed = answer_of(word, note, SUBJECTS[subject])


@then(
    parsers.re(
        r'the answer is an? (?P<what>[a-z]+)(?: "(?P<verdict>[a-z_]+)")? '
        r'with the (?P<field>reason|note) "(?P<text>[^"]+)"'
    )
)
def answer_is(ctx: Ctx, what: str, verdict: str | None, field: str, text: str) -> None:
    expected = {
        "approval": Approve(reason=text),
        "decline": Decline(reason=text),
        "keep": Keep(note=text),
        "rollback": RollBack(reason=text),
        "review": Review(verdict=verdict or "ok", note=text),  # type: ignore[arg-type]
        "acknowledgement": Acknowledge(note=text),
    }[what]
    assert ctx.parsed == expected, ctx.parsed


# --- Views (B084.3, B084.5, B084.6) -----------------------------------------------------------


@given("a run with a handed-off episode whose grade names a trace")
def handed_off_with_trace(ctx: Ctx) -> None:
    ctx.log = pl.episode(ctx.log, "ava", "7", "ep-handed", handed_off=True)
    ctx.log = pl.raise_due(ctx.log)


@given("the run's archive lacks that trace")
def archive_lacks(ctx: Ctx) -> None:
    ctx.archives = {}


@given("a run with a handed-off case on the floor recorded without a trace")
def floor_case(ctx: Ctx) -> None:
    ctx.log = pl.handed_off_case(ctx.log, "ava", "case-12")
    ctx.log = pl.raise_due(ctx.log)


@given("a run with a handed-off episode whose archive holds its conversation")
def handed_off_archived(ctx: Ctx) -> None:
    handed_off_with_trace(ctx)
    ctx.archives = {pl.trace("ep-handed"): pl.archive("ep-handed")}


@given("a run with a supervised recommendation and its request")
def recommendation(ctx: Ctx) -> None:
    ctx.log, _ = pl.recommendation(ctx.log, "ava")
    ctx.log = pl.raise_due(ctx.log)


@when(parsers.parse("the person's view of the {what}'s request is built"))
def view(ctx: Ctx, what: str) -> None:
    kind = {"handoff": ("episode", "case"), "decision": ("decision",)}[what]
    request = next(
        e.seq
        for e in ctx.log
        if e.payload.type == "PersonRequested" and e.payload.subject.kind in kind  # type: ignore[union-attr]
    )
    ctx.view = view_of(ctx.log, request, ctx.archives, {"retail": "Refund within 30 days."})  # type: ignore[arg-type]


@then("there is no view, and the reason names the missing trace")
def no_view(ctx: Ctx) -> None:
    assert isinstance(ctx.view, Problem), ctx.view
    assert pl.trace("ep-handed") in ctx.view.message


@then("it says no conversation was recorded, and holds the agent, the task and the handoff")
def from_log(ctx: Ctx) -> None:
    text = view_text(built_view(ctx))
    assert "no conversation was recorded" in text
    assert "ava" in text
    assert "task 7" in text
    assert "case-12" in text
    assert "Handed off to a person: yes" in text


@then(
    "it holds the request's reason, the conversation, how it ended, that it was handed off and "
    "the grader's outcome"
)
def episode_view(ctx: Ctx) -> None:
    found = built_view(ctx)
    text = view_text(found)
    assert found.verdicts == ("ok", "rework", "grade_wrong")
    assert "handoff" in text
    assert "Customer: I want to return order #W123." in text
    assert "Agent called get_order_details" in text
    assert "customer_transfer" in text
    assert "Handed off to a person: yes" in text
    assert "The grader's verdict: fail" in text
    assert "Refund within 30 days." in text


@then("it holds none of the grader's checks, gold or the state diff")
def no_gold(ctx: Ctx) -> None:
    text = view_text(built_view(ctx))
    for secret in (pl.SECRET_CHECK, pl.SECRET_GOLD, pl.GOLD):
        assert secret not in text


@then("it holds the gate's outcome and mode and every reason with its verdict and text")
def decision_view(ctx: Ctx) -> None:
    found = built_view(ctx)
    text = view_text(found)
    assert found.verdicts == ("approve", "decline")
    assert "The gate's outcome: promote, supervised" in text
    assert "- pass validation: validation gained" in text
    assert "Validation:" in text
    assert "Sealed:" in text


# --- B084.7, the digest (Hypothesis) ----------------------------------------------------------


@given("any persona and model route")
def any_persona(ctx: Ctx) -> None:
    """The property below draws them."""


@when("the digest is computed twice")
def digest_twice(ctx: Ctx) -> None:
    @settings(max_examples=60, deadline=None)
    @hypothesis_given(
        st.text(min_size=1, max_size=40).filter(lambda s: s.strip() != ""),
        st.lists(st.sampled_from(("review_desk", "gate", "alarms")), min_size=1, unique=True),
        st.sampled_from(("gemma4:e2b-16k", "stub-person", "fake-model")),
        st.one_of(st.none(), st.floats(0, 1)),
    )
    def law(prompt: str, routes: list[str], model: str, temperature: float | None) -> None:
        found = Persona.model_validate({**DESK, "routes": routes, "prompt": prompt})
        route = Route(backend="ollama", model=model, temperature=temperature)
        digest = persona_digest(found, route)
        assert digest == persona_digest(Persona.model_validate(found.model_dump()), route)
        assert digest.startswith("sha256:")
        other_prompt = found.model_copy(update={"prompt": prompt + " Be brief."})
        assert persona_digest(other_prompt, route) != digest
        other_routes = found.model_copy(
            update={"routes": ("gate",) if tuple(routes) != ("gate",) else ("review_desk",)}
        )
        assert persona_digest(other_routes, route) != digest
        other_model = route.model_copy(update={"model": model + "-v2"})
        assert persona_digest(found, other_model) != digest

    law()


@then("both are equal")
def equal(ctx: Ctx) -> None:
    """Asserted by the property."""


@then("changing the prompt, the routes or the route's model changes it")
def changes(ctx: Ctx) -> None:
    """Asserted by the property."""


# --- B084.8, which persona answers ------------------------------------------------------------


@given(
    parsers.parse(
        'personas "{second}" and "{first}" answering the gate and "{desk}" answering the review '
        "desk"
    )
)
def personas(ctx: Ctx, second: str, first: str, desk: str) -> None:
    ctx.personas = [
        persona(second, ("gate",)),
        persona(first, ("gate",)),
        persona(desk, ("review_desk",)),
    ]


@given(
    "a run with a handed-off episode, a supervised recommendation and a tamper alarm simulated "
    "people may answer"
)
def three_requests(ctx: Ctx) -> None:
    ctx.log = pl.episode(ctx.log, "ava", "4", "ep-handed", handed_off=True)
    ctx.log, _ = pl.recommendation(ctx.log, "ben")
    ctx.log = pl.episode(ctx.log, "ava", "5", "ep-tamper", outcome="tamper")
    ctx.log = pl.raise_due(ctx.log, pl.ALARMS_TOO)


@when("the person plans with those personas")
def plans(ctx: Ctx) -> None:
    voices = tuple(Voice(persona=p, digest=persona_digest(p, ROUTE)) for p in ctx.personas)
    ctx.plan = plan(ctx.log, PersonaAnswerer(voices=voices), {})


@then(
    parsers.parse(
        'the handoff\'s request goes to "{desk}" and the decision\'s to "{gate}" and "{second}"'
    )
)
def goes_to(ctx: Ctx, desk: str, gate: str, second: str) -> None:
    # Amended by note 122 §3: the gate's panel is both personas on its route.
    assert ctx.plan is not None
    handoff = pl.request_on(ctx.log, "episode")
    decision = pl.request_on(ctx.log, "decision")
    by_request: dict[int, list[Task]] = {}
    for task in ctx.plan.tasks:
        by_request.setdefault(task.request, []).append(task)
    assert set(by_request) == {handoff, decision}
    assert [(t.persona, t.answerer) for t in by_request[handoff]] == [(desk, f"person.{desk}")]
    panel = sorted((t.persona, t.answerer) for t in by_request[decision])
    assert panel == sorted([(gate, f"person.{gate}"), (second, f"person.{second}")])
    assert all(t.answer is None for t in by_request[decision])
    digests = {p.name: persona_digest(p, ROUTE) for p in ctx.personas}
    assert all(t.digest == digests[str(t.persona)] for t in by_request[decision])


@then("it skips the alarm's request, saying no persona answers the alarms route")
def skips_alarm(ctx: Ctx) -> None:
    assert ctx.plan is not None
    alarm = pl.request_on(ctx.log, "alarm")
    (why,) = [s.why for s in ctx.plan.skipped if s.request == alarm]
    assert why == "no persona answers the alarms route"
