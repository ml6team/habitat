"""Step definitions for features/spend_on_record.feature (design note 100), with its laws:
an arm's spend is its episodes' sum or none, a learner's usage sums every call it reports, and
a measurement's seeds are never the gate's."""

from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from hypothesis import given as given_
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.episodes import Usage
from habitat_core.events import Envelope, GateDecided, computed_hash
from habitat_core.gate import (
    Arm,
    GatePolicy,
    GatingRun,
    MeasureSettings,
    SealedEvidence,
    sealed_evidence,
    sealed_seeds,
    sealed_size,
    summarise,
)
from habitat_core.jsonl import parse_jsonl
from habitat_core.learning import ContextResult, ProposedContext, reported_usage, summed_usage
from habitat_core.prices import priced_usd
from habitat_core.workspace import ModelsManifest, Route, Workspace

from .workspaces import REPO, example_workspace

scenarios("spend_on_record.feature")

SAMPLE_RUN = REPO / "fixtures" / "sample-run" / "events.jsonl"
POLICY = GatePolicy(version=0)


def resolve_usage() -> Usage:
    """Priced as gemini-3.5-flash-lite on Fast: 0.002299 dollars (note 071's example)."""
    return Usage(
        role="agent.ava.resolve", calls=3, input_tokens=10_000, cached_input_tokens=8_000,
        output_tokens=500,
    )  # fmt: skip


def customer_usage(role: str = "customer.retail") -> Usage:
    """Priced as gemini-3.1-flash-lite on Fast: 0.000176 dollars."""
    return Usage(role=role, calls=2, input_tokens=400, output_tokens=40)


@dataclass
class Episode:
    department: str
    task_id: str
    arm: Arm
    usage: tuple[Usage, ...]


class Ctx:
    def __init__(self) -> None:
        self.workspace: Workspace = example_workspace("commerce-demo")
        self.envelopes: list[Envelope] = []
        self.episodes: list[Episode] = []
        self.runs: list[GatingRun] = []
        self.evidence: SealedEvidence | None = None
        self.spend: float | None = -1.0
        self.results: tuple[ContextResult, ...] = ()
        self.dumped: tuple[dict[str, object], ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the reference workspace with its price table")
def priced(ctx: Ctx) -> None:
    assert ctx.workspace.prices is not None


# --- B100.2: recorded evidence -----------------------------------------------------------------


@given("the sample run's gate decisions, recorded before note 100")
def recorded(ctx: Ctx) -> None:
    log = parse_jsonl(SAMPLE_RUN.read_text(encoding="utf-8"))
    assert isinstance(log, tuple)
    ctx.envelopes = [e for e in log if isinstance(e.payload, GateDecided)]
    assert ctx.envelopes


@when("they are loaded and their hashes recomputed")
def recompute() -> None:
    """Loading is the given's; the hash is recomputed in the then."""


@then("every hash is unchanged")
def unchanged(ctx: Ctx) -> None:
    for envelope in ctx.envelopes:
        assert computed_hash(envelope) == envelope.hash


@then("no arm summary in them holds a spend")
def no_spend(ctx: Ctx) -> None:
    for envelope in ctx.envelopes:
        assert "spend_usd" not in envelope.payload.model_dump_json()


# --- B100.2 and B100.5: spend per episode and per arm ------------------------------------------


@given("two sealed episodes per arm on retail, each with the agent's and the customer's usage")
def retail_episodes(ctx: Ctx) -> None:
    ctx.episodes = [
        Episode("retail", task, arm, (resolve_usage(), customer_usage()))
        for arm in ("candidate", "incumbent")
        for task in ("1", "2")
    ]


@given(
    parsers.parse(
        "one more candidate episode on telecom, whose customer simulator the "
        '"{profile}" profile routes to a model with no price'
    )
)
def unpriced_customer(ctx: Ctx, profile: str) -> None:
    models = ctx.workspace.models
    table = {
        **models.profiles[profile],
        "customer.telecom": Route(backend="vertex_eu", model="unpriced-model"),
    }
    ctx.workspace = ctx.workspace.model_copy(
        update={
            "models": ModelsManifest.model_validate(
                {**models.model_dump(), "profiles": {**models.profiles, profile: table}}
            )
        }
    )
    ctx.episodes.append(
        Episode("telecom", "3", "candidate", (resolve_usage(), customer_usage("customer.telecom")))
    )


@when(parsers.parse('their spend is priced on the "{profile}" profile and the arms are summarised'))
def summarised(ctx: Ctx, profile: str) -> None:
    ctx.runs = [
        GatingRun(
            department=e.department,
            task_id=e.task_id,
            arm=e.arm,
            outcome="pass",
            spend_usd=priced_usd(ctx.workspace, profile, e.usage),
        )
        for e in ctx.episodes
    ]
    ctx.evidence = sealed_evidence(ctx.runs, POLICY, None)


@then("the telecom episode's spend is none")
def telecom_none(ctx: Ctx) -> None:
    (telecom,) = [r for r in ctx.runs if r.department == "telecom"]
    assert telecom.spend_usd is None
    assert all(r.spend_usd is not None for r in ctx.runs if r.department == "retail")


@then("the candidate arm's spend is none")
def candidate_none(ctx: Ctx) -> None:
    assert ctx.evidence is not None
    assert ctx.evidence.pooled.candidate.spend_usd is None


@then(parsers.parse("the incumbent arm's spend is {dollars:g} dollars"))
def incumbent_spend(ctx: Ctx, dollars: float) -> None:
    assert ctx.evidence is not None
    assert ctx.evidence.pooled.incumbent.spend_usd == pytest.approx(dollars, abs=1e-9)


@when(parsers.parse('an episode that used no model is priced on the "{profile}" profile'))
def no_model(ctx: Ctx, profile: str) -> None:
    ctx.spend = priced_usd(ctx.workspace, profile, ())


@then("its spend is none")
def spend_none(ctx: Ctx) -> None:
    assert ctx.spend is None


@then(parsers.parse("every episode's spend is {dollars:g} dollars"))
def every_episode(ctx: Ctx, dollars: float) -> None:
    assert ctx.runs
    for run in ctx.runs:
        assert run.spend_usd == pytest.approx(dollars, abs=1e-9)


@then(parsers.parse("each arm's spend is {dollars:g} dollars"))
def each_arm(ctx: Ctx, dollars: float) -> None:
    assert ctx.evidence is not None
    for arm in (ctx.evidence.pooled.candidate, ctx.evidence.pooled.incumbent):
        assert arm.spend_usd == pytest.approx(dollars, abs=1e-9)


@then("the pooled evidence names each arm's spend and no task id")
def names_spend(ctx: Ctx) -> None:
    assert ctx.evidence is not None
    dumped = ctx.evidence.model_dump(mode="json")
    assert "spend_usd" in dumped["pooled"]["candidate"]
    assert "spend_usd" in dumped["pooled"]["incumbent"]
    assert "task_id" not in ctx.evidence.model_dump_json()


# --- B100.2: learners' results -------------------------------------------------------------------


@given("a context round's result without usage and one with the reflection model's usage")
def results(ctx: Ctx) -> None:
    plain = ContextResult(
        candidates=(ProposedContext(instructions={"resolve": "Help."}, parents=()),),
        best=0,
        episodes=0,
    )
    used = Usage(role="reflect.gepa", calls=2, input_tokens=900, output_tokens=80)
    ctx.results = (plain, plain.model_copy(update={"usage": (used,)}))


@when("both are dumped")
def dumped(ctx: Ctx) -> None:
    ctx.dumped = tuple(r.model_dump(mode="json") for r in ctx.results)


@then(parsers.parse('the first holds no usage and the second holds it under "{role}"'))
def usage_dumped(ctx: Ctx, role: str) -> None:
    first, second = ctx.dumped
    assert "usage" not in first
    assert [u["role"] for u in second["usage"]] == [role]  # type: ignore[union-attr]
    assert ContextResult.model_validate(second) == ctx.results[1]


# --- Laws ----------------------------------------------------------------------------------------

spends = st.lists(st.one_of(st.none(), st.floats(0, 5, allow_nan=False)), min_size=1, max_size=8)


@given_(spends, spends)
def test_b100_2_an_arms_spend_is_its_runs_sum_or_none(
    candidate: list[float | None], incumbent: list[float | None]
) -> None:
    arms: tuple[tuple[Arm, list[float | None]], ...] = (
        ("candidate", candidate),
        ("incumbent", incumbent),
    )
    runs = [
        GatingRun(department="retail", task_id=str(i), arm=arm, outcome="pass", spend_usd=spend)
        for arm, found in arms
        for i, spend in enumerate(found)
    ]
    summary = summarise(runs, score="pass_rate", repeats=1, confidence=0.95)
    for arm, found in ((summary.candidate, candidate), (summary.incumbent, incumbent)):
        if any(s is None for s in found):
            assert arm.spend_usd is None
        else:
            assert arm.spend_usd == pytest.approx(sum(s for s in found if s is not None), abs=1e-5)


counts = st.integers(0, 2_000_000)
calls = st.lists(st.tuples(counts, counts, counts, st.booleans()), max_size=12)


def report(prompt: int, cached: int, completion: int, as_object: bool) -> object:
    """A call's usage as DSPy's history keeps it (a dict) or as LiteLLM answers it (attributes)."""
    if as_object:
        details = SimpleNamespace(cached_tokens=cached)
        return SimpleNamespace(
            prompt_tokens=prompt, completion_tokens=completion, prompt_tokens_details=details
        )
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "prompt_tokens_details": {"cached_tokens": cached},
    }


@given_(calls)
def test_b100_3_a_learners_usage_sums_every_call_it_reports(
    found: list[tuple[int, int, int, bool]],
) -> None:
    usage = reported_usage("reflect.gepa", [report(*call) for call in found])
    if not found:
        assert usage is None
        return
    assert usage is not None
    assert usage.role == "reflect.gepa"
    assert usage.calls == len(found)
    assert usage.input_tokens == sum(p for p, _, _, _ in found)
    assert usage.cached_input_tokens == sum(c for _, c, _, _ in found)
    assert usage.output_tokens == sum(o for _, _, o, _ in found)


def test_b100_3_a_call_without_usage_counts_as_a_call_without_tokens() -> None:
    usage = reported_usage("design.envsearch", [None, {}, {"prompt_tokens": 7}])
    assert usage == Usage(role="design.envsearch", calls=3, input_tokens=7, output_tokens=0)


def test_b100_3_usage_is_summed_per_role_in_first_seen_order() -> None:
    a = Usage(role="reflect.gepa", calls=1, input_tokens=10, output_tokens=1)
    b = Usage(role="design.envsearch", calls=2, input_tokens=20, output_tokens=2)
    assert summed_usage([a, b, a]) == (
        Usage(role="reflect.gepa", calls=2, input_tokens=20, output_tokens=2),
        b,
    )
    assert summed_usage([]) == ()


@given_(st.integers(1, 6), st.integers(1, 6), st.one_of(st.none(), st.integers(1, 50)))
def test_b100_1_a_measurements_seeds_are_never_the_gates(
    sealed: int, repeats: int, sample: int | None
) -> None:
    for measure in (None, MeasureSettings(sample=sample, repeats=repeats)):
        policy = GatePolicy.model_validate(
            {
                "version": 0,
                "sealed": {"repeats": sealed},
                **({"measure": measure.model_dump()} if measure else {}),
            }
        )
        gate, measured = sealed_seeds(policy, "gate"), sealed_seeds(policy, "measure")
        assert not set(gate) & set(measured)
        assert len(gate) == sealed == sealed_size(policy, "gate").repeats
        assert len(measured) == sealed_size(policy, "measure").repeats
        assert sealed_size(policy, "measure").repeats == (repeats if measure else sealed)
