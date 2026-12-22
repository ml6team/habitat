"""Step definitions for features/lab_noise.feature (design note 137)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.baseline import (
    ConditionSettings,
    DrawSpec,
    HeldOutSource,
    LineagePanel,
    LineageSettings,
    condition_needs,
    held_out_draw,
    lineage_repeats,
)
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    LabStepped,
    Log,
    Payload,
    append,
)
from habitat_core.lab import (
    LabPolicy,
    LayerState,
    PanelSpec,
    confirm,
    confirmation_items,
    confirmation_text,
    curtail_check,
    curtail_order,
    decide_curtailed,
    discordant,
    observe,
    pair,
    panel_items,
    quality_route,
)
from habitat_core.lab_learning import move_weight, reusable_episodes, train_evidence
from habitat_core.lab_report import lab_report
from habitat_core.lab_types import Confirmation, Curtailed, LabConfig, PanelItem, PanelRun
from habitat_core.splits import DepartmentSplit, SplitLock

from .lab_logs import add, finished_run

scenarios("lab_noise.feature")

POLICY = LabPolicy(promote_probability=0.9, confirm=True, curtail=True)
REPEATS = 3
TASKS = tuple(str(t) for t in range(1, 14))
ITEMS = panel_items({"retail": TASKS}, PanelSpec(tasks=13, repeats=REPEATS), ("retail",), 0)
SECONDS = 100.0


def runs(passed: list[bool], seconds: float = SECONDS, items: tuple[PanelItem, ...] = ITEMS):
    return tuple(
        PanelRun(
            department=i.department,
            task_id=i.task_id,
            seed=i.seed,
            passed=p,
            seconds=seconds,
            episode_id=f"e{n}",
        )
        for n, (i, p) in enumerate(zip(items, passed, strict=True))
    )


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.incumbent: tuple[PanelRun, ...] = ()
        self.candidate: tuple[PanelRun, ...] = ()
        self.finished: tuple[PanelRun, ...] = ()
        self.found: Curtailed | None = None
        self.confirmation: Confirmation | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- Confirmation ----------------------------------------------------------------------------


@given(
    parsers.parse(
        "a candidate that won {wins:d} and lost {losses:d} of the panel's discordant items"
    )
)
def discordant_panel(ctx: Ctx, wins: int, losses: int) -> None:
    incumbent = [i % 2 == 0 for i in range(len(ITEMS))]
    candidate = list(incumbent)
    failed = [i for i, p in enumerate(incumbent) if not p]
    passed = [i for i, p in enumerate(incumbent) if p]
    for i in failed[:wins]:
        candidate[i] = True
    for i in passed[:losses]:
        candidate[i] = False
    ctx.incumbent, ctx.candidate = runs(incumbent), runs(candidate)


@then(
    parsers.parse(
        "the confirmation's items are those {n:d} items at their seed plus the panel's "
        "{repeats:d} repeats"
    )
)
def confirmation_seeds(ctx: Ctx, n: int, repeats: int) -> None:
    found = discordant(ITEMS, ctx.candidate, ctx.incumbent)
    assert len(found) == n
    fresh = confirmation_items(ITEMS, repeats)
    for index in found:
        assert fresh[index].task_id == ITEMS[index].task_id
        assert fresh[index].seed == ITEMS[index].seed + repeats
        assert fresh[index].seed not in {i.seed for i in ITEMS}


@when(
    parsers.parse(
        "both arms replay those items on fresh customers and the candidate wins {wins:d} and "
        "loses {losses:d}"
    )
)
def replayed(ctx: Ctx, wins: int, losses: int) -> None:
    indices = discordant(ITEMS, ctx.candidate, ctx.incumbent)
    fresh = confirmation_items(ITEMS, REPEATS)
    items = tuple(fresh[i] for i in indices)
    incumbent = [n % 2 == 0 for n in range(len(items))]
    candidate = list(incumbent)
    failed = [n for n, p in enumerate(incumbent) if not p]
    passed = [n for n, p in enumerate(incumbent) if p]
    for n in failed[:wins]:
        candidate[n] = True
    for n in passed[:losses]:
        candidate[n] = False
    ctx.confirmation = confirm(runs(candidate, items=items), runs(incumbent, items=items))


@then(parsers.parse('the confirmation {holds} and says "{text}"'))
def confirmation_said(ctx: Ctx, holds: str, text: str) -> None:
    assert ctx.confirmation is not None
    assert ctx.confirmation.held is (holds == "holds")
    assert confirmation_text(ctx.confirmation) == text


# --- Curtailment -----------------------------------------------------------------------------


@given(parsers.parse("an incumbent that failed {failed:d} of {n:d} panel items"))
def incumbent_failed(ctx: Ctx, failed: int, n: int) -> None:
    assert n == len(ITEMS)
    outcomes = [not (i % 3 == 0 and i < 3 * failed) for i in range(n)]
    assert outcomes.count(False) == failed
    ctx.incumbent = runs(outcomes)


def finish(ctx: Ctx, wins: int, losses: int, count: int, seconds: float) -> None:
    order = curtail_order(ITEMS, ctx.incumbent)[:count]
    theirs = {r.item: r for r in ctx.incumbent}
    finished: list[PanelRun] = []
    for index in order:
        mine = theirs[ITEMS[index]]
        if not mine.passed and wins > 0:
            mine, wins = mine.model_copy(update={"passed": True}), wins - 1
        elif mine.passed and losses > 0:
            mine, losses = mine.model_copy(update={"passed": False}), losses - 1
        finished.append(mine.model_copy(update={"seconds": seconds}))
    assert wins == 0, "the items finished hold the wins"
    assert losses == 0, "the items finished hold the losses"
    ctx.finished = tuple(finished)
    ctx.found = curtail_check(ctx.finished, ctx.incumbent, len(TASKS), POLICY)


@when(
    parsers.parse(
        "the candidate has won {wins:d} and lost {losses:d} of the first {count:d} items it "
        "finished"
    )
)
def finished_items(ctx: Ctx, wins: int, losses: int, count: int) -> None:
    finish(ctx, wins, losses, count, SECONDS)


@when(
    parsers.parse(
        "the candidate has won {wins:d} and lost {losses:d} of the first {count:d} items it "
        "finished, in half the seconds"
    )
)
def finished_faster(ctx: Ctx, wins: int, losses: int, count: int) -> None:
    finish(ctx, wins, losses, count, SECONDS / 2)


@when(
    parsers.parse(
        "the candidate has won {wins:d} and lost {losses:d} of the first {count:d} items it "
        "finished, in the same seconds"
    )
)
def finished_same(ctx: Ctx, wins: int, losses: int, count: int) -> None:
    finish(ctx, wins, losses, count, SECONDS)


@then("the panel goes on")
def goes_on(ctx: Ctx) -> None:
    assert ctx.found is None


@then(parsers.parse("the panel stops after {played:d} of {of:d} items"))
def stops(ctx: Ctx, played: int, of: int) -> None:
    assert ctx.found is not None
    assert (ctx.found.played, ctx.found.of) == (played, of)


@then(parsers.parse('the step is "{outcome}" with the best case\'s gain'))
def curtailed_outcome(ctx: Ctx, outcome: str) -> None:
    assert ctx.found is not None
    decided = decide_curtailed(ctx.found, pair(ctx.finished, ctx.incumbent), POLICY)
    assert decided.outcome == outcome
    assert f"{ctx.found.bound * 100:+.0f} pts" in decided.reasons[0]


@then("the layer observes the best case's gain, not the finished items'")
def observed(ctx: Ctx) -> None:
    assert ctx.found is not None
    paired = pair(ctx.finished, ctx.incumbent)
    assert paired.gain != ctx.found.bound
    state = observe(LayerState(layer="prompt"), "regressed", paired, 0.0, ctx.found)
    assert state.observations[-1].gain == ctx.found.bound


@then(parsers.parse("the curtailed panel starts those {n:d} items first, in panel order"))
def fails_first(ctx: Ctx, n: int) -> None:
    order = curtail_order(ITEMS, ctx.incumbent)
    failed = [i for i, r in enumerate(ctx.incumbent) if not r.passed]
    assert list(order[:n]) == failed
    assert sorted(order) == list(range(len(ITEMS)))


@then("for any outcomes, a curtailed panel is never one the full panel promotes on quality")
def exact() -> None:
    @settings(max_examples=300, deadline=None)
    @hypothesis_given(
        incumbent=st.lists(st.booleans(), min_size=len(ITEMS), max_size=len(ITEMS)),
        candidate=st.lists(st.booleans(), min_size=len(ITEMS), max_size=len(ITEMS)),
        seconds=st.floats(min_value=0.3, max_value=2.0),
    )
    def check(incumbent: list[bool], candidate: list[bool], seconds: float) -> None:
        theirs = runs(incumbent)
        mine = runs(candidate, seconds=SECONDS * seconds)
        full = pair(mine, theirs)
        by_item = {r.item: r for r in mine}
        order = curtail_order(ITEMS, theirs)
        for count in range(1, len(ITEMS)):
            finished = tuple(by_item[ITEMS[i]] for i in order[:count])
            if curtail_check(finished, theirs, len(TASKS), POLICY) is not None:
                assert not quality_route(full, POLICY)
                return

    check()


# --- B137.3, B137.10: what a start may reuse ---------------------------------------------------

START = LabConfig(context="sha256:c1", harness="sha256:h1")
PROFILE = "workstation_fast"


def episode_events(
    index: int, *, outcome: Outcome = "pass", seats: tuple[str, ...] = ("gus",), **started: Any
) -> list[Payload]:
    item = ITEMS[index]
    fields: dict[str, Any] = {
        "agent": "gus",
        "department": item.department,
        "task_id": item.task_id,
        "split": "validation",
        "seed": item.seed,
        "context": START.context,
        "harness": START.harness,
        "episode_id": f"ep-{index}",
        "profile": PROFILE,
    }
    fields.update(started)
    # As the runner logs them: the grader's verdict, then the completion (23 Oct, seq 387, 388).
    return [
        EpisodeStarted.model_validate(fields),
        EpisodeGraded(
            episode_id=f"ep-{index}",
            agent="gus",
            department=item.department,
            task_id=item.task_id,
            outcome=outcome,
            basis=("DB",),
            checks=(),
            reported=(),
            termination="agent_stop",
            governed=True,
            trajectory=f"sha256:t{index}",
        ),
        EpisodeCompleted(
            agent="gus",
            department=item.department,
            task_id=item.task_id,
            passed=outcome == "pass",
            reward_basis=("DB",),
            episode_id=f"ep-{index}",
            seats=seats,
        ),
    ]


def as_log(payloads: list[Payload]) -> Log:
    log: Log = ()
    at = datetime(2026, 10, 24, tzinfo=UTC)
    for payload in payloads:
        log = append(log, run="r", at=at, actor=Actor(kind="system", id="control"), payload=payload)
    return log


DIFFERENCES: dict[str, dict[str, Any]] = {
    "another context": {"context": "sha256:c2"},
    "another harness": {"harness": "sha256:h2"},
    "a model option": {"model_option": "e4b-low"},
    "another profile": {"profile": "fast"},
    "no team": {"seats": ()},
    "the train split": {"split": "train"},
    "an outcome of tamper": {"outcome": "tamper"},
}


@given(parsers.parse("another run whose episode of the first panel item played {difference}"))
def other_configuration(ctx: Ctx, difference: str) -> None:
    ctx.data["log"] = as_log(episode_events(0, **DIFFERENCES[difference]))


@given(
    parsers.parse(
        "another run whose episodes played the start's configuration on {n:d} of the {of:d} "
        "panel items"
    )
)
def same_configuration(ctx: Ctx, n: int, of: int) -> None:
    assert of == len(ITEMS)
    played = [e for index in range(n) for e in episode_events(index)]
    other = episode_events(n, context="sha256:c2")
    ctx.data["log"] = as_log([*played, *other])
    ctx.data["n"] = n


@when("the start's reusable episodes are read from that run")
def read_reusable(ctx: Ctx) -> None:
    ctx.data["found"] = reusable_episodes(ctx.data["log"], ITEMS, START, profile=PROFILE, team=True)


@then("the first panel item is not among them")
def not_reused(ctx: Ctx) -> None:
    assert 0 not in ctx.data["found"]


@then(parsers.parse("those {n:d} items are reusable, each with its episode and its archive"))
def reused(ctx: Ctx, n: int) -> None:
    found = ctx.data["found"]
    assert sorted(found) == list(range(n))
    assert found[3] == ("ep-3", "sha256:t3")


# --- B137.12: tasks that move ------------------------------------------------------------------


@then("a task passed 2 of 4 times weighs more than one passed 4 of 4 or 0 of 4 times")
def moving_weighs_more() -> None:
    assert move_weight(2, 4) > move_weight(4, 4)
    assert move_weight(2, 4) > move_weight(0, 4)
    assert move_weight(4, 4) == move_weight(0, 4)


@then("a task never played weighs as much as any other task never played")
def unplayed_equal() -> None:
    assert move_weight(0, 0) == pytest.approx(0.25)


@then("every task weighs at least 0.02")
def floor() -> None:
    assert min(move_weight(0, n) for n in range(200)) >= 0.02


@given(
    parsers.parse(
        'a run with train episodes of task "{task}" under two contexts, 1 of 3 passed, and one '
        "on a variant"
    )
)
def train_episodes(ctx: Ctx, task: str) -> None:
    def one(n: int, outcome: Outcome, **started: Any) -> list[Payload]:
        fields: dict[str, Any] = {
            "agent": "gus",
            "department": "retail",
            "task_id": task,
            "split": "train",
            "seed": 0,
            "context": f"sha256:c{n % 2}",
            "episode_id": f"tr-{n}",
        }
        fields.update(started)
        return [
            EpisodeStarted.model_validate(fields),
            EpisodeGraded(
                episode_id=f"tr-{n}",
                agent="gus",
                department="retail",
                task_id=task,
                outcome=outcome,
                basis=("DB",),
                checks=(),
                reported=(),
                termination="agent_stop",
                governed=True,
                trajectory=f"sha256:x{n}",
            ),
        ]

    ctx.data["log"] = as_log(
        [*one(0, "pass"), *one(1, "fail"), *one(2, "fail"), *one(3, "pass", environment="v1")]
    )


@then(parsers.parse('task "{task}"\'s evidence is {passes:d} pass of {graded:d} graded'))
def evidence(ctx: Ctx, task: str, passes: int, graded: int) -> None:
    assert train_evidence(ctx.data["log"])[("retail", task)] == (passes, graded)


# --- B137.9: a lineage measured as a panel -----------------------------------------------------

VALIDATION = tuple(str(t) for t in (7, 8, 16, 106, 110))
LOCK = SplitLock(
    version=0,
    policy="test",
    departments={
        "retail": DepartmentSplit(
            catalogue="c", train=("1", "2"), validation=VALIDATION, test=("9",),
            evaluation=("20", "21", "22"),
        )
    },
)  # fmt: skip


@given(
    parsers.parse(
        'a lineage measured as a panel of {repeats:d} repeats without tasks "{a}" and "{b}"'
    )
)
def panel_lineage(ctx: Ctx, repeats: int, a: str, b: str) -> None:
    ctx.data["lineage"] = LineageSettings(
        department="retail", agent="gus", held_out=HeldOutSource(split="evaluation"),
        draw=DrawSpec(seed=1, size=3, block=3), team=True,
        panel=LineagePanel(repeats=repeats, exclude=(a, b)),
    )  # fmt: skip


@when("its condition's tasks are read")
def condition_tasks(ctx: Ctx) -> None:
    lineage = ctx.data["lineage"]
    drawn = held_out_draw(lineage, LOCK)
    assert not isinstance(drawn, tuple)
    ctx.data["needed"] = condition_needs(lineage, LOCK, drawn)


@then(
    parsers.parse('it holds the selection split\'s tasks but "{a}" and "{b}", and no held-out task')
)
def panel_tasks(ctx: Ctx, a: str, b: str) -> None:
    needed = ctx.data["needed"]
    assert [t.task_id for t in needed] == [t for t in VALIDATION if t not in (a, b)]
    assert {t.part for t in needed} == {"selection"}


@then(parsers.parse("its condition is measured at {repeats:d} repeats"))
def panel_repeats(ctx: Ctx, repeats: int) -> None:
    assert lineage_repeats(ConditionSettings(repeats=2), ctx.data["lineage"]) == repeats
    plain = ctx.data["lineage"].model_copy(update={"panel": None})
    assert lineage_repeats(ConditionSettings(repeats=2), plain) == 2


@then("a lineage over journeys with a panel is refused")
def journeys_refused() -> None:
    with pytest.raises(ValidationError, match="panel"):
        LineageSettings.model_validate(
            {
                "department": "commerce", "selection": False,
                "held_out": {"split": "evaluation"},
                "draw": {"seed": 1, "size": 2, "block": 2}, "journey": {},
                "panel": {"repeats": 3},
            }
        )  # fmt: skip


# --- The report says why a step stopped early, was not confirmed, or reused its start ----------


def test_step_lines_say_curtailment_confirmation_and_reuse() -> None:
    """Design note 137: a step's line carries its stop, its confirmation and its reuse, so the
    improve panels show them under the intervention."""
    log = finished_run()
    changed: Log = ()
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, LabStepped) and payload.step == 0:
            payload = payload.model_copy(update={"reused": 10, "reused_from": "baseline-x-v1"})
        if isinstance(payload, LabStepped) and payload.step == 1:
            payload = payload.model_copy(
                update={
                    "confirmation": Confirmation(
                        candidate=(), incumbent=(), wins=3, losses=1, held=True
                    )
                }
            )
        if isinstance(payload, LabStepped) and payload.step == 2:
            payload = payload.model_copy(
                update={"curtailed": Curtailed(played=6, of=10, bound=-0.1)}
            )
        changed = add(changed, payload)
    report = lab_report(changed)
    assert report is not None
    start, prompt, harness = report.steps[:3]
    assert "10 panel items reused from baseline-x-v1" in start.details
    assert "confirmed: 3 won, 1 lost on 0 fresh pairs" in prompt.details
    assert (
        "stopped after 6 of 10 panel items: the best case was a gain of -10 pts" in harness.details
    )
