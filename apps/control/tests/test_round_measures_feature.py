"""Step definitions for features/round_measures.feature (design note 082). Offline: fake
services, scripted judges and learners; a Hypothesis property over the round's measures."""

from datetime import UTC, datetime

import yaml
from fastapi.testclient import TestClient
from habitat_core.events import Actor, CandidateEvaluated, EpisodeGraded, EpisodeReviewed
from habitat_core.gate import Evidence, GatePolicy, GatingRun, decide, validation_evidence
from habitat_core.learning import JobResult, SelectionLimits
from hypothesis import assume, settings
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.rounds import evaluations, gate_checks, selection_limits
from habitat_control.core.rounds import put_forward as select_forward
from habitat_control.shell.gate import reward_policy
from habitat_control.shell.jobs import Job, Ledger, create_jobs_app
from habitat_control.shell.runner import event_store, manifest, run_episode

# The shared steps register as fixtures in judge_steps' namespace; the star import brings
# them into this module.
from .fake_services import REGISTRY
from .judge_steps import *  # noqa: F403
from .judge_steps import BETTER, RUN, JudgeCtx, candidate_id

scenarios("round_measures.feature")

TOKEN = "round-token"
PERSON_NOTE = "Ask for the order id before looking it up."


def validation_of(ctx: JudgeCtx, candidate: str) -> CandidateEvaluated:
    return next(
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, CandidateEvaluated)
        and e.payload.candidate == candidate
        and e.payload.split == "validation"
    )


# --- B082.1: no people's notes on validation -------------------------------------------------


@given(
    parsers.parse(
        'people reviewed earlier episodes of "{agent}" on train task "{train}" and validation '
        'task "{validation}"'
    )
)
def reviewed_earlier(ctx: JudgeCtx, agent: str, train: str, validation: str) -> None:
    store = event_store(ctx.settings(), RUN)
    for task in (train, validation):
        if task != "1":
            run_episode(
                ctx.settings(), REGISTRY, department="retail", task_id=task, agent=agent, seed=0,
                run_id=RUN, client=ctx.fakes.client,
            )  # fmt: skip
    graded = [e.payload for e in store.read() if isinstance(e.payload, EpisodeGraded)]
    for found in graded:
        store.append(
            EpisodeReviewed(
                episode_id=found.episode_id, agent=agent, department="retail",
                task_id=found.task_id, verdict="rework", note=f"{PERSON_NOTE} ({found.task_id})",
            ),
            Actor(kind="human", id="jo"),
            datetime.now(UTC),
        )  # fmt: skip


@given(parsers.parse('a job API for agent "{agent}"'))
def job_api(ctx: JudgeCtx, agent: str) -> None:
    settings = ctx.settings()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, agent), token=TOKEN,
        reward=reward_policy(settings), ledger=Ledger(), client=ctx.fakes.client,
    )  # fmt: skip
    ctx.extra["client"] = TestClient(app)


@when(parsers.parse('the learner runs validation task "{validation}" and train task "{train}"'))
def learner_runs(ctx: JudgeCtx, validation: str, train: str) -> None:
    client: TestClient = ctx.extra["client"]
    for task in (validation, train):
        response = client.post(
            "/jobs/episodes",
            json={"department": "retail", "task_id": task},
            headers={"authorization": f"Bearer {TOKEN}"},
        )
        assert response.status_code == 200, response.text
        ctx.results.append(JobResult.model_validate(response.json()))


@then("the validation result carries no review")
def no_review(ctx: JudgeCtx) -> None:
    assert ctx.results[0].split == "validation"
    assert ctx.results[0].reviews == ()


@then(
    parsers.parse('the train result carries the review of task "{task}" with its note, marked real')
)
def train_review(ctx: JudgeCtx, task: str) -> None:
    found = ctx.results[1]
    assert found.split == "train"
    assert [(r.verdict, r.note, r.by) for r in found.reviews] == [
        ("rework", f"{PERSON_NOTE} ({task})", "human")
    ]


# --- B082.2 and B082.3: what is put forward --------------------------------------------------


@given(
    parsers.parse(
        'a learner whose candidate passes validation task "{task}" at three times the seed\'s '
        "tokens"
    )
)
def costly_candidate(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.behaviour = lambda resolve, d, t: ("pass" if resolve == BETTER else "fail", False)

    def usage(resolve: str, department: str, task_id: str) -> tuple[int, int, int]:
        return (270, 0, 30) if resolve == BETTER else (90, 0, 10)

    ctx.fakes.usage_behaviour = usage


@given(
    parsers.parse(
        'a learner whose candidate passes validation task "{task}" by handing off where the '
        "seed does not"
    )
)
def handing_off_candidate(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.behaviour = lambda resolve, d, t: (
        ("pass", True) if resolve == BETTER else ("fail", False)
    )


@given(parsers.parse('the candidate passes validation task "{task}" at the seed\'s tokens'))
def same_tokens(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.usage_behaviour = None


@given("the gate's policy checks unwarranted handoffs")
def unwarranted_policy(ctx: JudgeCtx) -> None:
    # gate.yaml version 1 (the M1 scorecard's) checks unwarranted handoffs; until it exists,
    # the round is given those limits directly.
    ctx.extra["limits"] = SelectionLimits(
        basis="per_resolved_task", tokens=0.25, seconds=0.25, unwarranted_handoffs=0.05
    )


@then("no candidate is put forward for the gate")
def nothing_forward(ctx: JudgeCtx) -> None:
    assert ctx.round is not None
    assert ctx.round.best is None


@then("the candidate is put forward for the gate")
def put_forward(ctx: JudgeCtx) -> None:
    assert ctx.round is not None
    assert ctx.round.best == candidate_id()


@then(parsers.parse('the round names "{measure}" and the gate\'s limit'))
def names_measure_limit(ctx: JudgeCtx, measure: str) -> None:
    assert ctx.round is not None
    text = "\n".join(ctx.round.selection)
    assert measure in text
    assert "+50%" in text
    assert "not put forward" in text


@then(parsers.parse('the round names "{measure}"'))
def names_measure(ctx: JudgeCtx, measure: str) -> None:
    assert ctx.round is not None
    text = "\n".join(ctx.round.selection)
    assert measure in text
    assert "not put forward" in text


@then("the candidate's validation evaluation has no unwarranted handoffs")
def no_unwarranted(ctx: JudgeCtx) -> None:
    found = validation_of(ctx, candidate_id())
    assert found.handoffs == 1.0
    assert found.unwarranted_handoffs is None


@then("the round says the unwarranted handoffs check was skipped because the warrant is unknown")
def skipped(ctx: JudgeCtx) -> None:
    assert ctx.round is not None
    text = "\n".join(ctx.round.selection)
    assert "unwarranted handoffs: skipped" in text
    assert "warrant" in text


# --- B082.9: the measures --------------------------------------------------------------------


@then(
    parsers.parse(
        "each validation evaluation carries input, cached and output tokens, seconds, closure, "
        "handoffs, completion {completion:g} and quality {quality:g}"
    )
)
def carries_measures(ctx: JudgeCtx, completion: float, quality: float) -> None:
    found = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, CandidateEvaluated) and e.payload.split == "validation"
    ]
    assert len(found) == 2
    for evaluated in found:
        assert (evaluated.input_tokens, evaluated.cached_input_tokens) == (90.0, 0.0)
        assert evaluated.output_tokens == 10.0
        assert evaluated.seconds is not None
        assert evaluated.seconds >= 0
        assert (evaluated.closure, evaluated.handoffs) == (1.0, 0.0)
        assert (evaluated.completion, evaluated.quality) == (completion, quality)
        assert evaluated.unjudged is None


JOBS = st.lists(
    st.builds(
        Job,
        context=st.just("sha256:c"),
        department=st.just("retail"),
        task_id=st.sampled_from(("1", "2", "3")),
        split=st.sampled_from(("train", "validation")),
        proxy=st.sampled_from((0.0, 1.0)),
        verified=st.sampled_from((0.0, 1.0)),
        tokens=st.integers(min_value=0, max_value=10_000),
        input_tokens=st.integers(min_value=0, max_value=10_000),
        cached_input_tokens=st.integers(min_value=0, max_value=10_000),
        output_tokens=st.integers(min_value=0, max_value=1_000),
        seconds=st.one_of(st.none(), st.floats(min_value=0, max_value=600)),
        closed=st.booleans(),
        handed_off=st.booleans(),
        handoff_warranted=st.one_of(st.none(), st.booleans()),
        completion=st.one_of(st.none(), st.floats(min_value=0, max_value=1)),
        quality=st.one_of(st.none(), st.floats(min_value=0, max_value=1)),
        judged=st.booleans(),
        environment=st.one_of(st.none(), st.just("sha256:v1")),
    ),
    min_size=1,
    max_size=12,
)


def _between(value: float | None, values: list[float]) -> bool:
    if value is None:
        return not values
    return min(values) - 1e-9 <= value <= max(values) + 1e-9


@then(
    "for any jobs, each evaluation's rates lie in [0, 1] and its means between the jobs' extremes"
)
def measures_property() -> None:
    @settings(max_examples=80, deadline=None)
    @hypothesis_given(JOBS)
    def law(jobs: list[Job]) -> None:
        for evaluated in evaluations(jobs, "ava", "r1"):
            mine = [j for j in jobs if j.split == evaluated.split]
            for rate in (evaluated.closure, evaluated.handoffs, evaluated.unwarranted_handoffs):
                assert rate is None or 0 <= rate <= 1
            assert _between(evaluated.input_tokens, [float(j.input_tokens) for j in mine])
            assert _between(evaluated.output_tokens, [float(j.output_tokens) for j in mine])
            scored = [j.completion for j in mine if j.completion is not None]
            assert _between(evaluated.completion, scored)
            assert sum(t.episodes for t in evaluated.tasks) == evaluated.episodes == len(mine)

    law()


# --- B082.10: per-variant task scores --------------------------------------------------------


@given(
    parsers.parse(
        'jobs of one context on train task "{task}" on the base and on variant "{variant}"'
    )
)
def variant_jobs(ctx: JudgeCtx, task: str, variant: str) -> None:
    ctx.extra["jobs"] = [
        Job(context="sha256:c", department="retail", task_id=task, split="train",
            proxy=1.0, verified=1.0),
        Job(context="sha256:c", department="retail", task_id=task, split="train",
            proxy=0.0, verified=0.0, environment=variant),
    ]  # fmt: skip


@when("the round's evaluations are built")
def build_evaluations(ctx: JudgeCtx) -> None:
    ctx.extra["evaluations"] = evaluations(ctx.extra["jobs"], "ava", "r1")


@then(
    parsers.parse(
        'the train evaluation has two task scores for task "{task}", one with the variant'
    )
)
def two_scores(ctx: JudgeCtx, task: str) -> None:
    (evaluated,) = ctx.extra["evaluations"]
    assert [(s.task_id, s.environment, s.proxy) for s in evaluated.tasks] == [
        (task, None, 1.0),
        (task, "sha256:v1", 0.0),
    ]


# --- B082.12: the judges' agreement with every round -----------------------------------------


@then(
    "the round reports the completion and the quality judge's agreement with real and with "
    "simulated people"
)
def round_calibration(ctx: JudgeCtx) -> None:
    assert ctx.round is not None
    assert ctx.round.calibration is not None
    assert [row.rubric for row in ctx.round.calibration.rows] == ["completion", "quality"]
    assert "completion judge: real 0 labels" in ctx.output
    assert "simulated 0 labels" in ctx.output


def test_b0828_environment_scored_reports_the_judges_means() -> None:
    """B082.8, control's side: a variant's evaluation carries the judges' mean completion and
    quality over its rollouts, beside its learnability."""
    from habitat_core.environment import EnvVariant, learnability, variant_id

    from habitat_control.core.environment import CheckEntry, JobEntry, scored

    variant = EnvVariant(department="retail", task_id="1", rules="# rules\n")
    found = variant_id(variant)
    jobs = [
        JobEntry(tag="designer", variant=found, task_id="1", outcome="pass", completion=1.0,
                 quality=0.5),
        JobEntry(tag="designer", variant=found, task_id="1", outcome="fail", completion=0.0),
    ]  # fmt: skip
    checks = [CheckEntry(tag="designer", variant=found, solvable=True)]
    event = scored(
        department="retail", round_id="r1", tag="designer", variant=variant, jobs=jobs,
        checks=checks, verdict="replay",
    )  # fmt: skip
    assert (event.completion, event.quality) == (0.5, 0.5)
    assert event.learnability == learnability(1, 2)


# --- B082.13 to B082.16: rounds select under the file's gate.yaml version (amended) -----------


@given("the workspace's gate.yaml is version 0")
def gate_version_0(ctx: JudgeCtx) -> None:
    path = ctx.root / "constitution" / "gate.yaml"
    path.write_text(yaml.safe_dump({"version": 0, "mode": "supervised"}), encoding="utf-8")


@given(
    parsers.parse(
        'a learner whose candidate and the seed both pass validation task "{task}", the '
        "candidate at three times the seed's tokens"
    )
)
def both_pass_costly(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.behaviour = lambda resolve, d, t: ("pass", False)

    def usage(resolve: str, department: str, task_id: str) -> tuple[int, int, int]:
        return (270, 0, 30) if resolve == BETTER else (90, 0, 10)

    ctx.fakes.usage_behaviour = usage


@given(
    parsers.parse(
        'a learner whose candidate passes validation task "{task}" by handing off where the '
        "seed passes without"
    )
)
def handing_off_both_pass(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.behaviour = lambda resolve, d, t: ("pass", resolve == BETTER)


@given("the grader says no task's gold calls for a handoff")
def no_gold_handoff(ctx: JudgeCtx) -> None:
    ctx.fakes.warranted = False


@given(
    parsers.parse(
        'a learner that evaluates the seed and one candidate on validation tasks "{first}" and '
        '"{second}"'
    )
)
def two_validation_tasks(ctx: JudgeCtx, first: str, second: str) -> None:
    ctx.extra["validation_tasks"] = (first, second)


@given(
    parsers.parse(
        'the seed passes only task "{task}" at {seed:d} tokens an episode and the candidate '
        "passes both at {candidate:d}"
    )
)
def cheaper_per_resolved(ctx: JudgeCtx, task: str, seed: int, candidate: int) -> None:
    ctx.fakes.behaviour = lambda resolve, d, t: (
        ("pass" if resolve == BETTER or t == task else "fail"),
        False,
    )

    def usage(resolve: str, department: str, task_id: str) -> tuple[int, int, int]:
        total = candidate if resolve == BETTER else seed
        return (total * 9 // 10, 0, total - total * 9 // 10)

    ctx.fakes.usage_behaviour = usage


@then(parsers.parse('the round names "{measure}" and the limit "{limit}"'))
def names_measure_and_limit(ctx: JudgeCtx, measure: str, limit: str) -> None:
    assert ctx.round is not None
    refused = [line for line in ctx.round.selection if measure in line and limit in line]
    assert refused, ctx.round.selection
    assert any("not put forward" in line and measure in line for line in ctx.round.selection), (
        ctx.round.selection
    )


@then(parsers.parse('the round\'s selection says "{text}"'))
def selection_says(ctx: JudgeCtx, text: str) -> None:
    assert ctx.round is not None
    assert any(text in line for line in ctx.round.selection), ctx.round.selection


@then(parsers.parse('the round\'s selection does not mention "{text}"'))
def selection_silent(ctx: JudgeCtx, text: str) -> None:
    assert ctx.round is not None
    assert not any(text in line for line in ctx.round.selection), ctx.round.selection


def described(limits: SelectionLimits) -> tuple[str, str, str]:
    """The round's checks as the feature names them."""
    basis = "per resolved task" if limits.basis == "per_resolved_task" else "per episode"
    tokens = "no tokens" if limits.tokens is None else f"tokens {basis} at +{limits.tokens:.0%}"
    seconds = (
        f"seconds per resolved task at +{limits.seconds:.0%}"
        if limits.basis == "per_resolved_task" and limits.seconds is not None
        else "no seconds"
    )
    if limits.unwarranted_handoffs is not None:
        handoffs = f"unwarranted handoffs at {limits.unwarranted_handoffs * 100:.0f} points"
    elif limits.handoffs is not None:
        handoffs = f"all handoffs at {limits.handoffs * 100:.0f} points"
    else:
        handoffs = "no handoffs"
    assert not (limits.handoffs is not None and limits.unwarranted_handoffs is not None)
    return tokens, seconds, handoffs


@when("the round's limits are read from gate.yaml version 0", target_fixture="limits")
def limits_v0() -> SelectionLimits:
    return selection_limits(GatePolicy(version=0))


@when(
    parsers.parse(
        'the round\'s limits are read from gate.yaml version 1 with cost basis "{basis}"'
    ),
    target_fixture="limits",
)
def limits_v1(basis: str) -> SelectionLimits:
    return selection_limits(GatePolicy.model_validate({"version": 1, "cost": {"basis": basis}}))


@then("they compare tokens per episode at +50% and all handoffs at 15 points")
def compares_v0(limits: SelectionLimits) -> None:
    assert described(limits) == (
        "tokens per episode at +50%",
        "no seconds",
        "all handoffs at 15 points",
    )


@then(parsers.parse("they compare {tokens}, {seconds} and {handoffs}"))
def compares(limits: SelectionLimits, tokens: str, seconds: str, handoffs: str) -> None:
    assert described(limits) == (tokens, seconds, handoffs)


# The property (B082.16): one episode as the round's ledger records it and as the gate's
# validation runs see it. Every episode is graded pass or fail and fully measured.

EPISODE = st.tuples(
    st.booleans(),  # passed
    st.integers(min_value=0, max_value=5_000),  # tokens
    st.floats(min_value=0.5, max_value=600, allow_nan=False),  # seconds
    st.booleans(),  # handed off
    st.booleans(),  # whether gold warrants a handoff
)
ARM = st.lists(EPISODE, min_size=1, max_size=8)
INCREASE = st.sampled_from((0.0, 0.1, 0.25, 0.5, 1.0))
POLICY = st.one_of(
    st.builds(
        lambda cost, handoff: GatePolicy.model_validate(
            {
                "version": 0,
                "cost": {"max_increase": cost},
                "guards": {"handoff_rate": {"max_increase": handoff}},
            }
        ),
        INCREASE,
        st.sampled_from((0.0, 0.05, 0.15)),
    ),
    st.builds(
        lambda basis, tokens, seconds, unwarranted, cost: GatePolicy.model_validate(
            {
                "version": 1,
                "cost": {
                    "basis": basis,
                    "max_increase": cost,
                    "tokens": None if tokens is None else {"max_increase": tokens},
                    "seconds": None if seconds is None else {"max_increase": seconds},
                },
                "guards": {
                    "unwarranted_handoffs": (
                        None if unwarranted is None else {"max_increase": unwarranted}
                    )
                },
            }
        ),
        st.sampled_from(("per_resolved_task", "per_episode")),
        st.one_of(st.none(), INCREASE),
        st.one_of(st.none(), INCREASE),
        st.one_of(st.none(), st.sampled_from((0.0, 0.05, 0.15))),
        INCREASE,
    ),
)
# The gate's rule and the round's measure for the same check.
MEASURES = {
    "cost": ("tokens per resolved task", "tokens per episode"),
    "time": ("seconds per resolved task",),
    "guard": ("unwarranted handoffs", "handoffs"),
}


def ledger(arm: str, episodes: list[tuple[bool, int, float, bool, bool]]) -> list[Job]:
    return [
        Job(
            context=arm,
            department="retail",
            task_id=f"t{i}",
            split="validation",
            proxy=1.0 if passed else 0.0,
            verified=1.0 if passed else 0.0,
            artefact=arm,
            tokens=tokens,
            input_tokens=tokens,
            seconds=seconds,
            handed_off=handed,
            handoff_warranted=warranted,
        )
        for i, (passed, tokens, seconds, handed, warranted) in enumerate(episodes)
    ]


def gating(arm: str, jobs: list[Job]) -> list[GatingRun]:
    return [
        GatingRun(
            department=j.department,
            task_id=j.task_id,
            arm=arm,  # type: ignore[arg-type]
            outcome="pass" if j.verified == 1.0 else "fail",
            handed_off=j.handed_off,
            tokens=j.tokens,
            input_tokens=j.input_tokens,
            seconds=j.seconds or 0.0,
            handoff_warranted=j.handoff_warranted,
        )
        for j in jobs
    ]


def near_seconds_limit(policy: GatePolicy, evidence: Evidence) -> bool:
    """A seconds ratio within a billionth of its limit: the round reads seconds as a mean, so
    its last binary digit can differ from the gate's sum (note 082, amended)."""
    summary = evidence.validation
    limit = policy.cost.seconds
    if summary is None or limit is None or policy.cost.basis != "per_resolved_task":
        return False
    c, i = summary.candidate.seconds_per_resolved, summary.incumbent.seconds_per_resolved
    if not c or not i:
        return False
    return abs(c / i - (1 + limit.max_increase)) < 1e-9


@then(
    "for any fully measured validation episodes and any gate policy, the round refuses on a "
    "measure exactly when the gate refuses on it"
)
def round_and_gate_agree() -> None:
    @settings(max_examples=300, deadline=None)
    @hypothesis_given(ARM, ARM, POLICY)
    def law(
        candidate: list[tuple[bool, int, float, bool, bool]],
        incumbent: list[tuple[bool, int, float, bool, bool]],
        policy: GatePolicy,
    ) -> None:
        jobs = [*ledger("sha256:cand", candidate), *ledger("sha256:live", incumbent)]
        evaluated = {e.candidate: e for e in evaluations(jobs, "ava", "r1")}
        limits = selection_limits(policy)
        checks = gate_checks(evaluated["sha256:cand"], evaluated["sha256:live"], limits)
        runs = [
            *gating("candidate", jobs[: len(candidate)]),
            *gating("incumbent", jobs[len(candidate) :]),
        ]
        evidence = Evidence(validation=validation_evidence(runs, policy), sealed=None)
        assume(not near_seconds_limit(policy, evidence))
        decision = decide(policy, evidence, (), "validation_only")
        gate_refuses = {
            r.rule
            for r in decision.reasons
            if r.rule in MEASURES and r.verdict in ("reject", "hold")
        }
        round_refuses = {
            rule
            for rule, names in MEASURES.items()
            for check in checks
            if check.verdict == "fail" and check.measure in names
        }
        assert round_refuses == gate_refuses, (checks, decision.reasons)
        selection = select_forward(
            tuple(evaluated.values()), active="sha256:live", best="sha256:cand", limits=limits
        )
        assert (selection.best == "sha256:cand") == (not gate_refuses), selection.lines

    law()
