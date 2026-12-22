"""Step definitions for features/search.feature (design note 027). Offline.

A scripted designer writes and revises numbered variants; a scripted evaluator stands in
for the job API, records every check and rollout, and passes each variant a fixed number of
times. TreeQuest runs for real.
"""

from dataclasses import dataclass, field

import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import Message, TaskRef, ToolSpec
from habitat_core.environment import EnvVariant, in_band, learnability, variant_id
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, GradeReport, Usage
from habitat_core.judging import JudgeScore
from habitat_core.learning import (
    ArmResult,
    EpisodeMeasures,
    JobResult,
    SearchBudget,
    SearchPolicy,
    SearchRequest,
    SearchResult,
    VariantVerdict,
)
from habitat_core.reward import Reward
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_envsearch.core.search import Decision, Node, RolloutDigest, Rollouts, digest, node
from habitat_envsearch.shell.ports import TaskView
from habitat_envsearch.shell.run import search

scenarios("search.feature")

TOOLS = (ToolSpec(name="cancel", description="Cancel.", parameters={}, kind="write"),)
CONTEXT = AgentContext(agent="ana", harness="habitat.dspy_react", instructions={"resolve": "Help."})


def rules(label: str) -> EnvVariant:
    return EnvVariant(
        department="shop", task_id="t1", rules=f"# {label}\nclass _Rules(Rules): pass\n"
    )


FIRST = rules("blocks every cancel")


@dataclass
class ScriptedDesigner:
    written: int = 0
    revised: int = 0
    silent: bool = False

    def write(self, task: TaskView, parent: Node | None) -> EnvVariant | str:
        if self.silent:
            return "the designer returned no tool call"
        self.written += 1
        return FIRST if self.written == 1 else rules(f"write {self.written}")

    def revise(self, task: TaskView, parent: Node) -> EnvVariant | str:
        if self.silent:
            return "the designer returned no tool call"
        self.revised += 1
        return rules(f"revision {self.revised} of {parent.id[7:15]}")

    def decide(self, task: TaskView, node: Node) -> Decision:
        return "accept" if in_band(node.rollouts.passes, node.rollouts.gradable) else "refine"

    def usage(self) -> tuple[Usage, ...]:
        """A scripted designer calls no model (design note 100)."""
        return ()


@dataclass
class ScriptedEvaluator:
    passes: dict[str, int] = field(default_factory=dict[str, int])
    unsolvable: set[str] = field(default_factory=set[str])
    base_passes: int = 4
    default_passes: int = 2
    checks: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    calls: list[tuple[str, str | None, int, int]] = field(
        default_factory=list[tuple[str, str | None, int, int]]
    )

    def check(self, variant: EnvVariant, tag: str) -> VariantVerdict:
        found = variant_id(variant)
        self.checks.append((tag, found))
        solvable = found not in self.unsolvable
        return VariantVerdict(solvable=solvable, outcome="pass" if solvable else "fail")

    def rollouts(
        self, task_id: str, variant: EnvVariant | None, k: int, tag: str, start: int = 0
    ) -> Rollouts:
        found = variant_id(variant) if variant else None
        self.calls.append((tag, found, start, k))
        passing = self.base_passes if found is None else self.passes.get(found, self.default_passes)
        return Rollouts(
            digests=tuple(
                RolloutDigest(
                    seed=seed, passed=index < passing, gradable=True, actions=("cancel",),
                    opening="Please cancel order o1.",
                )
                for index, seed in enumerate(range(start, start + k))
            )
        )  # fmt: skip


@dataclass
class Ctx:
    designer: ScriptedDesigner = field(default_factory=ScriptedDesigner)
    evaluator: ScriptedEvaluator = field(default_factory=ScriptedEvaluator)
    results: list[SearchResult] = field(default_factory=list[SearchResult])
    evaluators: list[ScriptedEvaluator] = field(default_factory=list[ScriptedEvaluator])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def request(
    arms: tuple[SearchPolicy, ...],
    rollouts: int,
    designs: int,
    seed: int = 0,
    nearest: bool = False,
) -> SearchRequest:
    return SearchRequest(
        nearest_outside_band=nearest,
        department="shop",
        round="r1",
        arms=arms,
        seed=seed,
        agent="ana",
        context=CONTEXT,
        tasks=("t1",),
        budget=SearchBudget(rollouts=rollouts, designs=designs, k=4),
        policy="Cancel pending orders.",
        tools=TOOLS,
        jobs_url="http://jobs.invalid",
    )


def run(
    ctx: Ctx,
    arms: tuple[SearchPolicy, ...],
    rollouts: int,
    designs: int,
    seed: int = 0,
    nearest: bool = False,
) -> None:
    ctx.results.append(
        search(request(arms, rollouts, designs, seed, nearest), ctx.designer, ctx.evaluator)
    )


def arm(ctx: Ctx, name: str) -> ArmResult:
    return next(a for a in ctx.results[-1].arms if a.arm == name)


# --- Background ------------------------------------------------------------------------------


@given(
    parsers.parse(
        'a department with train task "{task}" and a frozen agent that passes it {n:d} times in '
        "{k:d} on the base"
    )
)
def department(ctx: Ctx, task: str, n: int, k: int) -> None:
    ctx.evaluator.base_passes = n


@given(
    "a scripted designer whose first proposal blocks every cancel and whose revisions block "
    "every second cancel"
)
def scripted_designer(ctx: Ctx) -> None:
    """ScriptedDesigner: FIRST, then numbered writes and revisions."""


# --- Scenarios -------------------------------------------------------------------------------


@given("the grader finds the first proposal unsolvable")
def first_unsolvable(ctx: Ctx) -> None:
    ctx.evaluator.unsolvable.add(variant_id(FIRST))


@when(
    parsers.parse(
        "the designer arm searches with a budget of {rollouts:d} rollouts and {designs:d} "
        "designer calls"
    )
)
def designer_searches(ctx: Ctx, rollouts: int, designs: int) -> None:
    run(ctx, ("designer",), rollouts, designs)


@then("the first proposal scores 0 and is recorded as unsolvable")
def first_scores_zero(ctx: Ctx) -> None:
    proposals = arm(ctx, "designer").proposals
    assert variant_id(proposals[0].variant) == variant_id(FIRST)
    assert variant_id(FIRST) not in arm(ctx, "designer").curriculum
    assert ("designer", variant_id(FIRST)) in ctx.evaluator.checks


@then("no rollout ran on it")
def no_rollout_on_first(ctx: Ctx) -> None:
    assert all(found != variant_id(FIRST) for _, found, _, _ in ctx.evaluator.calls)


@when(
    parsers.parse(
        "each arm searches with a budget of {rollouts:d} rollouts and {designs:d} designer calls "
        "at {k:d} rollouts per evaluation"
    )
)
def each_arm(ctx: Ctx, rollouts: int, designs: int, k: int) -> None:
    run(ctx, ("designer", "abmcts", "bandit"), rollouts, designs)


@then(
    parsers.parse(
        "no arm ran more than {rollouts:d} rollouts or made more than {designs:d} designer calls"
    )
)
def within_budget(ctx: Ctx, rollouts: int, designs: int) -> None:
    for result in ctx.results[-1].arms:
        spent = sum(k for tag, found, _, k in ctx.evaluator.calls if tag == result.arm)
        assert spent <= rollouts, (result.arm, spent)
        assert result.designs <= designs, (result.arm, result.designs)


@when(parsers.parse("the designer and AB-MCTS arms search on seed {seed:d}"))
def designer_and_abmcts(ctx: Ctx, seed: int) -> None:
    run(ctx, ("designer", "abmcts"), 8, 4, seed)


@then("the baseline ran once")
def baseline_once(ctx: Ctx) -> None:
    assert [c for c in ctx.evaluator.calls if c[1] is None] == [("baseline", None, 0, 4)]


@then(parsers.parse("every evaluation used rollout seeds {first:d} to {last:d}"))
def same_seeds(ctx: Ctx, first: int, last: int) -> None:
    evaluations = [c for c in ctx.evaluator.calls if c[1] is not None]
    assert evaluations
    assert all((start, start + k - 1) == (first, last) for _, _, start, k in evaluations)


@given(parsers.parse("the designer and AB-MCTS arms searched on seed {seed:d}"))
def searched_before(ctx: Ctx, seed: int) -> None:
    """The bandit runs after them in the same round (When)."""


@when(
    parsers.parse("the bandit arm searches on seed {seed:d} with a budget of {rollouts:d} rollouts")
)
def bandit_searches(ctx: Ctx, seed: int, rollouts: int) -> None:
    run(ctx, ("designer", "abmcts", "bandit"), rollouts, 4, seed)


@then("it made no designer call")
def no_designer_call(ctx: Ctx) -> None:
    assert arm(ctx, "bandit").designs == 0
    assert arm(ctx, "bandit").proposals == ()


@then("every variant it evaluated was produced by the other arms")
def from_other_arms(ctx: Ctx) -> None:
    produced = {
        variant_id(p.variant)
        for a in ctx.results[-1].arms
        if a.arm != "bandit"
        for p in a.proposals
    }
    pulled = {found for tag, found, _, _ in ctx.evaluator.calls if tag == "bandit"}
    assert pulled
    assert pulled <= produced


@given("the designer replies without a tool call")
def silent_designer(ctx: Ctx) -> None:
    ctx.designer.silent = True


@when(
    parsers.parse(
        "the AB-MCTS arm searches with a budget of {rollouts:d} rollouts and {designs:d} "
        "designer calls"
    )
)
def abmcts_searches(ctx: Ctx, rollouts: int, designs: int) -> None:
    run(ctx, ("abmcts",), rollouts, designs)


@then(parsers.parse("it made {designs:d} designer calls"))
def made_calls(ctx: Ctx, designs: int) -> None:
    assert arm(ctx, "abmcts").designs == designs


@then("no rollout ran")
def no_rollout(ctx: Ctx) -> None:
    assert all(c[1] is None for c in ctx.evaluator.calls)


@given(
    parsers.parse(
        "scripted rollouts that pass {first:d} of 4 on the first proposal and {second:d} of 4 on "
        "its revision"
    )
)
def scripted_passes(ctx: Ctx, first: int, second: int) -> None:
    ctx.evaluator.passes[variant_id(FIRST)] = first
    ctx.evaluator.default_passes = second


@when(
    parsers.parse(
        "the designer arm searches with a budget of {rollouts:d} rollouts and {designs:d} "
        "designer calls, asking for the nearest variant outside the band"
    )
)
def designer_searches_nearest(ctx: Ctx, rollouts: int, designs: int) -> None:
    run(ctx, ("designer",), rollouts, designs, nearest=True)


@then("the curriculum holds the usable variant nearest the band, said to lie outside it")
def nearest_kept(ctx: Ctx) -> None:
    result = arm(ctx, "designer")
    proposed = {variant_id(p.variant) for p in result.proposals}
    assert len(result.curriculum) == 1
    assert result.curriculum[0] in proposed
    assert result.outside_band
    assert "outside_band" in result.model_dump(mode="json")


@then("the curriculum is empty and not said to lie outside the band")
def none_kept(ctx: Ctx) -> None:
    result = arm(ctx, "designer")
    assert result.proposals
    assert result.curriculum == ()
    assert not result.outside_band
    assert "outside_band" not in result.model_dump(mode="json")


@then("the curriculum holds the revision only, not said to lie outside the band")
def revision_only_in_band(ctx: Ctx) -> None:
    revision_only(ctx)
    assert not arm(ctx, "designer").outside_band


@then("the curriculum holds the revision only")
def revision_only(ctx: Ctx) -> None:
    result = arm(ctx, "designer")
    revisions = [variant_id(p.variant) for p in result.proposals if p.operator == "revise"]
    assert revisions
    assert result.curriculum == (revisions[0],)


@when(parsers.parse("the AB-MCTS arm searches twice on seed {seed:d} with scripted rollouts"))
def abmcts_twice(ctx: Ctx, seed: int) -> None:
    for _ in range(2):
        ctx.designer = ScriptedDesigner()
        ctx.evaluator = ScriptedEvaluator()
        run(ctx, ("abmcts",), 24, 8, seed)


@then("both searches expanded the same tree")
def same_tree(ctx: Ctx) -> None:
    first, second = (
        [(variant_id(p.variant), p.parent, p.operator) for p in r.arms[0].proposals]
        for r in ctx.results
    )
    assert len(first) > 2
    assert first == second


# --- B082.8: the judges' scores reach the designer; the score stays learnability ------------


def judged_job(
    task_id: str, passed: bool, completion: float, quality: float, said: str
) -> JobResult:
    record = EpisodeRecord(
        session_id="s", task=TaskRef(id=task_id, department="shop", split="train"), pack="shop",
        domain="shop", seed=0, counterpart="simulator",
        transcript=(Message(role="customer", content="Please cancel order o1."),),
        calls=(), initial="d0", final="d1" if passed else "d0", termination="customer_stop",
    )  # fmt: skip
    grade = GradeReport(
        outcome="pass" if passed else "fail", basis=("DB",), initial="d0",
        reported_final=record.final,
    )  # fmt: skip
    archive = EpisodeArchive(
        episode_id=f"e-{task_id}", agent="ana", governed=False, record=record, grade=grade
    )
    return JobResult(
        episode_id=archive.episode_id, context="sha256:c", split="train",
        outcome=grade.outcome, reward=Reward(score=1.0 if passed else 0.0, reasons=()),
        handed_off=False, tokens=100, archive=archive,
        judges=(
            JudgeScore(rubric="completion", rubric_digest="sha256:d", judge="judge.completion",
                       host="scripted", score=completion, feedback=said),
            JudgeScore(rubric="quality", rubric_digest="sha256:d", judge="judge.quality",
                       host="scripted", score=quality),
        ),
        judge_host="scripted",
        measures=EpisodeMeasures(
            input_tokens=90, cached_input_tokens=0, output_tokens=10, seconds=12.0,
            termination="customer_stop", closed=True, handed_off=False,
        ),
    )  # fmt: skip


@dataclass
class JudgedEvaluator(ScriptedEvaluator):
    """Rollouts built from job results whose judges scored them, digested as the job API's are."""

    judged: dict[str, tuple[float, float, str]] = field(
        default_factory=dict[str, tuple[float, float, str]]
    )
    digested: dict[str, Rollouts] = field(default_factory=dict[str, Rollouts])

    def rollouts(
        self, task_id: str, variant: EnvVariant | None, k: int, tag: str, start: int = 0
    ) -> Rollouts:
        found = variant_id(variant) if variant else None
        if found is None or found not in self.judged:
            return super().rollouts(task_id, variant, k, tag, start)
        self.calls.append((tag, found, start, k))
        completion, quality, said = self.judged[found]
        passing = self.passes.get(found, self.default_passes)
        rollouts = Rollouts(
            digests=tuple(
                digest(judged_job(task_id, i < passing, completion, quality, said), seed, "replay")
                for i, seed in enumerate(range(start, start + k))
            )
        )
        self.digested[found] = rollouts
        return rollouts


@given(
    parsers.parse(
        'scripted rollouts whose jobs carry completion {completion:g} "{said}" and quality '
        "{quality:g} on the first proposal"
    )
)
def judged_rollouts(ctx: Ctx, completion: float, said: str, quality: float) -> None:
    ctx.evaluator = JudgedEvaluator(judged={variant_id(FIRST): (completion, quality, said)})


def first_rollouts(ctx: Ctx) -> Rollouts:
    assert isinstance(ctx.evaluator, JudgedEvaluator)
    return ctx.evaluator.digested[variant_id(FIRST)]


@then(
    parsers.parse(
        "every rollout digest of the first proposal carries completion {completion:g}, quality "
        "{quality:g} and the feedback"
    )
)
def digests_carry(ctx: Ctx, completion: float, quality: float) -> None:
    digests = first_rollouts(ctx).digests
    assert digests
    for found in digests:
        assert (found.completion, found.quality) == (completion, quality)
        assert found.feedback == "Renewal not confirmed."
        assert (found.tokens, found.seconds) == (100, 12.0)


@then("the designer's traces of the first proposal carry the judges' feedback")
def traces_carry(ctx: Ctx) -> None:
    from habitat_envsearch.core.search import judges_summary
    from habitat_envsearch.shell.designer import _traces  # pyright: ignore[reportPrivateUsage]
    from habitat_envsearch.shell.ports import TaskView

    rollouts = first_rollouts(ctx)
    task = TaskView(department="shop", task_id="t1", brief="Please cancel.", baseline=Rollouts())
    for trace in _traces(task, rollouts, FIRST, "first"):
        assert trace.failure_analysis is not None
        assert trace.failure_analysis.description == "Renewal not confirmed."
        assert "completion 0.5" in trace.failure_analysis.label
    assert "Renewal not confirmed." in judges_summary(rollouts)


@then("the first proposal's score is its learnability")
def score_is_learnability(ctx: Ctx) -> None:
    rollouts = first_rollouts(ctx)
    scored = node(FIRST, None, "write", 0).model_copy(
        update={"rollouts": rollouts, "verdict": VariantVerdict(solvable=True, outcome="pass")}
    )
    assert scored.score == learnability(rollouts.passes, rollouts.gradable)
    unjudged = Rollouts(
        digests=tuple(
            d.model_copy(update={"completion": None, "quality": None, "feedback": ""})
            for d in rollouts.digests
        )
    )
    assert scored.model_copy(update={"rollouts": unjudged}).score == scored.score
