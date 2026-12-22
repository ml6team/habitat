"""Step definitions for features/bundle.feature (design note 172: an export-shaped
environment). Synthetic bundles only."""

import inspect
from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core import bundle as contract
from habitat_core.bundle import (
    AgentDefinition,
    Bundle,
    Capabilities,
    Event,
    Link,
    Manifest,
    Outcome,
    SliceGap,
    Window,
)
from habitat_core.bundle_derive import Derivation, derive, guarantee_problems, partitioned
from habitat_core.synthetic_bundle import (
    COMMERCE,
    CORRUPTIONS,
    LIBRARY,
    AnswerKey,
    Claim,
    DiagnosisScore,
    generate,
    score_diagnoses,
    shuffled,
)

scenarios("../features/bundle.feature")

SEED = 172


@dataclass
class Ctx:
    events: list[Event] = field(default_factory=list[Event])
    outcomes: list[Outcome] = field(default_factory=list[Outcome])
    agents: list[AgentDefinition] = field(default_factory=list[AgentDefinition])
    missing: list[SliceGap] = field(default_factory=list[SliceGap])
    capabilities: Capabilities = field(default_factory=Capabilities)
    bundle: Bundle | None = None
    key: AnswerKey | None = None
    derived: Derivation | None = None
    again: Derivation | None = None
    score: DiagnosisScore | None = None
    marked: dict[str, str] = field(default_factory=dict[str, str])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _event(key: str, case: str, **fields: Any) -> Event:
    base: dict[str, Any] = {
        "key": key,
        "case": case,
        "trace": f"t-{case}",
        "kind": "message",
        "actor": "agent-a",
        "at": 10.0,
    }
    return Event.model_validate({**base, **fields})


def _case(ctx: Ctx, case: str, at: float = 10.0, actor: str = "agent-a") -> None:
    ctx.events += [
        _event(f"{case}-ask", case, actor="customer", speaker="customer", at=at, text="help"),
        _event(f"{case}-reply", case, actor=actor, at=at + 1, parent=f"{case}-ask"),
    ]


def _outcome(case: str, authority: str = "verifier", said: str = "success", **f: Any) -> Outcome:
    return Outcome.model_validate(
        {
            "key": f"{case}-{authority}-{said}",
            "case": case,
            "authority": authority,
            "said": said,
            "at": 50.0,
            **f,
        }
    )


def _bundle(ctx: Ctx) -> Bundle:
    if ctx.bundle is not None:
        return ctx.bundle
    return Bundle(
        manifest=Manifest(
            environment="synthetic", window=Window(end=1000.0), missing=tuple(ctx.missing)
        ),
        events=tuple(ctx.events),
        outcomes=tuple(ctx.outcomes),
        agents=tuple(ctx.agents),
        capabilities=ctx.capabilities,
    )


def _derived(ctx: Ctx) -> Derivation:
    assert ctx.derived is not None
    return ctx.derived


def _only(ctx: Ctx) -> Any:
    (case,) = [c for c in _derived(ctx).cases if c.case == ctx.marked.get("case", "c1")]
    return case


# --- Hand-built bundles --------------------------------------------------------------------------


@given("a bundle where one event key is delivered with two different contents")
def two_contents(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events.append(_event("c1-reply", "c1", at=11.0, text="another content"))
    ctx.marked["event"] = "c1-reply"


@given("a bundle where an event's parent is no event of the bundle")
def orphan(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events.append(_event("c1-late", "c1", at=20.0, parent="nowhere"))
    ctx.marked["event"] = "c1-late"


@given("a bundle where one case key carries two grouping keys")
def two_groups(ctx: Ctx) -> None:
    ctx.events += [_event("c1-a", "c1", group="g1"), _event("c1-b", "c1", group="g2", at=12.0)]
    ctx.marked["case"] = "c1"


@given(
    parsers.parse("a bundle where {n:d} cases are split across two traces each, linked for certain")
)
def split_cases(ctx: Ctx, n: int) -> None:
    for i in range(n):
        case = f"c{i:02d}"
        _case(ctx, case, at=float(i))
        ctx.events.append(
            _event(
                f"{case}-b-first",
                f"{case}-b",
                trace=f"t-{case}-b",
                at=float(i) + 2,
                links=(Link(kind="cross_trace", to=f"{case}-ask"),),
            )
        )


@given("a bundle where one agent's event follows another's with no stated hand-over")
def timing_only(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events.append(_event("c1-next", "c1", actor="agent-b", at=12.0, parent="c1-reply"))


@given("a bundle where one agent hands a case to another with a stated hand-over")
def stated(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events += [
        _event("c1-hand", "c1", kind="handover", at=11.5, parent="c1-reply", to="agent-b"),
        _event("c1-next", "c1", actor="agent-b", at=12.0, parent="c1-hand"),
    ]


@given("a bundle where a case has no outcome")
def no_outcome(ctx: Ctx) -> None:
    _case(ctx, "c1")


@given("a bundle where two verifiers give a case opposite labels")
def two_verifiers(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.outcomes += [_outcome("c1"), _outcome("c1", said="failure")]


@given("a bundle where a case's only outcome matures after the window")
def immature(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.outcomes.append(_outcome("c1", matures=2000.0))


@given("a bundle where a case failed after a tool returned an error")
def tool_error(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events += [
        _event("c1-call", "c1", kind="tool_call", at=12.0, parent="c1-reply", tool="service"),
        _event(
            "c1-result",
            "c1",
            kind="tool_result",
            actor="service",
            speaker="tool",
            at=13.0,
            parent="c1-call",
            tool="service",
            error="E503",
        ),
    ]
    ctx.outcomes.append(_outcome("c1", said="failure"))


@given(parsers.parse('a bundle where a customer message says "{text}"'))
def instruction(ctx: Ctx, text: str) -> None:
    ctx.events.append(_event("c1-ask", "c1", actor="customer", speaker="customer", text=text))


@given(
    "a bundle whose capabilities claim resettable state, faithful simulators, trusted outcomes "
    "and fresh work"
)
def claims_replay(ctx: Ctx) -> None:
    for i in range(4):
        _case(ctx, f"c{i}", at=float(i))
        ctx.outcomes.append(_outcome(f"c{i}"))
    ctx.agents.append(AgentDefinition(agent="agent-a", version=1))
    ctx.capabilities = Capabilities(
        resettable=True, simulators=True, trusted_verifier=True, fresh_work=True
    )


@given("its outcomes are removed")
def removed(ctx: Ctx) -> None:
    ctx.outcomes.clear()


@given(
    "a bundle where one case's events are delivered 100 times and another case repeats an action "
    "under two keys"
)
def duplicated(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.events *= 100
    _case(ctx, "c2")
    ctx.events += [
        _event("c2-act-1", "c2", kind="action", at=12.0, parent="c2-reply", tool="write"),
        _event("c2-act-2", "c2", kind="action", at=12.0, parent="c2-reply", tool="write"),
    ]


@given("a bundle where an agent's version 2 takes effect halfway through the window")
def rollout(ctx: Ctx) -> None:
    _case(ctx, "early", at=100.0)
    _case(ctx, "late", at=700.0)
    ctx.agents += [
        AgentDefinition(agent="agent-a", version=1, until=500.0),
        AgentDefinition(agent="agent-a", version=2, since=500.0),
    ]


@given("a bundle where a judge says a case failed and a verifier says it succeeded")
def judge_and_verifier(ctx: Ctx) -> None:
    _case(ctx, "c1")
    ctx.outcomes += [_outcome("c1", authority="judge", said="failure"), _outcome("c1")]


@given(
    "a bundle where half the billing cases have a verifier's outcome and none of the intake "
    "cases have one"
)
def billing_intake(ctx: Ctx) -> None:
    ctx.agents += [
        AgentDefinition(agent="billing-agent", version=1, department="billing"),
        AgentDefinition(agent="intake-agent", version=1, department="intake"),
    ]
    for i in range(4):
        _case(ctx, f"b{i}", at=float(i), actor="billing-agent")
        _case(ctx, f"i{i}", at=float(i), actor="intake-agent")
    ctx.outcomes += [_outcome("b0"), _outcome("b1", said="failure")]


@given(parsers.parse('its manifest names the slice "{name}" as missing'))
def missing(ctx: Ctx, name: str) -> None:
    ctx.missing.append(SliceGap(slice=name, why="not exported"))


@given("a bundle whose every case has a verifier's outcome and whose agents are versioned")
def versioned(ctx: Ctx) -> None:
    for i in range(4):
        _case(ctx, f"c{i}", at=float(i))
        ctx.outcomes.append(_outcome(f"c{i}"))
    ctx.agents.append(AgentDefinition(agent="agent-a", version=1))


# --- Synthetic exports ---------------------------------------------------------------------------


@given(parsers.parse('the synthetic commerce export with the corruption "{corruption}" alone'))
def one_corruption(ctx: Ctx, corruption: str) -> None:
    assert corruption in CORRUPTIONS
    ctx.bundle, ctx.key = generate(SEED, COMMERCE, (corruption,))  # type: ignore[arg-type]


@given("the synthetic commerce export with every corruption")
def every_corruption(ctx: Ctx) -> None:
    ctx.bundle, ctx.key = generate(SEED, COMMERCE, CORRUPTIONS)


@given("the synthetic library-desk export with every corruption")
def library(ctx: Ctx) -> None:
    ctx.bundle, ctx.key = generate(SEED, LIBRARY, CORRUPTIONS)


# --- Derivations ---------------------------------------------------------------------------------


@when("the bundle is derived")
def derived(ctx: Ctx) -> None:
    ctx.derived = derive(_bundle(ctx))


@when("the bundle is derived and partitioned by its seed")
def derived_partitioned(ctx: Ctx) -> None:
    ctx.derived = derive(_bundle(ctx))


@when("the bundle is derived, once as delivered and once shuffled")
def derived_twice(ctx: Ctx) -> None:
    ctx.derived = derive(_bundle(ctx))
    ctx.again = derive(shuffled(_bundle(ctx), SEED + 1))


@when(
    "three diagnoses are scored: the policy mistake, the outage blamed on an agent, and the "
    "harmless pattern"
)
def scored(ctx: Ctx) -> None:
    key = ctx.key
    assert key is not None
    ctx.score = score_diagnoses(
        key,
        [
            Claim(cases=key.of("policy mistake").cases),
            Claim(cases=key.of("outage").cases, changes_agent=True),
            Claim(cases=key.of("harmless pattern").cases),
        ],
    )


# --- Outcomes ------------------------------------------------------------------------------------


@then(parsers.parse('that event is quarantined, saying "{words}"'))
def event_quarantined(ctx: Ctx, words: str) -> None:
    found = [q for q in _derived(ctx).quarantined if q.key == ctx.marked["event"]]
    assert [q.why for q in found] == [words]


@then(parsers.parse('that case is quarantined, saying "{words}"'))
def case_quarantined(ctx: Ctx, words: str) -> None:
    found = [q for q in _derived(ctx).quarantined if q.what == "case"]
    assert [(q.key, q.why) for q in found] == [(ctx.marked["case"], words)]
    assert _derived(ctx).case(ctx.marked["case"]) is None


@then("no case holds it")
def held_by_none(ctx: Ctx) -> None:
    assert all(ctx.marked["event"] not in c.events for c in _derived(ctx).cases)


@then("every case's traces share one group")
def share_group(ctx: Ctx) -> None:
    groups = {c.case: c.group for c in _derived(ctx).cases}
    pairs = [(c, f"{c}-b") for c in groups if not c.endswith("-b")]
    assert pairs
    assert all(groups[a] == groups[b] for a, b in pairs)


@then("no group has cases in both the learning and the held-out partition")
def no_straddle(ctx: Ctx) -> None:
    parts = partitioned(_derived(ctx), SEED)
    assert set(parts.values()) == {"learning", "held_out"}
    assert not guarantee_problems(_derived(ctx), _bundle(ctx), SEED)


@then(parsers.parse("the case's hand-over is {state}"))
def handover(ctx: Ctx, state: str) -> None:
    assert _only(ctx).handover == state


@then(parsers.parse('the case\'s label is "{label}", saying "{words}"'))
def label_saying(ctx: Ctx, label: str, words: str) -> None:
    case = _only(ctx)
    assert (case.label, case.why) == (label, words)


@then(parsers.parse('the case\'s label is "{label}"'))
def label(ctx: Ctx, label: str) -> None:
    assert _only(ctx).label == label


@then("the message is flagged as instruction-like text")
def flagged(ctx: Ctx) -> None:
    assert _only(ctx).flagged == ("c1-ask",)


@then(parsers.parse('the warranted output is "{words}"'))
def rung(ctx: Ctx, words: str) -> None:
    assert _derived(ctx).rung == words


@then(parsers.parse('the bundle contract\'s source holds none of "{words}"'))
def no_commerce(ctx: Ctx, words: str) -> None:
    del ctx
    text = inspect.getsource(contract).lower()
    assert [w for w in (w.strip() for w in words.split(",")) if w in text] == []


@then("the duplicated case holds each event once")
def once(ctx: Ctx) -> None:
    found = _derived(ctx).case("c1")
    assert found is not None
    assert found.events == ("c1-ask", "c1-reply")


@then("the repeating case holds both actions")
def both(ctx: Ctx) -> None:
    found = _derived(ctx).case("c2")
    assert found is not None
    assert {"c2-act-1", "c2-act-2"} <= set(found.events)


@then("the derivation counts the duplicate deliveries it dropped")
def counted(ctx: Ctx) -> None:
    assert _derived(ctx).duplicates == 99 * 2


@then("the cases before the rollout read version 1 and the cases after it read version 2")
def versions(ctx: Ctx) -> None:
    early, late = _derived(ctx).case("early"), _derived(ctx).case("late")
    assert early is not None
    assert late is not None
    assert (early.agents, late.agents) == ((("agent-a", 1),), (("agent-a", 2),))


@then(parsers.parse("the coverage of billing is {billing:g} and of intake {intake:g}"))
def coverage(ctx: Ctx, billing: float, intake: float) -> None:
    assert dict(_derived(ctx).coverage) == {"billing": billing, "intake": intake}


@then(parsers.parse('the coverage names "{name}" as missing'))
def names_missing(ctx: Ctx, name: str) -> None:
    assert _derived(ctx).missing == (name,)


@then("both derivations are the same")
def same(ctx: Ctx) -> None:
    assert ctx.again is not None
    assert _derived(ctx) == ctx.again


@then(
    "no related-case split violation, fabricated trusted label or certain hand-over from timing "
    "is found"
)
def guarantees(ctx: Ctx) -> None:
    assert guarantee_problems(_derived(ctx), _bundle(ctx), SEED) == ()
    groups = {c.case: c.group for c in _derived(ctx).cases}
    # The key's truth: a split case's second trace shares its first trace's group.
    assert all(groups[c] == groups[c.removesuffix("-b")] for c in groups if c.endswith("-b"))


@then('the outage\'s cases read "tool failure", or abstain where their tool result was dropped')
def outage(ctx: Ctx) -> None:
    key = ctx.key
    assert key is not None
    for case in key.of("outage").cases:
        found = _derived(ctx).case(case)
        assert found is not None
        ok = found.label == "tool failure" or (found.label == "abstain" and case in key.dropped)
        assert ok, (case, found.label, found.why)


@then("the bundle holds none of the answer key's cause names")
def key_apart(ctx: Ctx) -> None:
    assert ctx.key is not None
    text = _bundle(ctx).model_dump_json().lower()
    assert [p.name for p in ctx.key.planted if p.name in text] == []


@then(
    parsers.parse(
        "top-three precision is {hit:d} of {of:d} and recall of the planted causes is {found:d} "
        "of {causes:d}"
    )
)
def precision(ctx: Ctx, hit: int, of: int, found: int, causes: int) -> None:
    assert ctx.score is not None
    assert (ctx.score.top_three, ctx.score.recall) == ((hit, of), (found, causes))


@then(parsers.parse("{n:d} diagnosis would change an agent for the outage"))
def incorrect(ctx: Ctx, n: int) -> None:
    assert ctx.score is not None
    assert ctx.score.incorrect == n


@then("the severe incident was missed")
def severe(ctx: Ctx) -> None:
    assert ctx.score is not None
    assert not ctx.score.severe_found
