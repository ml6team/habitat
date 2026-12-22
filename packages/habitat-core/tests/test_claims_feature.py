"""Step definitions for features/claims.feature (design note 170: a claim is registered, then
confirmed once on fresh work). Synthetic groups only: no record data."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.claim_calibration import crossing
from habitat_core.confirmation import (
    ClaimState,
    ConfirmationReading,
    ConfirmationRegistration,
    ConfirmDesign,
    GroupOutcome,
    accounted,
    claim_state,
    confirm_design,
    confirmation_problem,
    group_outcome,
    read_confirmation,
    register_confirmation,
)
from habitat_core.evidence import EvaluationRegister, GroupUse, Use
from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.membership import (
    Clause,
    FeatureValue,
    Predicate,
    default_predicate,
    members,
    predicate_problems,
)
from habitat_core.protection import (
    Slice,
    SliceReading,
    paired,
    required_slices,
    unpaired,
)

scenarios("../features/claims.feature")

PARENT = "sha256:" + "a" * 64
CANDIDATE = "sha256:" + "b" * 64
DEV_VISITS = ("the cancelled trip's Airline visit", "travel abroad's Airline visit")


@dataclass
class Ctx:
    features: dict[str, dict[str, FeatureValue]] = field(default_factory=dict[str, Any])
    register: EvaluationRegister = field(default_factory=EvaluationRegister)
    registration: ConfirmationRegistration | None = None
    recorded: list[ConfirmationRegistration] = field(default_factory=list[Any])
    read: list[str] = field(default_factory=list[str])
    refused: str = ""
    said: list[str] = field(default_factory=list[str])
    reading: ConfirmationReading | None = None
    slice: SliceReading | None = None
    slices: tuple[Slice, ...] = ()
    outcome: GroupOutcome | None = None
    design: ConfirmDesign | None = None
    state: ClaimState | None = None
    predicate: Predicate | None = None
    selected: tuple[str, ...] = ()
    spec: Any = None
    other: ConfirmationRegistration | None = None
    gains: tuple[float, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _names(text: str) -> list[str]:
    return [n.strip() for n in text.split(",") if n.strip()]


def _register(
    ctx: Ctx, cap: int, *, plays: int = 1, run: int = 1, candidate: str = CANDIDATE
) -> ConfirmationRegistration:
    return register_confirmation(
        experiment="an-experiment", experiment_run=run, parent=PARENT, candidate=candidate,
        agents=("kai",), predicate=default_predicate(("kai",)), features=ctx.features,
        register=ctx.register, cap=cap, plays=plays, effect_win=0.8,
        departments=("telecom",),
    )  # fmt: skip


def _groups(names: list[str], agent: str = "kai") -> dict[str, dict[str, FeatureValue]]:
    return {
        g: {"department": "telecom" if agent == "kai" else "airline", "agent": agent, "family": g}
        for g in names
    }


def _registration(ctx: Ctx) -> ConfirmationRegistration:
    assert ctx.registration is not None
    return ctx.registration


def _clause(text: str) -> Clause:
    feature, op, value = text.split(" ", 2)
    parsed: FeatureValue
    if op in ("in", "not_in"):
        parsed = tuple(_names(value))
    elif value.replace(".", "", 1).isdigit():
        parsed = float(value)
    else:
        parsed = value
    return Clause(feature=feature, op=op, value=parsed)


def _outcomes(won: int, lost: int, tied: int, missing: int = 0) -> list[GroupOutcome]:
    found = [group_outcome(f"w{i}", ("pass",), ("fail",)) for i in range(won)]
    found += [group_outcome(f"l{i}", ("fail",), ("pass",)) for i in range(lost)]
    found += [group_outcome(f"t{i}", ("pass",), ("pass",)) for i in range(tied)]
    found += [group_outcome(f"m{i}", ("ungradable",), ("pass",)) for i in range(missing)]
    return found


# --- The pool and the registration ---------------------------------------------------------------


@given(parsers.parse('Kai\'s department holds the held-out groups "{groups}"'))
def held_out(ctx: Ctx, groups: str) -> None:
    ctx.features = _groups(_names(groups))


@given(parsers.parse('the register shows "{groups}" used by the experiment "{name}"'))
def used(ctx: Ctx, groups: str, name: str) -> None:
    ctx.register = EvaluationRegister(
        groups=tuple(
            GroupUse(group=g, uses=(Use(experiment=name, purpose="held_out", look=1),))
            for g in _names(groups)
        )
    )


@when(parsers.parse("a confirmation is registered for Kai with a cap of {cap:d} groups"))
def registered(ctx: Ctx, cap: int) -> None:
    ctx.registration = _register(ctx, cap)
    ctx.reading = read_confirmation(ctx.registration, [])
    ctx.said += [ctx.registration.insufficient, ctx.registration.design.text]


@when(
    parsers.parse(
        "a confirmation is registered for Kai with a cap of {cap:d} groups and {plays:d} plays a "
        "group"
    )
)
def registered_plays(ctx: Ctx, cap: int, plays: int) -> None:
    ctx.registration = _register(ctx, cap, plays=plays)


@then(parsers.parse("its split manifest holds {n:d} groups"))
def manifest_holds(ctx: Ctx, n: int) -> None:
    assert len(_registration(ctx).manifest) == n, _registration(ctx).manifest


@then(parsers.parse('its split manifest holds none of "{groups}"'))
def manifest_none(ctx: Ctx, groups: str) -> None:
    assert not set(_registration(ctx).manifest) & set(_names(groups))


@given(parsers.parse("a confirmation for Kai with a cap of {cap:d} groups was registered"))
def was_registered(ctx: Ctx, cap: int) -> None:
    ctx.registration = _register(ctx, cap)
    ctx.recorded.append(ctx.registration)


@given("it was read")
def was_read(ctx: Ctx) -> None:
    ctx.read.append(_registration(ctx).digest)


@when(parsers.parse("it is asked again with a cap of {cap:d} groups"))
def asked_again(ctx: Ctx, cap: int) -> None:
    ctx.refused = confirmation_problem(_register(ctx, cap), ctx.recorded, ctx.read) or ""


@when("another candidate is registered in the same experiment run")
def another(ctx: Ctx) -> None:
    asked = _register(ctx, 12, candidate="sha256:" + "c" * 64)
    ctx.refused = confirmation_problem(asked, ctx.recorded, ctx.read) or ""


@then(parsers.parse('it is refused, saying "{said}"'))
def refused(ctx: Ctx, said: str) -> None:
    assert said in ctx.refused, ctx.refused


# --- Membership ----------------------------------------------------------------------------------


@when(parsers.parse('the predicate "{clause}" is checked against the feature table'))
def checked(ctx: Ctx, clause: str) -> None:
    ctx.refused = "; ".join(predicate_problems(Predicate(clauses=(_clause(clause),))))


@given("a feature table of 6 groups of Kai and 4 of Dev, 2 of Kai's ending in a handoff")
def table(ctx: Ctx) -> None:
    ctx.features = {
        **_groups([f"k{i}" for i in range(6)]), **_groups([f"d{i}" for i in range(4)], "dev"),
    }  # fmt: skip
    for g, row in ctx.features.items():
        row["ending"] = "handoff" if g in ("k0", "k1") else "write"


@when(parsers.parse('the predicate "{text}" selects members'))
def selects(ctx: Ctx, text: str) -> None:
    ctx.predicate = Predicate(clauses=tuple(_clause(c.strip()) for c in text.split(";")))
    ctx.selected = members(ctx.predicate, ctx.features)


@then(parsers.parse("it selects {n:d} groups"))
def selects_n(ctx: Ctx, n: int) -> None:
    assert len(ctx.selected) == n, ctx.selected


@then("the predicate's digest is the same when its clauses are given in another order")
def same_digest(ctx: Ctx) -> None:
    assert ctx.predicate is not None
    turned = Predicate(clauses=tuple(reversed(ctx.predicate.clauses)))
    assert turned.digest == ctx.predicate.digest


@when(
    parsers.parse(
        "a confirmation is registered twice for the same experiment run with a cap of {cap:d} "
        "groups"
    )
)
def twice(ctx: Ctx, cap: int) -> None:
    ctx.registration = _register(ctx, cap)
    ctx.recorded = [_register(ctx, cap)]
    ctx.other = _register(ctx, cap, run=2)


@then("both split manifests are the same")
def same_manifest(ctx: Ctx) -> None:
    assert ctx.recorded[0].manifest == _registration(ctx).manifest


@then("the manifest for another experiment run differs")
def other_manifest(ctx: Ctx) -> None:
    assert ctx.other is not None
    assert ctx.other.manifest != _registration(ctx).manifest


# --- Slices --------------------------------------------------------------------------------------


@when(
    parsers.parse(
        "a slice of tolerance {tolerance:f} reads {won:d} won, {lost:d} lost and {tied:d} tied "
        "groups"
    )
)
def slice_reads(ctx: Ctx, tolerance: float, won: int, lost: int, tied: int) -> None:
    ctx.slice = paired(Slice(name="a slice", source="diff", tolerance=tolerance), won, lost, tied)


@when(parsers.parse("a hard slice reads {won:d} won, {lost:d} lost and {tied:d} tied groups"))
def hard_reads(ctx: Ctx, won: int, lost: int, tied: int) -> None:
    hard = Slice(name="a required handoff", source="plan risk", tolerance=0.0, hard=True)
    ctx.slice = paired(hard, won, lost, tied)
    ctx.registration = register_confirmation(
        experiment="e", experiment_run=1, parent=PARENT, candidate=CANDIDATE, agents=("kai",),
        predicate=default_predicate(("kai",)), features=_groups([f"h{i}" for i in range(12)]),
        register=EvaluationRegister(), cap=12,
    )  # fmt: skip
    outcomes = _outcomes(7, 1, 4)
    ctx.reading = read_confirmation(ctx.registration, outcomes, slices=(ctx.slice,))
    ctx.said = [str(read_confirmation(ctx.registration, outcomes).gain_points)]


@then(parsers.parse('the slice reads "{reading}"'))
def slice_word(ctx: Ctx, reading: str) -> None:
    assert ctx.slice is not None
    assert ctx.slice.reading == reading, ctx.slice.text


@then("the gain is not reduced by it")
def gain_kept(ctx: Ctx) -> None:
    assert ctx.reading is not None
    assert str(ctx.reading.gain_points) == ctx.said[0]
    assert ctx.reading.claim == "confirmed"


@when(
    parsers.parse(
        'the slices are required for a change set of Dev that touched "{tool}" with the plan\'s '
        'risks "{risk}" and a past harm at "{harm}"'
    )
)
def slices_required(ctx: Ctx, tool: str, risk: str, harm: str) -> None:
    ctx.slices = required_slices(
        tools=(tool,), visits=(harm, *DEV_VISITS), past_harms=(harm,), risks=(risk,)
    )


def _slice(ctx: Ctx, name: str) -> Slice:
    return next(s for s in ctx.slices if s.name == name)


@then(parsers.parse('a slice "{name}" comes from the diff'))
def from_diff(ctx: Ctx, name: str) -> None:
    assert _slice(ctx, name).source == "diff"


@then("a slice for each of Dev's other visits comes from the process graph")
def from_process(ctx: Ctx) -> None:
    assert all(_slice(ctx, v).source == "process" for v in DEV_VISITS)


@then(parsers.parse('a slice "{name}" comes from a past harm'))
def from_harm(ctx: Ctx, name: str) -> None:
    assert _slice(ctx, name).source == "past harm"


@then(parsers.parse('a slice "{name}" comes from the plan\'s risks and is a hard invariant'))
def from_risk(ctx: Ctx, name: str) -> None:
    found = _slice(ctx, name)
    assert found.source == "plan risk"
    assert found.hard
    assert found.tolerance == 0.0


@when(
    parsers.parse(
        "a process visit reads {passed:d} of {played:d} plays with the change against "
        "{ref_passed:d} of {ref_played:d} in the reference, at a tolerance of {tolerance:f}"
    )
)
def visit_reads(
    ctx: Ctx, passed: int, played: int, ref_passed: int, ref_played: int, tolerance: float
) -> None:
    visit = Slice(name="the shopping trip's Airline visit", source="process", tolerance=tolerance)
    ctx.slice = unpaired(visit, passed, played, ref_passed, ref_played)


@then(parsers.parse("its lower bound is below {bound:f}"))
def lower_below(ctx: Ctx, bound: float) -> None:
    assert ctx.slice is not None
    assert ctx.slice.lower is not None
    assert ctx.slice.lower < bound, ctx.slice.text


# --- Withdrawn, stopped, unknown -----------------------------------------------------------------


@given(parsers.parse('a confirmation of the configuration "{config}" that read "{claim}"'))
def confirmed_of(ctx: Ctx, config: str, claim: str) -> None:
    ctx.features = _groups([f"h{i}" for i in range(12)])
    ctx.registration = _register(ctx, 12, candidate=config)
    ctx.reading = read_confirmation(ctx.registration, _outcomes(9, 0, 3))
    assert ctx.reading.claim == claim


@when(parsers.parse('the configuration in effect is "{config}"'))
def in_effect(ctx: Ctx, config: str) -> None:
    ctx.state = claim_state(_registration(ctx), ctx.reading, config, ended=True)
    assert ctx.state is not None
    ctx.said.append(ctx.state.text)


@then(parsers.parse('its claim is "{claim}"'))
def claim_is(ctx: Ctx, claim: str) -> None:
    found = ctx.state.claim if ctx.state is not None else ctx.reading.claim if ctx.reading else ""
    assert found == claim, (found, ctx.said)


@then(parsers.parse('it says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    texts = [*ctx.said]
    if ctx.reading is not None:
        texts.append(ctx.reading.text)
    if ctx.design is not None:
        texts.append(ctx.design.text)
    assert any(words in t for t in texts), texts


@when(parsers.parse('a group\'s plays read "{change}" with the change and "{start}" without'))
def group_plays(ctx: Ctx, change: str, start: str) -> None:
    ctx.outcome = group_outcome("g", _names(change), _names(start))


@then(parsers.parse("the group is {state} on {n:d} known {word}"))
def group_is(ctx: Ctx, state: str, n: int, word: str) -> None:
    del word
    assert ctx.outcome is not None
    assert (ctx.outcome.state, ctx.outcome.pairs) == (state, n), ctx.outcome


@given(parsers.parse("a registration of {n:d} groups"))
def registration_of(ctx: Ctx, n: int) -> None:
    ctx.features = _groups([f"h{i}" for i in range(n)])
    ctx.registration = _register(ctx, n)


@when(parsers.parse("{missing:d} of its groups have no known pair and the other {won:d} are won"))
def some_missing(ctx: Ctx, missing: int, won: int) -> None:
    ctx.reading = read_confirmation(_registration(ctx), _outcomes(won, 0, 0, missing))


@when("the experiment ended before its reading")
def ended_before(ctx: Ctx) -> None:
    ctx.state = claim_state(_registration(ctx), None, CANDIDATE, ended=True)


@when(parsers.parse("it reads {won:d} won, {lost:d} lost and {tied:d} tied groups"))
def reads(ctx: Ctx, won: int, lost: int, tied: int) -> None:
    ctx.reading = read_confirmation(_registration(ctx), _outcomes(won, lost, tied))


@then("Tango's lower bound is above 0")
def tango_above(ctx: Ctx) -> None:
    assert ctx.reading is not None
    assert ctx.reading.lower is not None
    assert ctx.reading.lower > 0


# --- The design ----------------------------------------------------------------------------------


@when(
    parsers.parse(
        "a confirmation of {groups:d} groups is designed for a change that wins {win:d} percent"
    )
)
def designed(ctx: Ctx, groups: int, win: int) -> None:
    ctx.design = confirm_design(groups, effect_win=win / 100)


@then("it is not sufficient")
def not_sufficient(ctx: Ctx) -> None:
    assert ctx.design is not None
    assert not ctx.design.sufficient


@then(
    parsers.parse(
        "its threshold holds the false-claim rate within {limit:d} percent for every number of "
        "untied groups up to {cap:d}"
    )
)
def holds_every(ctx: Ctx, limit: int, cap: int) -> None:
    assert ctx.design is not None
    assert ctx.design.alpha is not None
    assert all(crossing([m], ctx.design.alpha) <= limit / 100 for m in range(1, cap + 1))


@then(
    "the registration holds the parent, the candidate, the workload, the membership, the split "
    "manifest, the outcome, the tolerances, the seed schedule, the cap, the stopping rule, the "
    "family and the design"
)
def holds_all(ctx: Ctx) -> None:
    found = _registration(ctx)
    assert found.parent == PARENT
    assert found.candidate == CANDIDATE
    assert found.agents == ("kai",)
    assert found.departments == ("telecom",)
    assert found.predicate_digest == found.predicate.digest
    assert found.unit == "group"
    assert len(found.manifest) == 8
    assert found.manifest_digest.startswith("sha256:")
    assert "ungradable is unknown" in found.outcome
    assert found.tolerances == ()
    assert [s.group for s in found.seeds] == list(found.manifest)
    assert found.cap == 12
    assert found.stopping == "one terminal look"
    assert found.family == (CANDIDATE,)
    assert found.design.alpha is not None


@then("its digest changes when its cap changes")
def digest_changes(ctx: Ctx) -> None:
    assert _register(ctx, 10).digest != _registration(ctx).digest


@then("its design gives note 166's line beside the registered threshold")
def design_beside(ctx: Ctx) -> None:
    assert "note 166's line beside" in _registration(ctx).design.text


@then("each group's seeds are 1, 2 and 3 in both arms")
def seeds_both(ctx: Ctx) -> None:
    assert all(s.seeds == (1, 2, 3) for s in _registration(ctx).seeds)


@then("some groups play the change first and some the start first")
def orders(ctx: Ctx) -> None:
    assert {s.first for s in _registration(ctx).seeds} == {"change", "start"}


# --- The spec ------------------------------------------------------------------------------------


def _spec(**harness: Any) -> dict[str, Any]:
    return {
        "version": 0, "kind": "layers", "subject": "scenarios", "chain": True,
        "seeds": [0, 1, 2], "lab_runner": "claude-code", "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "reference_plays": 10,
        "harness": {
            "agents": ["kai", "dev"], "check": {"plays": 5}, "screen": {},
            "lab": {"max_loops": 1, "max_experiment_runs": 3}, **harness,
        },
    }  # fmt: skip


@when("a spec sets harness.confirm with harness.evidence 1")
def confirm_v1(ctx: Ctx) -> None:
    ctx.spec = load_lab_spec(_spec(evidence=1, confirm={}), "harness.yaml")
    assert isinstance(ctx.spec, tuple), ctx.spec
    ctx.refused = "; ".join(p.message for p in ctx.spec)


@then(parsers.parse('the spec is refused, saying "{said}"'))
def spec_refused(ctx: Ctx, said: str) -> None:
    assert said in ctx.refused, ctx.refused


@given("a spec of version 2 without harness.confirm")
def spec_v2(ctx: Ctx) -> None:
    ctx.spec = load_lab_spec(_spec(evidence=2, start="baseline"), "harness.yaml")


@then("its digest is the digest it had before note 170")
def digest_kept(ctx: Ctx) -> None:
    assert isinstance(ctx.spec, LabSpec), ctx.spec
    assert "confirm" not in ctx.spec.model_dump(mode="json")["harness"]


# --- Accounted once ------------------------------------------------------------------------------


@given(
    parsers.parse("two learning loops that gained {one:d} and {two:d} points on their own classes")
)
def two_loops(ctx: Ctx, one: int, two: int) -> None:
    ctx.gains = (float(one), float(two))


@given(
    parsers.parse(
        'a confirmation of the configuration in effect that read "{claim}" with a gain of '
        "{gain:d} points"
    )
)
def confirmed_with(ctx: Ctx, claim: str, gain: int) -> None:
    ctx.features = _groups([f"h{i}" for i in range(12)])
    ctx.registration = _register(ctx, 12)
    found = read_confirmation(ctx.registration, _outcomes(9, 0, 3))
    ctx.reading = found.model_copy(update={"gain_points": float(gain)})
    assert ctx.reading.claim == claim


@then(parsers.parse("the claim's gain is {gain:d} points"))
def claim_gain(ctx: Ctx, gain: int) -> None:
    found = accounted(ctx.gains, ctx.reading)
    ctx.said.append(found.text)
    assert found.gain_points == gain
    assert found.loops_sum == sum(ctx.gains)
