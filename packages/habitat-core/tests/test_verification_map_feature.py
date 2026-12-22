"""Step definitions for features/verification_map.feature (design note 145 §3, B145.16 to
B145.21). Pure."""

from datetime import UTC, datetime

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import ToolCall, ToolResult
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeSummary,
    GradeReport,
    Veto,
    archive_digest,
)
from habitat_core.events import Actor, EpisodeGraded, EvaluationScored, append
from habitat_core.lab_types import LocatedTurn
from habitat_core.problems import Problem
from habitat_core.verification import (
    UnmappedDecisionError,
    changed_rows,
    exact_upper,
    graded_checks,
    learner_request,
    policy_problems,
    verification_map,
)
from habitat_core.verification_types import (
    ChangedRow,
    DecisionFailed,
    DecisionMade,
    EpisodeFlags,
    GradedEpisodeChecks,
    Recommendation,
    VerificationMap,
    VerificationPolicy,
    VerificationRow,
)

from .episode_scripts import Script

scenarios("verification_map.feature")

KIND_OF = {"update_address": "reversible_write", "refund": "irreversible_write"}


class Ctx:
    def __init__(self) -> None:
        self.policy: dict[str, object] = {
            "version": 0,
            "risk_classes": {"reversible": {"tolerance": 0.1}, "irreversible": {"tolerance": 0.02}},
            "departments": {
                "finance": {
                    "tools": {
                        "update_address": {"kind": "reversible_write", "risk": "reversible"},
                        "refund": {"kind": "irreversible_write", "risk": "irreversible"},
                    },
                    "hand_over": "reversible",
                    "final_reply": "reversible",
                }
            },
        }
        self.episodes: list[GradedEpisodeChecks] = []
        self.map: VerificationMap | None = None
        self.refused: str | None = None
        self.tools: dict[str, tuple[str, ...]] = {}
        self.problems: tuple[Problem, ...] = ()
        self.maps: list[VerificationMap] = []
        self.changed: tuple[ChangedRow, ...] = ()
        self.answers: list[object] = []

    def verification_policy(self) -> VerificationPolicy:
        return VerificationPolicy.model_validate(self.policy)

    def finance(self) -> dict[str, object]:
        departments = self.policy["departments"]
        assert isinstance(departments, dict)
        found = departments["finance"]  # pyright: ignore[reportUnknownVariableType]
        assert isinstance(found, dict)
        return found  # pyright: ignore[reportUnknownVariableType]


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def episode(
    n: int,
    tool: str,
    *,
    passed: bool = True,
    failure: DecisionFailed | None = None,
    flags: EpisodeFlags | None = None,
    made: bool = True,
) -> GradedEpisodeChecks:
    kind = KIND_OF.get(tool, "reversible_write")
    decisions = [DecisionMade(kind=kind, tool=tool, action=1)] if made else []  # pyright: ignore[reportArgumentType]
    decisions.append(DecisionMade(kind="final_reply", action=2))
    return GradedEpisodeChecks(
        episode_id=f"ep-{n:04d}",
        department="finance",
        agent="ana",
        passed=passed,
        decisions=tuple(decisions),
        failure=failure,
        flags=flags or EpisodeFlags(programmatic="quiet"),
    )


def row(ctx: Ctx, tool: str | None, kind: str | None = None) -> VerificationRow:
    assert ctx.map is not None
    found = [
        r
        for r in ctx.map.rows
        if r.department == "finance" and r.tool == tool and (kind is None or r.kind == kind)
    ]
    assert len(found) == 1, ctx.map.rows
    return found[0]


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a policy whose "{risk}" class tolerates {percent:d}% of decisions'))
def a_policy(ctx: Ctx, risk: str, percent: int) -> None:
    classes = ctx.policy["risk_classes"]
    assert isinstance(classes, dict)
    classes[risk] = {"tolerance": percent / 100}


@given(
    parsers.parse(
        'a policy whose "{risk}" class tolerates {percent:d}% of decisions and that asks for '
        "{minimum:d} decisions at least"
    )
)
def a_policy_with_minimum(ctx: Ctx, risk: str, percent: int, minimum: int) -> None:
    a_policy(ctx, risk, percent)
    ctx.policy["minimum_decisions"] = minimum


@given(
    parsers.parse(
        '{count:d} graded episodes of "finance" that each made one "{tool}" write and passed'
    )
)
def passed_episodes(ctx: Ctx, count: int, tool: str) -> None:
    ctx.episodes = [episode(n, tool) for n in range(count)]


@given(
    parsers.parse(
        '{count:d} graded episodes of "finance" that each made one "{tool}" write, {wrong:d} '
        "of them wrong and flagged by nothing"
    )
)
def wrong_episodes(ctx: Ctx, count: int, tool: str, wrong: int) -> None:
    kind = KIND_OF[tool]
    ctx.episodes = [
        episode(
            n,
            tool,
            passed=n >= wrong,
            failure=None if n >= wrong else DecisionFailed(kind=kind, tool=tool, action=1),  # pyright: ignore[reportArgumentType]
        )
        for n in range(count)
    ]


@given(
    parsers.parse(
        '{count:d} graded episodes of "finance" that each made one "{tool}" write, {missing:d} '
        "of them missing it"
    )
)
def missing_episodes(ctx: Ctx, count: int, tool: str, missing: int) -> None:
    kind = KIND_OF[tool]
    ctx.episodes = [
        episode(
            n,
            tool,
            passed=n >= missing,
            made=n >= missing,
            failure=None if n >= missing else DecisionFailed(kind=kind, tool=tool, missing=True),  # pyright: ignore[reportArgumentType]
            flags=EpisodeFlags(programmatic="quiet", judge="quiet"),
        )
        for n in range(count)
    ]


@given(
    parsers.parse(
        "the programmatic check flagged {programmatic:d} of those failures and the judge "
        "flagged {judge}"
    )
)
def flagged(ctx: Ctx, programmatic: int, judge: str) -> None:
    failed = [e for e in ctx.episodes if not e.passed]
    judged = {"all of them": len(failed), "none of them": 0}[judge]
    ctx.episodes = [
        e.model_copy(
            update={
                "flags": EpisodeFlags(
                    programmatic="flagged" if i < programmatic else "quiet",
                    premature=i < programmatic,
                    judge="flagged" if i < judged else "quiet",
                )
            }
        )
        if not e.passed
        else e
        for i, e in enumerate(ctx.episodes)
    ]


@given("no episode holds a judge's score")
def no_judge(ctx: Ctx) -> None:
    ctx.episodes = [
        e.model_copy(update={"flags": e.flags.model_copy(update={"judge": "not_measured"})})
        for e in ctx.episodes
    ]


@given(
    parsers.parse(
        'a failed episode of "finance" whose "{tool}" write is wrong and whose verifier vetoed '
        '"{vetoed}"'
    )
)
def vetoed_episode(ctx: Ctx, tool: str, vetoed: str) -> None:
    ctx.episodes.append(
        episode(
            len(ctx.episodes),
            tool,
            passed=False,
            failure=DecisionFailed(kind="reversible_write", tool=tool, action=1),
            flags=EpisodeFlags(programmatic="flagged", programmatic_tools=(vetoed,)),
        )
    )


@given(
    parsers.parse(
        'a failed episode of "finance" whose "{tool}" write is wrong and whose judge scored it '
        "below its threshold"
    )
)
def judged_episode(ctx: Ctx, tool: str) -> None:
    ctx.episodes.append(
        episode(
            len(ctx.episodes),
            tool,
            passed=False,
            failure=DecisionFailed(kind="reversible_write", tool=tool, action=1),
            flags=EpisodeFlags(programmatic="quiet", judge="flagged"),
        )
    )


@given(
    parsers.parse(
        'a failed episode of "finance" that never made its "{tool}" write and that the harness '
        "ended early"
    )
)
def premature_episode(ctx: Ctx, tool: str) -> None:
    ctx.episodes.append(
        episode(
            len(ctx.episodes),
            tool,
            passed=False,
            made=False,
            failure=DecisionFailed(kind="reversible_write", tool=tool, missing=True),
            flags=EpisodeFlags(programmatic="flagged", premature=True),
        )
    )


@given('a failed episode of "finance" whose failure the grader could not locate')
def unlocated_episode(ctx: Ctx) -> None:
    ctx.episodes.append(
        GradedEpisodeChecks(
            episode_id="ep-unlocated", department="finance", agent="ana", passed=False
        )
    )


@given(parsers.parse('a graded episode of "finance" that made one "{tool}" write and passed'))
def unmapped_episode(ctx: Ctx, tool: str) -> None:
    ctx.episodes.append(episode(len(ctx.episodes), tool))


@given(parsers.parse('a department "finance" whose tools are "{first}" and "{second}"'))
def two_tools(ctx: Ctx, first: str, second: str) -> None:
    ctx.tools = {"finance": (first, second)}
    tools = ctx.finance()["tools"]
    assert isinstance(tools, dict)
    tools.pop("refund", None)  # pyright: ignore[reportUnknownMemberType]


@given(parsers.parse('a department "finance" whose tools are "{tool}"'))
def one_tool(ctx: Ctx, tool: str) -> None:
    ctx.tools = {"finance": (tool,)}
    tools = ctx.finance()["tools"]
    assert isinstance(tools, dict)
    tools.pop("refund", None)  # pyright: ignore[reportUnknownMemberType]


@given(parsers.parse('its "{tool}" tool is mapped to the risk class "{risk}"'))
def mapped_to(ctx: Ctx, tool: str, risk: str) -> None:
    tools = ctx.finance()["tools"]
    assert isinstance(tools, dict)
    tools[tool] = {"kind": "reversible_write", "risk": risk}


def made_map(rows: dict[str, Recommendation]) -> VerificationMap:
    return VerificationMap(
        run="r",
        confidence=0.95,
        episodes=1,
        policy_digest="p",
        episodes_digest="e",
        rows=tuple(
            VerificationRow(
                department="finance",
                kind=KIND_OF[tool],  # pyright: ignore[reportArgumentType]
                tool=tool,
                risk="reversible",
                tolerance=0.1,
                decisions=1,
                failures=0,
                recommendation=recommendation,
            )
            for tool, recommendation in sorted(rows.items())
        ),
    )


@given(
    parsers.parse(
        'a map whose "finance" "{first}" row recommends "{a}" and whose "{second}" row '
        'recommends "{b}"'
    )
)
def earlier_map(ctx: Ctx, first: str, a: str, second: str, b: str) -> None:
    ctx.maps.append(made_map({first: a, second: b}))  # pyright: ignore[reportArgumentType]


@given(
    parsers.parse(
        'a later map whose "{first}" row recommends "{a}" and whose "{second}" row recommends "{b}"'
    )
)
def later_map(ctx: Ctx, first: str, a: str, second: str, b: str) -> None:
    ctx.maps.append(made_map({first: a, second: b}))  # pyright: ignore[reportArgumentType]


# --- When ----------------------------------------------------------------------------------


@when(parsers.parse("the map is drawn at confidence {confidence:f}"))
def draw(ctx: Ctx, confidence: float) -> None:
    try:
        ctx.map = verification_map(
            ctx.episodes, ctx.verification_policy(), run="run-1", confidence=confidence
        )
    except UnmappedDecisionError as error:
        ctx.refused = str(error)


@when("their changed rows are taken")
def take_changed(ctx: Ctx) -> None:
    ctx.changed = changed_rows(ctx.maps[0], ctx.maps[1])


@when("the policy is checked against the tools")
def check_policy(ctx: Ctx) -> None:
    ctx.problems = policy_problems(ctx.verification_policy(), ctx.tools)


@when("an optimiser asks for the verification map or the verification policy")
def optimiser_asks(ctx: Ctx) -> None:
    ctx.answers = [
        learner_request(requester, what)
        for requester in ("learner", "designer", "coding_agent")
        for what in ("map", "policy")
    ]


# --- Then ----------------------------------------------------------------------------------


@then(
    parsers.parse(
        'the row of "finance" and "{tool}" has {decisions:d} decisions and {failures:d} failures'
    )
)
def counts(ctx: Ctx, tool: str, decisions: int, failures: int) -> None:
    found = row(ctx, tool)
    assert (found.decisions, found.failures) == (decisions, failures)


@then(parsers.parse('its recommendation is "{recommendation}"'))
def recommended(ctx: Ctx, recommendation: str) -> None:
    assert ctx.map is not None
    writes = [r for r in ctx.map.rows if r.kind != "final_reply"]
    assert len(writes) == 1
    assert writes[0].recommendation == recommendation


@then(parsers.parse('the row of "finance" and "{tool}" has its recommendation "{recommendation}"'))
def row_recommended(ctx: Ctx, tool: str, recommendation: str) -> None:
    assert row(ctx, tool).recommendation == recommendation


@then(
    parsers.parse(
        "its failure bound is the exact upper bound of {failures:d} in {decisions:d} at "
        "confidence {confidence:f}"
    )
)
def bound(ctx: Ctx, failures: int, decisions: int, confidence: float) -> None:
    found = row(ctx, "update_address")
    expected = exact_upper(failures, decisions, confidence)
    assert found.failure_upper == pytest.approx(expected)  # pyright: ignore[reportUnknownMemberType]
    # Clopper-Pearson's upper end at a two-sided 95%: 1 failure in 200 bounds at 2.75%.
    assert expected == pytest.approx(0.0275, abs=0.0005)  # pyright: ignore[reportUnknownMemberType]


@then(
    parsers.parse(
        'the row of "finance" and "{tool}" shows the programmatic check flagged {flagged:d} of '
        "{failures:d}"
    )
)
def programmatic_share(ctx: Ctx, tool: str, flagged: int, failures: int) -> None:
    tier = next(t for t in row(ctx, tool).tiers if t.tier == "programmatic")
    assert tier.measured
    assert (tier.flagged, tier.failures) == (flagged, failures)


@then("the row's judge tier is not measured and has no counts")
def judge_unmeasured(ctx: Ctx) -> None:
    tier = next(t for t in row(ctx, "update_address").tiers if t.tier == "judge")
    assert not tier.measured
    assert (tier.flagged, tier.failures, tier.missed_upper) == (None, None, None)
    dumped = tier.model_dump(mode="json")
    assert dumped["flagged"] is None


@then(
    parsers.parse(
        'the row of "finance" and "{tool}" shows the judge flagged {flagged:d} of {failures:d}, '
        "and {episode:d} at the episode only"
    )
)
def judge_episode_only(ctx: Ctx, tool: str, flagged: int, failures: int, episode: int) -> None:
    tier = next(t for t in row(ctx, tool).tiers if t.tier == "judge")
    assert (tier.flagged, tier.failures, tier.unattributed) == (flagged, failures, episode)


@then(
    parsers.parse(
        'the final reply row of "finance" has {decisions:d} decisions and {failures:d} '
        "failures, {unlocated:d} of them unlocated"
    )
)
def final_reply(ctx: Ctx, decisions: int, failures: int, unlocated: int) -> None:
    found = row(ctx, None, "final_reply")
    assert (found.decisions, found.failures, found.unlocated) == (decisions, failures, unlocated)


@then(parsers.parse('the map is refused naming "{tool}"'))
def map_refused(ctx: Ctx, tool: str) -> None:
    assert ctx.map is None
    assert ctx.refused is not None
    assert tool in ctx.refused


@then(parsers.parse('only "{tool}" changed, from "{before}" to "{after}"'))
def only_changed(ctx: Ctx, tool: str, before: str, after: str) -> None:
    assert len(ctx.changed) == 1
    found = ctx.changed[0]
    assert found.tool == tool
    assert (found.before, found.after) == (before, after)


@then(parsers.parse('it is refused naming "{name}"'))
def policy_refused(ctx: Ctx, name: str) -> None:
    assert ctx.problems
    assert any(name in p.message for p in ctx.problems), ctx.problems


@then("it passes")
def policy_passes(ctx: Ctx) -> None:
    assert ctx.problems == ()


@then("every request is refused as the held-out outcomes are")
def all_refused(ctx: Ctx) -> None:
    assert len(ctx.answers) == 6
    for answer in ctx.answers:
        assert isinstance(answer, tuple)
        assert answer
        problem = answer[0]  # pyright: ignore[reportUnknownVariableType]
        assert isinstance(problem, Problem)
        assert problem.code == "verification_sealed"


@then("a person's request for them is answered")
def person_answered(ctx: Ctx) -> None:
    assert learner_request("person", "map") == ()
    assert learner_request("report", "policy") == ()


# --- From a run's record (graded_checks) ------------------------------------------------------

AT = datetime(2026, 11, 16, 22, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")


class Recorded:
    def __init__(self) -> None:
        self.script = Script()
        self.turn: LocatedTurn | None = None
        self.vetoes: tuple[Veto, ...] = ()
        self.score: float | None = None


@pytest.fixture
def recorded() -> Recorded:
    return Recorded()


def with_lookup(ctx: Ctx) -> None:
    tools = ctx.finance()["tools"]
    assert isinstance(tools, dict)
    tools["lookup"] = {"kind": "read", "risk": "reversible"}


@given(
    parsers.parse(
        'a recorded failed episode of "finance" whose agent looks up, writes "{tool}" and '
        "replies, and whose customer calls a tool of their own"
    )
)
def recorded_write(ctx: Ctx, recorded: Recorded, tool: str) -> None:
    with_lookup(ctx)
    recorded.script = (
        Script()
        .customer("Please change my address.")
        .call("lookup", {"id": "c1"}, "found")
        .call(tool, {"id": "c1", "address": "1 Elm Street"}, "done")
    )
    recorded.script.turns.append(
        ToolCall(id="u1", name="restart_device", arguments={}, side="customer")
    )
    recorded.script.turns.append(ToolResult(call_id="u1", content="ok"))
    recorded.script.reply("Done, anything else?")


@given(
    'a recorded failed episode of "finance" whose agent looks up and replies, ended by the '
    "loop guard"
)
def recorded_looped(ctx: Ctx, recorded: Recorded) -> None:
    with_lookup(ctx)
    recorded.script = (
        Script(termination="loop_guard")
        .customer("Please change my address.")
        .call("lookup", {"id": "c1"}, "found")
        .reply("Let me look again.")
    )


@given(parsers.parse('the grader located a wrong write at its "{tool}" call'))
def located_wrong(recorded: Recorded, tool: str) -> None:
    recorded.turn = LocatedTurn(kind="wrong_write", action=3, turn=4, tool=tool)


@given(parsers.parse('the grader located a missing "{tool}" write'))
def located_missing(recorded: Recorded, tool: str) -> None:
    recorded.turn = LocatedTurn(kind="missing_write", action=3, turn=5, tool=tool)


@given(
    parsers.parse(
        'the verifier vetoed "{tool}" and the completion judge scored the episode {score:f}'
    )
)
def vetoed_and_scored(recorded: Recorded, tool: str, score: float) -> None:
    recorded.vetoes = (Veto(tool=tool, reason="the address is not the customer's"),)
    recorded.score = score


@when(
    parsers.parse("the map is drawn from the run's log and archives at confidence {confidence:f}")
)
def draw_from_record(ctx: Ctx, recorded: Recorded, confidence: float) -> None:
    archive = EpisodeArchive(
        episode_id="ep-1",
        agent="ana",
        governed=True,
        record=recorded.script.record(),
        grade=GradeReport(
            outcome="fail", basis=("DB",), initial="d0", reported_final="d0", turn=recorded.turn
        ),
        summary=EpisodeSummary(
            agent="ana", harness="default", steps=4, tool_calls=2, vetoes=recorded.vetoes
        ),
    )
    digest = archive_digest(archive)
    log = append(
        (),
        run="run-1",
        at=AT,
        actor=SYSTEM,
        payload=EpisodeGraded(
            episode_id="ep-1",
            agent="ana",
            department="finance",
            task_id="1",
            outcome="fail",
            basis=("DB",),
            checks=(),
            reported=(),
            termination=recorded.script.termination,
            governed=True,
            trajectory=digest,
        ),
    )
    if recorded.score is not None:
        log = append(
            log,
            run="run-1",
            at=AT,
            actor=SYSTEM,
            payload=EvaluationScored(
                episode_id="ep-1",
                agent="ana",
                department="finance",
                task_id="1",
                rubric="completion",
                rubric_digest="sha256:r",
                judge="judge.completion",
                host="scripted",
                score=recorded.score,
            ),
        )
    policy = ctx.verification_policy()
    checks = graded_checks(log, {digest: archive}, policy)
    ctx.map = verification_map(checks, policy, run="run-1", confidence=confidence)


@then("no row names the customer's own tool")
def no_customer_tool(ctx: Ctx) -> None:
    assert ctx.map is not None
    assert all(r.tool != "restart_device" for r in ctx.map.rows)
