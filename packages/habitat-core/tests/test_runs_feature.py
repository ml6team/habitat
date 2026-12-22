"""Step definitions for features/runs.feature (design note 055, amendment of 21 Oct 2026)."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.baseline import baseline_accounts
from habitat_core.cfrontier import load_cfrontier_spec, register
from habitat_core.events import (
    Actor,
    ComparisonArmStopped,
    DayStarted,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    EvaluationScored,
    Log,
    Payload,
    append,
)
from habitat_core.lab_report import lab_report
from habitat_core.runs import ConfigurationJudged, RunCard, judged_configurations, run_card
from habitat_core.scorecard import scorecard

from .lab_logs import finished_run, run_started
from .test_baseline_feature import adopt, content, opened
from .test_comparison_run import registered, start
from .test_configuration_frontier_feature import START, spec_data

scenarios("runs.feature")

T0 = datetime(2026, 10, 21, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")
SAMPLE = Path(__file__).resolve().parents[3] / "fixtures" / "sample-run" / "events.jsonl"


def add(log: Log, *payloads: Payload) -> Log:
    run = log[0].run if log else "run"
    for payload in payloads:
        log = append(
            log, run=run, at=T0 + timedelta(minutes=len(log)), actor=SYSTEM, payload=payload
        )
    return log


def graded(
    index: int, outcome: Literal["pass", "fail"], department: str = "retail"
) -> EpisodeGraded:
    return EpisodeGraded(
        episode_id=f"e{index}", agent="gus", department=department, task_id=str(index),
        outcome=outcome, basis=("db",), checks=(), reported=(), termination="agent_stop",
        governed=True, trajectory="sha256:" + str(index) * 64,
    )  # fmt: skip


def episodes(passes: int, fails: int) -> Log:
    log = add((), run_started("fast"))
    passing: list[Literal["pass", "fail"]] = ["pass"] * passes
    failing: list[Literal["pass", "fail"]] = ["fail"] * fails
    outcomes = passing + failing
    return add(log, *(graded(i, o) for i, o in enumerate(outcomes)))


def frontier_log() -> Log:
    found = load_cfrontier_spec(spec_data(["gus"], 2), "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    registration = register(
        found, experiment="cf", seed=0, spec_digest="sha256:" + "0" * 64,
        starts={"gus": START}, held_out={"gus": ("1", "2", "3")},
    )  # fmt: skip
    return add(add((), run_started("fast")), registration)


def day_log() -> Log:
    """A floor run opens a day: the sample run's own `DayStarted` (note 031)."""
    lines = SAMPLE.read_text().splitlines()
    day = next(json.loads(line)["payload"] for line in lines if '"DayStarted"' in line)
    return add(add((), run_started("fast")), DayStarted.model_validate(day))


def started(index: int, context: str, option: str) -> EpisodeStarted:
    return EpisodeStarted(
        agent="ava", department="retail", task_id=str(index), split="train", seed=0,
        episode_id=f"e{index}", context=context, harness="sha256:h", model="flash",
        model_option=option,
    )  # fmt: skip


def scored(index: int, rubric: str, score: float) -> EvaluationScored:
    return EvaluationScored(
        episode_id=f"e{index}", agent="ava", department="retail", task_id=str(index),
        rubric=rubric, rubric_digest="sha256:r", judge="judge", host="scripted", score=score,
    )  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.run = ""
        self.log: Log = ()
        self.baselines: Log = ()
        self.card: RunCard | None = None
        self.judged: tuple[ConfigurationJudged, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a run "{run}" whose log holds {events}'))
def a_run(ctx: Ctx, run: str, events: str) -> None:
    ctx.run = run
    if events == "episodes in telecom then retail":
        both = run_started("fast").model_copy(
            update={
                "departments": (
                    DepartmentRef(id="retail", name="Web shop", domain="retail"),
                    DepartmentRef(id="telecom", name="Mobile", domain="telecom"),
                )
            }
        )
        ctx.log = add(
            add((), both),
            graded(0, "pass", "telecom"),
            graded(1, "fail", "retail"),
            graded(2, "pass", "telecom"),
        )
    elif events == "a layer experiment's plan":
        ctx.log = finished_run()
    elif events == "a comparison's registration":
        ctx.log = start(registered())
    elif events == "a configuration frontier registration":
        ctx.log = frontier_log()
    elif events == "a day start":
        ctx.log = day_log()
    elif events == "graded episodes":
        ctx.log = episodes(1, 1)
    else:
        found = re.fullmatch(r"(\d+) graded episodes, (\d+) of them passed", events)
        assert found is not None, events
        count, passes = int(found[1]), int(found[2])
        ctx.log = episodes(passes, count - passes)


@given(parsers.parse('the baselines log holds version 1 of "{baseline}"'))
def baselines(ctx: Ctx, baseline: str) -> None:
    ctx.baselines = adopt(opened(), content(), baseline=baseline)


@given("a finished layer experiment's log")
def lab_run(ctx: Ctx) -> None:
    ctx.run, ctx.log = "exp-layers-test-layers-s0", finished_run()


@given("a comparison's log in which the prompt layer stopped")
def comparison_run(ctx: Ctx) -> None:
    stop = ComparisonArmStopped(
        layer="prompt", block=0, decision="graduated", tasks=5, wins=5, losses=0, p_better=0.98
    )
    ctx.run, ctx.log = "cmp-s0-prompt", add(start(registered()), stop)


@when("its card is projected")
def projected(ctx: Ctx) -> None:
    ctx.card = run_card(ctx.run, ctx.log, baseline_accounts(ctx.baselines))


def card(ctx: Ctx) -> RunCard:
    assert ctx.card is not None
    return ctx.card


@then(parsers.parse('its kind is "{kind}"'))
def kind_is(ctx: Ctx, kind: str) -> None:
    assert card(ctx).kind == kind, card(ctx)


@then(parsers.parse("it shows {count:d} episodes and {passes:d} passed"))
def shows_episodes(ctx: Ctx, count: int, passes: int) -> None:
    assert (card(ctx).episodes, card(ctx).passed) == (count, passes)


@then("its profile, start, last change and number of events are the log's")
def log_facts(ctx: Ctx) -> None:
    found = card(ctx)
    assert found.run == ctx.run
    assert found.profile == "fast"
    assert (found.started, found.last) == (ctx.log[0].at, ctx.log[-1].at)
    assert found.events == len(ctx.log)


@then("its arms are the report's baseline and final arms")
def lab_arms(ctx: Ctx) -> None:
    report = lab_report(ctx.log)
    assert report is not None
    assert report.baseline is not None
    assert report.final is not None
    arms = card(ctx).arms
    assert [a.label for a in arms] == ["baseline", "final"]
    assert [(a.episodes, a.passes) for a in arms] == [
        (report.baseline.episodes, report.baseline.passes),
        (report.final.episodes, report.final.passes),
    ]
    assert card(ctx).experiment == report.experiment
    assert card(ctx).seed == report.seed


@then("its spend and stop are the report's")
def lab_spend(ctx: Ctx) -> None:
    report = lab_report(ctx.log)
    assert report is not None
    assert card(ctx).spend_usd == report.spent.usd
    assert card(ctx).stop == report.stop_text


@then(parsers.parse('its baseline is version {version:d} of "{baseline}"'))
def pinned(ctx: Ctx, version: int, baseline: str) -> None:
    found = card(ctx).baseline
    assert found is not None
    assert (found.baseline, found.version) == (baseline, version)


@then("it shows the prompt layer's decision")
def decision(ctx: Ctx) -> None:
    decisions = card(ctx).decisions
    assert [(d.layer, d.decision, d.wins, d.losses, d.tasks) for d in decisions] == [
        ("prompt", "graduated", 5, 0, 5)
    ]


@then(parsers.parse('its departments are "{departments}"'))
def departments_are(ctx: Ctx, departments: str) -> None:
    assert card(ctx).departments == tuple(departments.split(","))


@then("its scorecard is the log's environment scorecard")
def whole_scorecard(ctx: Ctx) -> None:
    assert card(ctx).scorecard == scorecard(ctx.log).environment


@then("its scorecards per environment are the log's department scorecards")
def department_scorecards(ctx: Ctx) -> None:
    assert card(ctx).scorecards == scorecard(ctx.log).departments
    assert {s.id for s in card(ctx).scorecards} == {"telecom", "retail"}


@given(
    parsers.parse(
        'a run whose episodes ran under two configurations of "{agent}", only the first judged'
    )
)
def two_configurations(ctx: Ctx, agent: str) -> None:
    assert agent == "ava"
    ctx.log = add(
        add((), run_started("fast")),
        started(0, "sha256:c1", "lite"), started(1, "sha256:c1", "lite"),
        started(2, "sha256:c2", "flash"),
        scored(0, "completion", 1.0), scored(1, "completion", 0.5), scored(0, "quality", 0.5),
    )  # fmt: skip


@given("a judge's score for an episode the log never started")
def stray_score(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, scored(9, "completion", 0.0))


@when("its judged configurations are projected")
def judged_projected(ctx: Ctx) -> None:
    ctx.judged = judged_configurations(ctx.log)


@then(parsers.parse('there are {count:d} configurations of "{agent}", in the order they first ran'))
def configurations(ctx: Ctx, count: int, agent: str) -> None:
    assert [c.agent for c in ctx.judged] == [agent] * count
    assert [c.context for c in ctx.judged] == ["sha256:c1", "sha256:c2"]
    assert [c.model_option for c in ctx.judged] == ["lite", "flash"]


@then(
    parsers.parse(
        "the first has {episodes:d} episodes, completion {completion:g} over {judged:d} and "
        "quality {quality:g} over {quality_judged:d}"
    )
)
def first_configuration(
    ctx: Ctx, episodes: int, completion: float, judged: int, quality: float, quality_judged: int
) -> None:
    first = ctx.judged[0]
    assert first.episodes == episodes
    assert (first.completion.mean, first.completion.judged) == (completion, judged)
    assert (first.quality.mean, first.quality.judged) == (quality, quality_judged)


@then(parsers.parse("the second has {episodes:d} episode and is not judged"))
def second_configuration(ctx: Ctx, episodes: int) -> None:
    second = ctx.judged[1]
    assert second.episodes == episodes
    assert (second.completion.judged, second.quality.judged) == (0, 0)


# --- B055.26 ------------------------------------------------------------------------------


def unit_episode(
    index: int,
    agent: str,
    department: str,
    passed: bool,
    counts: tuple[int, int] | None,
    journey: str | None = None,
) -> tuple[EpisodeStarted, EpisodeCompleted]:
    turns, calls = counts if counts is not None else (None, None)
    return (
        EpisodeStarted(
            agent=agent, department=department, task_id=str(index), split="train", seed=0,
            episode_id=f"e{index}", journey=journey,
        ),
        EpisodeCompleted(
            agent=agent, department=department, task_id=str(index), passed=passed,
            reward_basis=("DB",), episode_id=f"e{index}", turns=turns, tool_calls=calls,
        ),
    )  # fmt: skip


@given(
    "a run whose episodes played retail with two agents and airline with one, a journey's "
    "visits among them, one retail episode recorded before turns were counted"
)
def unit_run(ctx: Ctx) -> None:
    ctx.run = "units"
    log = add((), run_started("fast"))
    for found in (
        unit_episode(0, "gus", "retail", True, (12, 4), journey="shopping_trip~j1"),
        unit_episode(1, "dev", "airline", False, (8, 3), journey="shopping_trip~j1"),
        unit_episode(2, "ava", "retail", True, (6, 1)),
        unit_episode(3, "gus", "retail", False, None),
    ):
        log = add(log, *found)
    ctx.log = log


@then("its units are retail then airline")
def units_order(ctx: Ctx) -> None:
    assert [u.department for u in card(ctx).units] == ["retail", "airline"]


@then(
    "retail names its two agents, three episodes, two passes, and the turns and tool calls of "
    "the two episodes that recorded them"
)
def retail_unit(ctx: Ctx) -> None:
    retail = card(ctx).units[0]
    assert retail.agents == ("gus", "ava")
    assert (retail.episodes, retail.passes) == (3, 2)
    assert (retail.turns, retail.tool_calls, retail.counted) == (18, 5, 2)
    assert retail.journeys == 1


@then("airline names its agent, one episode and the journey it was a visit of")
def airline_unit(ctx: Ctx) -> None:
    airline = card(ctx).units[1]
    assert airline.agents == ("dev",)
    assert (airline.episodes, airline.passes, airline.journeys) == (1, 0, 1)
