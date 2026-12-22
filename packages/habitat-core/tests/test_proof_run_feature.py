"""Step definitions for features/proof_run.feature (design note 145, part 1)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.comparison import (
    ComparisonSpec,
    EpisodeMeasure,
    PinnedBaseline,
    Registration,
    ReportContext,
    RoleCost,
    calibrate,
    claims,
    cost_axis_lines,
    fold_comparison,
    load_comparison_spec,
    profile_problems,
    register,
    registration_digest,
    render_comparison,
)
from habitat_core.events import (
    Actor,
    CandidateFrozen,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonRegistered,
    ExperimentStarted,
    Log,
    Payload,
    append,
)
from habitat_core.lab_types import LabConfig, SpendTotal
from habitat_core.pools import DrawSpec, PoolDraw, PoolTask, draw
from habitat_core.problems import Problems
from habitat_core.study_types import ArmDecision, ComparisonPair
from habitat_core.utility import UtilityManifest

scenarios("proof_run.feature")

FILE = "experiments/proof.yaml"
PROFILE = "owned"
DECLARED = ("anthropic", "claude-code")


def spec_data() -> dict[str, Any]:
    """The proof run's shape: one agent, the prompt layer only."""
    return {
        "version": 0,
        "kind": "comparison",
        "profile": PROFILE,
        "agent": "kai",
        "department": "telecom",
        "baseline": "telecom",
        "held_out": {"pool": "telecom-full"},
        "budget": {"eur": 30.0, "evaluation_eur": 20.0, "reserve_eur": 2.0},
        "layers": {"prompt": {"eur": 6.0}},
    }


def priced(role: str, model: str = "hosted-small") -> RoleCost:
    return RoleCost(role=role, model=model, priced=True)


class Ctx:
    def __init__(self) -> None:
        self.data = spec_data()
        self.roles: tuple[RoleCost, ...] = ()
        self.refusal: Problems = ()
        self.checked = False

    def spec(self) -> ComparisonSpec:
        found = load_comparison_spec(self.data, FILE)
        assert isinstance(found, ComparisonSpec), found
        return found

    def check(self, roles: tuple[RoleCost, ...]) -> None:
        self.roles = roles
        self.refusal = profile_problems(
            self.spec(), FILE, profile=PROFILE, lab_runners=DECLARED, roles=roles
        )
        self.checked = True

    def plan(self) -> str:
        return "\n".join(cost_axis_lines(self.spec(), profile=PROFILE, roles=self.roles))


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B145.2: the lab runner ----------------------------------------------------------------


@given(parsers.parse('a comparison spec whose lab_runner is "{name}"'))
def names_lab_runner(ctx: Ctx, name: str) -> None:
    ctx.data["lab_runner"] = name


@when(
    parsers.parse('it is checked against a profile that declares the lab runners "{a}" and "{b}"')
)
def checked_on_declared(ctx: Ctx, a: str, b: str) -> None:
    assert (a, b) == DECLARED
    ctx.check((priced("agent.kai.resolve"), priced("customer.telecom")))


@then(parsers.parse('it is refused at "{path}" naming "{text}"'))
def refused_at(ctx: Ctx, path: str, text: str) -> None:
    assert ctx.checked
    found = [p for p in ctx.refusal if p.path == path]
    assert found, ctx.refusal
    assert all(p.code == "invalid_experiment" and p.file == FILE for p in found)
    assert any(text in p.message for p in found), found


@then(parsers.parse('the refusal names "{text}"'))
def refusal_names(ctx: Ctx, text: str) -> None:
    assert any(text in p.message for p in ctx.refusal), ctx.refusal


@then("it is accepted")
def accepted(ctx: Ctx) -> None:
    assert ctx.checked
    assert ctx.refusal == ()


@then("a comparison spec that names none of them dumps none of their fields")
def keeps_digest(ctx: Ctx) -> None:
    dumped = ctx.spec().model_dump(mode="json")
    assert not {"lab_runner", "cost_axis", "seeds"} & set(dumped), dumped
    named = {**ctx.data, "lab_runner": "claude-code", "seeds": [0, 1, 2]}
    named["cost_axis"] = "tokens_priced_as_hosted"
    found = load_comparison_spec(named, FILE)
    assert isinstance(found, ComparisonSpec), found
    again = found.model_dump(mode="json")
    assert again["lab_runner"] == "claude-code"
    assert again["cost_axis"] == "tokens_priced_as_hosted"
    assert again["seeds"] == [0, 1, 2]


# --- B145.1: the cost axis -----------------------------------------------------------------


@given("a comparison spec without a cost axis")
def no_axis(ctx: Ctx) -> None:
    assert "cost_axis" not in ctx.data


@given(parsers.parse('a comparison spec on the cost axis "{axis}"'))
def on_axis(ctx: Ctx, axis: str) -> None:
    ctx.data["cost_axis"] = axis


@given(parsers.parse('a comparison spec on the cost axis "{axis}" whose lab_runner is "{name}"'))
def on_axis_with_runner(ctx: Ctx, axis: str, name: str) -> None:
    ctx.data["cost_axis"] = axis
    ctx.data["lab_runner"] = name


@when(parsers.parse('it is checked against a profile whose agent model "{model}" carries no price'))
def checked_unpriced(ctx: Ctx, model: str) -> None:
    ctx.check(
        (
            RoleCost(role="agent.kai.resolve", model=model, priced=False),
            priced("customer.telecom"),
        )
    )


@when(
    parsers.parse(
        'it is checked against a profile whose agent model "{model}" is priced as the hosted '
        '"{hosted}"'
    )
)
def checked_equivalent(ctx: Ctx, model: str, hosted: str) -> None:
    ctx.check(
        (
            RoleCost(role="agent.kai.resolve", model=model, priced=False, hosted=hosted),
            RoleCost(role="agent.kai.triage", model=model, priced=False, hosted=hosted),
            priced("customer.telecom"),
        )
    )


@when("it is checked against a profile whose every model carries a price")
def checked_priced(ctx: Ctx) -> None:
    ctx.check((priced("agent.kai.resolve"), priced("customer.telecom"), priced("reflect.gepa")))


@when("it is checked against a profile whose lab runner is a harness without a price")
def checked_harness(ctx: Ctx) -> None:
    ctx.check(
        (
            RoleCost(
                role="agent.kai.resolve", model="local-9b", priced=False, hosted="hosted-small"
            ),
            RoleCost(role="reflect.gepa@claude-code", model="opus", priced=False, kind="harness"),
        )
    )


@when("it is checked against a profile whose lab runner is an API without a price")
def checked_api(ctx: Ctx) -> None:
    ctx.check(
        (
            RoleCost(
                role="agent.kai.resolve", model="local-9b", priced=False, hosted="hosted-small"
            ),
            RoleCost(role="reflect.gepa@anthropic", model="sonnet", priced=False, kind="api"),
        )
    )


@then(
    parsers.parse(
        'its plan says the budgets are in hosted-equivalent euros, "{model}" priced as '
        '"{hosted}", and that nothing is paid'
    )
)
def plan_says(ctx: Ctx, model: str, hosted: str) -> None:
    text = ctx.plan()
    assert "hosted-equivalent euros" in text, text
    assert f"{model} as {hosted}" in text, text
    assert "nothing is paid" in text, text
    # One model, named once, though two of the agent's roles run on it.
    assert text.count(f"{model} as {hosted}") == 1, text


@then("its plan has no cost axis line")
def plan_silent(ctx: Ctx) -> None:
    assert ctx.plan() == ""


@then("its plan says the lab runner's tokens are counted and not charged to a layer's euros")
def plan_says_runner(ctx: Ctx) -> None:
    text = ctx.plan()
    assert "claude-code (opus)" in text, text
    assert "counted in tokens" in text, text
    assert "never charged to a layer's euros" in text, text


# --- B145.4 and B145.5: the report ---------------------------------------------------------

RUN = "exp-proof-comparison-s0"
T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="comparison")
BASELINE = LabConfig(context="sha256:ctx0")
CANDIDATE = LabConfig(context="sha256:ctx1")
UTILITY = UtilityManifest.model_validate(
    {"version": 0, "h": {"eur": 4.0, "low": 2.0, "high": 8.0},
     "w": {"eur": 0.75, "low": 0.375, "high": 1.5}, "handoff_minutes": 8}
)  # fmt: skip
BLOCK, CAP = 5, 15
# Tasks whose gold makes a write, when a scenario's pairs say so: the first eight.
WRITES = 8


def registration() -> Registration:
    data = {**spec_data(), "statistics": {"block": BLOCK, "cap": CAP}}
    spec = load_comparison_spec(data, FILE)
    assert isinstance(spec, ComparisonSpec), spec
    listing = [PoolTask(id=f"t{i:02d}", case_type="all") for i in range(CAP)]
    drawn = draw("telecom-full", listing, DrawSpec(seed=7, size=CAP, block=BLOCK))
    assert isinstance(drawn, PoolDraw)
    found = register(
        spec, experiment="proof", seed=0, spec_digest="sha256:spec",
        baseline=PinnedBaseline(
            name="telecom", version=1, content_id="sha256:content",
            behaviour_id="sha256:behaviour", condition="sha256:condition", profile=PROFILE,
        ),
        start=BASELINE, lock="sha256:lock", draw=drawn, department="telecom",
        calibration=calibrate(
            block=BLOCK, cap=CAP, futility=0.1, candidates=1, discordance=0.28, worlds=300,
            seed=1,
        ),
        utility=UTILITY, condition={"sentinel_episodes": 8, "drift_tolerance": 0.03},
        options={},
    )  # fmt: skip
    assert isinstance(found, Registration), found
    return found


class Report:
    """A comparison's log built by hand, its claims computed by the comparison's own rule."""

    def __init__(self) -> None:
        self.registration = registration()
        self.log: Log = ()
        self.outcomes: list[tuple[bool, bool]] = []
        self.stop: ComparisonArmStopped | None = None
        self.candidate: LabConfig | None = CANDIDATE
        self.writes = False
        self.measured = False
        self.stopped = ""
        self.text = ""

    def add(self, *payloads: Payload) -> None:
        for payload in payloads:
            self.log = append(
                self.log, run=RUN, at=T0 + timedelta(seconds=len(self.log)), actor=SYSTEM,
                payload=payload,
            )  # fmt: skip

    def tasks(self) -> tuple[str, ...]:
        return tuple(t for block in self.registration.draw.blocks for t in block)

    def pairs(self) -> tuple[ComparisonPair, ...]:
        tasks = self.tasks()
        return tuple(
            ComparisonPair(
                layer="prompt", department="telecom", task_id=tasks[i],
                candidate_episode=f"cand-{tasks[i]}", candidate_passed=mine,
                condition_episode=f"base-{tasks[i]}", condition_passed=theirs,
                write_required=(i < WRITES) if self.writes else None,
            )
            for i, (mine, theirs) in enumerate(self.outcomes)
        )  # fmt: skip

    def measures(self) -> dict[str, EpisodeMeasure]:
        if not self.measured:
            return {}
        found: dict[str, EpisodeMeasure] = {}
        for pair in self.pairs():
            found[pair.candidate_episode] = EpisodeMeasure(seconds=30.0, tokens=6_000)
            found[pair.condition_episode] = EpisodeMeasure(seconds=40.0, tokens=9_000)
        return found

    def render(self) -> None:
        self.add(
            ExperimentStarted(experiment="proof", arm="comparison", seed=0, spec="s", overrides={}),
            ComparisonRegistered(
                experiment="proof", seed=0, registration=self.registration.model_dump(mode="json"),
                digest=registration_digest(self.registration),
            ),
            CandidateFrozen(layer="prompt", candidate=self.candidate, spend=SpendTotal()),
        )  # fmt: skip
        pairs = self.pairs()
        for number in range(0, len(pairs), BLOCK):
            self.add(
                ComparisonBlockPlayed(
                    block=number // BLOCK, pairs=pairs[number : number + BLOCK], spend=SpendTotal()
                )
            )
        if self.stop is not None:
            self.add(self.stop)
        self.add(claims(fold_comparison(self.log), utility=UTILITY))
        self.text = render_comparison(
            fold_comparison(self.log),
            ReportContext(run=RUN, profile=PROFILE, stopped=self.stopped, episodes=self.measures()),
        )

    def claim_section(self) -> str:
        body = self.text.split("## The claim\n", 1)[1]
        return body.split("\n## ", 1)[0]


@pytest.fixture
def report() -> Report:
    return Report()


def stopped(decision: ArmDecision, outcomes: list[tuple[bool, bool]]) -> ComparisonArmStopped:
    wins = sum(1 for mine, theirs in outcomes if mine and not theirs)
    losses = sum(1 for mine, theirs in outcomes if theirs and not mine)
    return ComparisonArmStopped(
        layer="prompt", block=len(outcomes) // BLOCK - 1, decision=decision,
        tasks=len(outcomes), wins=wins, losses=losses, p_better=0.5, futility=0.05,
    )  # fmt: skip


@given("a finished comparison whose prompt candidate stopped for futility")
def futile(report: Report) -> None:
    # Ten tasks: one win, three losses, the rest concordant.
    report.outcomes = [(True, False), *[(False, True)] * 3, *[(True, True)] * 6]
    report.stop = stopped("futile", report.outcomes)


@given("a finished comparison whose prompt candidate ended inconclusive at the cap")
def at_the_cap(report: Report) -> None:
    report.outcomes = [*[(True, False)] * 3, *[(False, True)] * 2, *[(False, False)] * 10]
    assert len(report.outcomes) == CAP
    report.stop = stopped("inconclusive", report.outcomes)


@given("a finished comparison whose prompt candidate graduated")
def graduated(report: Report) -> None:
    # Fifteen tasks: nine wins and no loss; the baseline passes four, the candidate thirteen.
    report.outcomes = [
        *[(True, False)] * 5, *[(True, True)] * 3, *[(True, False)] * 4, (True, True),
        *[(False, False)] * 2,
    ]  # fmt: skip
    assert len(report.outcomes) == CAP
    report.stop = stopped("graduated", report.outcomes)


@given("a finished comparison whose prompt layer proposed nothing")
def nothing_proposed(report: Report) -> None:
    report.candidate = None


@given("a finished comparison whose blocks ended before the rule stopped its candidate")
def ended_early(report: Report) -> None:
    report.outcomes = [(True, False), (False, True), *[(True, True)] * 3]
    report.stopped = "block 1 does not fit: the evaluation budget cannot hold it"


@given("its pairs say which tasks' gold makes a write")
def pairs_say(report: Report) -> None:
    report.writes = True


@given("its episodes' seconds and tokens are on record")
def measures_on_record(report: Report) -> None:
    report.measured = True


@when("its report is rendered")
def rendered(report: Report) -> None:
    report.render()


@then(parsers.parse('the report\'s first line starts with "{start}" and says "{text}"'))
def first_line(report: Report, start: str, text: str) -> None:
    lines = report.text.splitlines()
    assert lines[0].startswith(start + ":"), lines[0]
    assert text in lines[0], lines[0]
    assert "prompt" in lines[0], lines[0]
    # The run is still named, on the line after the ending.
    assert f"`{RUN}`" in lines[2], lines[:4]


@then("the claim's section gives both arms' pass rates on write-required tasks and on the others")
def split_rates(report: Report) -> None:
    section = report.claim_section()
    line = next(x for x in section.splitlines() if "write-required tasks" in x)
    # The first eight tasks write: the candidate passes all eight, the baseline three; of the
    # other seven the candidate passes five, the baseline one.
    assert "write-required tasks: candidate 8 of 8 (100.0%), baseline condition 3 of 8" in line
    assert "other tasks: candidate 5 of 7 (71.4%), baseline condition 1 of 7 (14.3%)" in line


@then("they add up to each arm's overall pass rate in the same section")
def split_adds_up(report: Report) -> None:
    section = report.claim_section()
    assert "candidate 13 of 15 (86.7%), baseline condition 4 of 15 (26.7%)" in section, section


@then("the claim's section says the write-required split is not known")
def split_unknown(report: Report) -> None:
    section = report.claim_section()
    line = next(x for x in section.splitlines() if "write-required" in x)
    assert "not known" in line, line
    assert " of " not in line, line


@then("the claim's section gives the estimate with its interval")
def estimate(report: Report) -> None:
    state = fold_comparison(report.log)
    assert state.claimed is not None
    (claim,) = state.claimed.claims
    assert claim.kind == "gain"
    assert claim.gain is not None
    assert claim.low is not None
    assert claim.high is not None
    section = report.claim_section()
    assert f"estimate {claim.gain:+.3f} [{claim.low:+.3f}, {claim.high:+.3f}]" in section, section
    assert "CLAIM: the layer's candidate resolves more cases" in section


@then("the claim's section gives each arm's seconds and tokens per resolved task")
def per_resolved(report: Report) -> None:
    section = report.claim_section()
    line = next(x for x in section.splitlines() if "per resolved task" in x)
    # Fifteen episodes an arm: 450 s and 90,000 tokens over 13 resolved; 600 s and 135,000
    # tokens over 4.
    assert "candidate 34.6 s and 6,923 tokens (13 resolved of 15)" in line, line
    assert "baseline condition 150.0 s and 33,750 tokens (4 resolved of 15)" in line, line


@then("the claim's section says how the run ended")
def how_it_ended(report: Report) -> None:
    section = report.claim_section()
    line = next(x for x in section.splitlines() if x.startswith("- Ended:"))
    assert "graduated after block 2, 15 held-out tasks" in line, line


@then("the claim's section says seconds and tokens per resolved task are not known")
def per_resolved_unknown(report: Report) -> None:
    section = report.claim_section()
    line = next(x for x in section.splitlines() if "per resolved task" in x)
    assert "not known" in line, line
    assert " s and " not in line, line
