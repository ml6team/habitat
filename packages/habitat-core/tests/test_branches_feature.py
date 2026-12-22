"""Step definitions for features/branches.feature (design note 139)."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.combination import combine_contexts, combine_profiles
from habitat_core.context import AgentContext, PlaybookItem, Scope
from habitat_core.events import AttemptProposed, LabStepped, PhaseDiagnosed
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.lab import (
    EfficiencyPolicy,
    LabPolicy,
    decide_step,
    load_lab_spec,
    loop_layers,
    pair,
)
from habitat_core.lab_types import (
    Analysis,
    Confirmation,
    DiagnosedCluster,
    LabConfig,
    LeftOut,
    PanelRun,
    SpendTotal,
)
from habitat_core.phases import (
    LoopRecord,
    combination_note,
    detectable_gain,
    loop_finding,
    loop_name,
    rank_branches,
)
from habitat_core.sequential import early_stop, look, stratified_order

scenarios("branches.feature")

POLICY = LabPolicy(
    promote_probability=0.9,
    efficiency=EfficiencyPolicy(margin=0.05, min_saving=0.2, confidence=0.9),
)
RESOLUTION = POLICY.model_copy(
    update={"efficiency": POLICY.efficiency.model_copy(update={"cost": "resolution"})}
)
# B139.21: the workstation spec's rule, time to successful resolution breaking ties.
TIE = RESOLUTION.model_copy(
    update={"efficiency": RESOLUTION.efficiency.model_copy(update={"tie": True})}
)
TASKS = 13
SEEDS = 3
STANDARD = [1, 1, 1, 2, 0, 3, 1, 3, 1, 2, 1, 3, 0]
WEAK = [0, 0, 1, 1, 0, 1, 0, 2, 1, 0, 1, 1, 0]
START = LabConfig(context="sha256:" + "a" * 64)


def item_runs(passes: list[int], *, prefix: str, seconds: float = 100.0) -> list[PanelRun]:
    return [
        PanelRun(
            department="retail",
            task_id=str(t + 1),
            seed=s,
            passed=s < passes[t],
            seconds=seconds,
            tokens=90_000,
            team_tokens=80_000,
            episode_id=f"{prefix}-{t + 1}-{s}",
        )
        for s in range(SEEDS)
        for t in range(TASKS)
    ]


def flipped(
    runs: list[PanelRun], wins: int, losses: int, *, prefix: str, seconds: float | None = None
) -> list[PanelRun]:
    """The runs with `wins` failures turned to passes and `losses` passes to failures."""
    failed = [i for i, r in enumerate(runs) if not r.passed]
    passed = [i for i, r in enumerate(runs) if r.passed]
    flip = set(failed[:wins]) | set(passed[:losses])
    return [
        r.model_copy(
            update={
                "passed": (not r.passed) if i in flip else r.passed,
                "episode_id": f"{prefix}{i}",
                **({"seconds": seconds} if seconds is not None else {}),
            }
        )
        for i, r in enumerate(runs)
    ]


class Ctx:
    def __init__(self) -> None:
        self.incumbent: list[PanelRun] = []
        self.data: dict[str, Any] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B139.1, B139.6, B139.7: the loops' layers --------------------------------------------------


def _spec(layers: tuple[str, ...], seeds: int, loops: list[str] | None = None) -> dict[str, Any]:
    shapes: dict[str, Any] = {
        "model": {"options": ["e4b-low"]},
        "prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6},
        "harness": {"budget": 30, "minibatch": 3, "validation_limit": 6},
        "environment": {"budget": 30, "minibatch": 3, "validation_limit": 6},
    }
    spec: dict[str, Any] = {
        "version": 0,
        "kind": "layers",
        "agent": "gus",
        "departments": ["retail"],
        "seeds": list(range(seeds)),
        "budget": {"tokens": 1_000_000},
        "layers": {layer: shapes[layer] for layer in layers},
        "policy": {"schedule": "phases"},
    }
    if loops is not None:
        spec["loops"] = loops
    return spec


THREE = ("model", "prompt", "harness")


@when(
    parsers.parse("a phased spec configuring the model, prompt and harness layers sets {field}"),
    target_fixture="refused",
)
def phased_spec(field: str) -> Any:
    found = {
        "loops to model, prompt and environment": _spec(
            THREE, 3, ["model", "prompt", "environment"]
        ),
        "seeds to 0 and 1 without loops": _spec(THREE, 2),
        "loops to model and prompt, with 3 seeds": _spec(THREE, 3, ["model", "prompt"]),
        "loops to harness, model and harness with 3 seeds": _spec(
            THREE, 3, ["harness", "model", "harness"]
        ),
    }[field]
    return load_lab_spec(found, "experiments/x.yaml")


@then(parsers.parse('it is refused naming "{path}"'))
def refused_naming(refused: Any, path: str) -> None:
    assert isinstance(refused, tuple), refused
    assert any(problem.path == path for problem in refused), refused


@then("it loads")
def it_loads(refused: Any) -> None:
    assert not isinstance(refused, tuple), refused


@given(
    "a phased spec configuring the environment, harness, prompt and model layers with 4 seeds",
    target_fixture="spec",
)
def four_layers() -> Any:
    found = load_lab_spec(
        _spec(("environment", "harness", "prompt", "model"), 4), "experiments/x.yaml"
    )
    assert not isinstance(found, tuple), found
    return found


@given(
    "a phased spec configuring the model and prompt layers whose loops are prompt, model and "
    "prompt",
    target_fixture="spec",
)
def listed_loops() -> Any:
    found = load_lab_spec(
        _spec(("model", "prompt"), 3, ["prompt", "model", "prompt"]), "experiments/x.yaml"
    )
    assert not isinstance(found, tuple), found
    return found


@then(parsers.parse('its loops run "{a}", "{b}", "{c}" and "{d}"'))
def runs_four(spec: Any, a: str, b: str, c: str, d: str) -> None:
    assert loop_layers(spec) == (a, b, c, d)


@then(parsers.parse('its loops run "{a}", "{b}" and "{c}"'))
def runs_three(spec: Any, a: str, b: str, c: str) -> None:
    assert loop_layers(spec) == (a, b, c)


# --- B139.17: time to successful resolution ---------------------------------------------------


def _comparison(wins: int, losses: int, episode: float, resolution: float) -> Any:
    """An unpriced comparison on 39 items: an incumbent passing 14 at 1,000 seconds an episode,
    a candidate that won and lost as given, at `episode` of the incumbent's seconds; the
    candidate's time to successful resolution is then `episode * 14 / passes` of the
    incumbent's, which the scenarios pick to read `resolution`."""
    theirs = [
        PanelRun(
            department="retail", task_id=str(i), seed=0, passed=i < 14, seconds=1000.0,
            episode_id=f"i{i}",
        )
        for i in range(39)
    ]  # fmt: skip
    mine = flipped(theirs, wins, losses, prefix="c", seconds=1000.0 * episode)
    found = pair(mine, theirs)
    ratio = (found.candidate.seconds / found.candidate.passes) / (
        found.incumbent.seconds / found.incumbent.passes
    )
    assert abs(ratio - resolution) < 0.01, ratio
    return found


@given(
    parsers.parse(
        "an unpriced comparison where the candidate won {wins:d} and lost {losses:d} of 39 "
        "items, 15% faster an episode and 30% faster to a successful resolution"
    ),
    target_fixture="paired",
)
def thirty_faster(wins: int, losses: int) -> Any:
    return _comparison(wins, losses, 0.85, 0.70)


@given(
    parsers.parse(
        "an unpriced comparison where the candidate won {wins:d} and lost {losses:d} of 39 "
        "items, 9% slower an episode and 10% faster to a successful resolution"
    ),
    target_fixture="paired",
)
def ten_faster(wins: int, losses: int) -> Any:
    # Three more passes at 10% fewer seconds a resolution: 9% more seconds an episode.
    return _comparison(wins, losses, 0.9 * (wins - losses + 14) / 14, 0.90)


@given(
    parsers.parse(
        "an unpriced comparison where the candidate won {wins:d} and lost {losses:d} of 39 "
        "items, 36% faster an episode and {faster:d}% faster to a successful resolution"
    ),
    target_fixture="paired",
)
def much_faster(wins: int, losses: int, faster: int) -> Any:
    return _comparison(wins, losses, 0.64, round(0.64 * 14 / (14 + wins - losses), 2))


@then("under seconds per episode it is not promoted")
def per_episode_not(paired: Any) -> None:
    assert decide_step(paired, POLICY, "model").outcome not in ("promoted", "promoted_efficiency")


@then(
    "under time to successful resolution, as a model or harness candidate, it is promoted for "
    "efficiency"
)
def resolution_promoted(paired: Any) -> None:
    for layer in ("model", "harness"):
        found = decide_step(paired, RESOLUTION, layer)
        assert found.outcome == "promoted_efficiency", found
        assert any("time to successful resolution" in r for r in found.reasons), found


@then("under time to successful resolution, as a context or environment candidate, it is not")
def resolution_not_context(paired: Any) -> None:
    for layer in ("prompt", "environment"):
        assert decide_step(paired, RESOLUTION, layer).outcome != "promoted_efficiency"


@then("under time to successful resolution, as a model or harness candidate, it is not promoted")
def resolution_not(paired: Any) -> None:
    for layer in ("model", "harness"):
        assert decide_step(paired, RESOLUTION, layer).outcome != "promoted_efficiency"


@then("under the tie-breaker, as a model or harness candidate, it is promoted for efficiency")
def tie_promoted(paired: Any) -> None:
    for layer in ("model", "harness"):
        found = decide_step(paired, TIE, layer)
        assert found.outcome == "promoted_efficiency", found
        assert any("a tie, faster" in r for r in found.reasons), found


@then("under the tie-breaker, as a context or environment candidate, it is not")
def tie_not_context(paired: Any) -> None:
    for layer in ("prompt", "environment"):
        assert decide_step(paired, TIE, layer).outcome != "promoted_efficiency"


@then("under the tie-breaker, as a model or harness candidate, it is not promoted")
def tie_not(paired: Any) -> None:
    for layer in ("model", "harness"):
        assert decide_step(paired, TIE, layer).outcome != "promoted_efficiency"


@then("without the tie, as a model or harness candidate, it is not promoted")
def no_tie_not(paired: Any) -> None:
    for layer in ("model", "harness"):
        assert decide_step(paired, RESOLUTION, layer).outcome != "promoted_efficiency"


@given("an incumbent's panel of 13 tasks at 3 seeds")
def standard_incumbent(ctx: Ctx) -> None:
    ctx.incumbent = item_runs(STANDARD, prefix="i")


@when(
    "a model candidate has finished every task's first seed as the incumbent did, at the same "
    "seconds an episode and with one more pass"
)
def one_more_pass(ctx: Ctx) -> None:
    # The weak incumbent passes 7 of its 13 first-seed items; two more passes are 22% fewer
    # seconds a resolution, one more 12%: the scenario's "one more pass" is on the weak panel's
    # half, so it reads two of its first 13.
    ctx.incumbent = item_runs(WEAK, prefix="i")
    first = [r for r in ctx.incumbent if r.seed == 0]
    ctx.data["finished"] = flipped(first, 2, 0, prefix="c")


@then("the look's efficiency route is open under time to successful resolution")
def look_open(ctx: Ctx) -> None:
    found = look(ctx.incumbent, ctx.data["finished"], RESOLUTION, "model")
    assert found is not None
    assert found.p_efficiency is not None


@then("it is closed under seconds per episode")
def look_closed(ctx: Ctx) -> None:
    found = look(ctx.incumbent, ctx.data["finished"], POLICY, "model")
    assert found is not None
    assert found.p_efficiency is None


@when(
    "a model candidate has finished 30 of the 39 items level with the incumbent, won 2 and lost "
    "2, 36% faster an episode"
)
def level_faster(ctx: Ctx) -> None:
    # A panel whose third seeds pass as often as the others, so the open items are like the
    # finished ones: 16 of 39 pass, 5 of the last 12 in the look's order.
    ctx.incumbent = [
        PanelRun(
            department="retail", task_id=str(t + 1), seed=s, passed=(t * 3 + s * 5) % 7 < 3,
            seconds=100.0, episode_id=f"i{t}-{s}",
        )
        for t in range(TASKS)
        for s in range(SEEDS)
    ]  # fmt: skip
    order = stratified_order([r.item for r in ctx.incumbent], 0)
    first = [ctx.incumbent[i] for i in order[:30]]
    ctx.data["finished"] = flipped(first, 2, 2, prefix="c", seconds=64.0)


@then("under the tie-breaker the look keeps it on its panel")
def look_keeps(ctx: Ctx) -> None:
    found = look(ctx.incumbent, ctx.data["finished"], TIE, "model")
    assert found is not None
    assert found.p_efficiency is not None
    assert found.p_efficiency >= 0.05, found
    assert early_stop(found, ctx.data["finished"], ctx.incumbent, TIE) is None
    # Without the tie the same panel stops for futility (loop 1's first option, 25 Oct).
    before = look(ctx.incumbent, ctx.data["finished"], RESOLUTION, "model")
    assert before is not None
    assert early_stop(before, ctx.data["finished"], ctx.incumbent, RESOLUTION) is not None


@then("under the tie-breaker a context candidate the same is stopped for futility")
def context_stopped(ctx: Ctx) -> None:
    found = look(ctx.incumbent, ctx.data["finished"], TIE, "prompt")
    assert found is not None
    stop = early_stop(found, ctx.data["finished"], ctx.incumbent, TIE)
    assert stop is not None, found
    assert stop.rule == "futility", (found, stop)


# --- B139.18: the tie-break ---------------------------------------------------------------------


def _branch(
    step: int, gain_items: int, seconds: float, *, attempt: int | None = None
) -> LabStepped:
    """A positive branch whose panel's candidate resolves 20 + gain_items of 39 items at
    `seconds` a resolution, against an incumbent passing 20."""
    theirs = [
        PanelRun(department="retail", task_id=str(i), seed=0, passed=i < 20, seconds=600.0,
                 episode_id=f"i{i}")
        for i in range(39)
    ]  # fmt: skip
    passes = 20 + gain_items
    mine = [
        PanelRun(
            department="retail", task_id=str(i), seed=0, passed=i < passes,
            seconds=seconds * passes / 39, episode_id=f"b{step}-{i}",
        )
        for i in range(39)
    ]  # fmt: skip
    return LabStepped(
        step=step, layer="model", phase="planned", incumbent=START,
        candidate=START.model_copy(update={"option": f"o{step}"}), runs=tuple(mine),
        paired=pair(mine, theirs), outcome="positive", reasons=("test",), spend=SpendTotal(),
        seconds=0.0, attempt=attempt or step, label=f"option {step}",
    )  # fmt: skip


@given(
    "two positive model options, one +12 pts at 800 seconds a resolution, one +9 pts at 500",
    target_fixture="branches",
)
def two_options() -> Any:
    # 39 items: +12 pts is about 5 items, +9 about 3.5; 5 and 4 items are 12.8 and 10.3 pts.
    return [_branch(1, 5, 800.0), _branch(2, 4, 500.0)]


@then("the option at 500 seconds a resolution is chosen")
def faster_chosen(branches: Any) -> None:
    ranked = rank_branches(branches, RESOLUTION, tie_break=True)
    assert ranked[0].step == 2


@then("with the second at +6 pts, the option at +12 pts is chosen")
def larger_chosen(branches: Any) -> None:
    second = _branch(2, 2, 500.0)
    ranked = rank_branches([branches[0], second], RESOLUTION, tie_break=True)
    assert ranked[0].step == 1


# --- B139.11, B139.5: the combination ----------------------------------------------------------


def _item(item_id: str, text: str) -> PlaybookItem:
    return PlaybookItem(
        id=item_id, type="strategy", scope=Scope(department="retail"), text=text,
        source="reflection", episodes=("e1",),
    )  # fmt: skip


def _context(instructions: str = "Help the customer.", items: tuple[PlaybookItem, ...] = ()) -> Any:
    return AgentContext(
        agent="gus", harness="habitat", instructions={"resolve": instructions, "triage": "Pick."},
        playbook=items,
    )  # fmt: skip


@given("a start whose playbook holds items p1 and p2", target_fixture="start")
def start_playbook() -> Any:
    return _context(items=(_item("p1", "Look up the order."), _item("p2", "Confirm writes.")))


@given(parsers.parse('a branch of +12 pts that adds p3 "{text}"'), target_fixture="first_branch")
def first_branch(start: Any, text: str) -> Any:
    return (1, 0.12, start.model_copy(update={"playbook": (*start.playbook, _item("p3", text))}))


@given(
    parsers.parse('a branch of +8 pts that adds p3 "{text}" and p4 "{other}"'),
    target_fixture="second_branch",
)
def second_branch(start: Any, text: str, other: str) -> Any:
    items = (*start.playbook, _item("p3", text), _item("p4", other))
    return (2, 0.08, start.model_copy(update={"playbook": items}))


@when("the two branches are combined", target_fixture="combined")
def combined_contexts(start: Any, first_branch: Any, second_branch: Any) -> Any:
    return combine_contexts(start, [first_branch, second_branch])


@then(parsers.parse('the combination\'s playbook holds p1, p2, "{a}" and "{b}", in that order'))
def playbook_order(combined: Any, a: str, b: str) -> None:
    texts = [i.text for i in combined.content.playbook]
    assert texts == ["Look up the order.", "Confirm writes.", a, b], texts


@then("every item id is distinct")
def distinct_ids(combined: Any) -> None:
    ids = [i.id for i in combined.content.playbook]
    assert len(ids) == len(set(ids)), ids


@then("each added item names the branch it came from")
def items_sourced(combined: Any) -> None:
    added = [i for i in combined.content.playbook if i.id not in ("p1", "p2")]
    sources = {p.piece: p.step for p in combined.parts}
    assert [sources[f"playbook item {i.id}"] for i in added] == [1, 2], combined.parts


@given(parsers.parse('a start with resolve instructions "{text}"'), target_fixture="start")
def start_instructions(text: str) -> Any:
    return _context(text)


@given(
    parsers.parse('a branch of +7 pts whose resolve instructions are "{text}"'),
    target_fixture="first_branch",
)
def seven_branch(start: Any, text: str) -> Any:
    return (
        1,
        0.07,
        start.model_copy(update={"instructions": {**start.instructions, "resolve": text}}),
    )


@given(
    parsers.parse('a branch of +11 pts whose resolve instructions are "{text}"'),
    target_fixture="second_branch",
)
def eleven_branch(start: Any, text: str) -> Any:
    return (
        2,
        0.11,
        start.model_copy(update={"instructions": {**start.instructions, "resolve": text}}),
    )


@then(parsers.parse('the combination\'s resolve instructions are "{text}"'))
def resolve_kept(combined: Any, text: str) -> None:
    assert combined.content.instructions["resolve"] == text


@then(
    "the +7 pts branch is left out because its resolve instructions are the same component as "
    "the +11 pts branch's, which gained more"
)
def seven_left_out(combined: Any) -> None:
    assert combined.left_out == (
        LeftOut(
            step=1,
            why="its resolve instructions: the same component as intervention 2's, which "
            "gained more",
        ),
    ), combined.left_out


def _profile(settings: HarnessSettings) -> HarnessProfile:
    return HarnessProfile(agent="gus", harness="habitat", settings=settings)


@given("a start harness with max_steps 40 and no plugins", target_fixture="start")
def start_harness() -> Any:
    return _profile(HarnessSettings(max_steps=40))


@given(
    'a harness branch of +9 pts that sets max_steps to 30 and adds the plugin "return_guard"',
    target_fixture="first_branch",
)
def nine_harness(start: Any) -> Any:
    settings = start.settings.model_copy(
        update={"max_steps": 30, "plugins": {"return_guard": "sha256:" + "1" * 64}}
    )
    return (1, 0.09, _profile(settings))


@given(
    'a harness branch of +6 pts that sets max_steps to 50, adds the middleware "lookup_first" '
    'and the plugin "exchange_repair"',
    target_fixture="second_branch",
)
def six_harness(start: Any) -> Any:
    settings = start.settings.model_copy(
        update={
            "max_steps": 50,
            "middleware": (*start.settings.middleware, "lookup_first"),
            "plugins": {"exchange_repair": "sha256:" + "2" * 64},
        }
    )
    return (2, 0.06, _profile(settings))


@when("the two harness branches are combined", target_fixture="combined")
def combined_profiles(start: Any, first_branch: Any, second_branch: Any) -> Any:
    return combine_profiles(start, [first_branch, second_branch])


@then(
    'the combination has max_steps 30, the middleware "lookup_first" and the plugins '
    '"exchange_repair" and "return_guard"'
)
def harness_combined(combined: Any) -> None:
    settings = combined.content.settings
    assert settings.max_steps == 30
    assert "lookup_first" in settings.middleware
    assert sorted(settings.plugins) == ["exchange_repair", "return_guard"]


@then(
    "the +6 pts branch's max_steps is left out as the same setting as the +9 pts branch's, "
    "which gained more"
)
def max_steps_left_out(combined: Any) -> None:
    assert (
        LeftOut(
            step=2,
            why="its setting max_steps: the same setting as intervention 1's, which gained more",
        )
        in combined.left_out
    ), combined.left_out


# --- Findings (B139.3, B139.10, B139.12) ------------------------------------------------------


def _stepped(
    step: int, attempt: int, mine: list[PanelRun], theirs: list[PanelRun], **extra: Any
) -> LabStepped:
    return LabStepped(
        step=step, layer="prompt", phase=extra.pop("phase", "planned"), incumbent=START,
        candidate=START.model_copy(update={"context": "sha256:" + str(step) * 64}),
        runs=tuple(mine), paired=pair(mine, theirs), outcome=extra.pop("outcome", "no_gain"),
        reasons=("test",), spend=SpendTotal(), seconds=0.0, attempt=attempt,
        label=extra.pop("label", "a new playbook"), **extra,
    )  # fmt: skip


@when(
    "a context loop's best branch won 3 and lost 2 of 39 items and none was positive",
    target_fixture="text",
)
def none_positive(ctx: Ctx) -> str:
    best = _stepped(2, 1, flipped(ctx.incumbent, 3, 2, prefix="b"), ctx.incumbent)
    worse = _stepped(3, 2, flipped(ctx.incumbent, 0, 4, prefix="w"), ctx.incumbent)
    ctx.data["detectable"] = detectable_gain(ctx.incumbent, 39)
    return loop_finding(2, "prompt", [best, worse], None, ctx.data["detectable"])


@then(parsers.parse('its finding starts "{head}"'))
def starts(text: str, head: str) -> None:
    assert text.startswith(head), text


@then("it says the result was against the start's panel and the smallest gain the scan detects")
def against_start(text: str) -> None:
    assert "against the start's panel" in text, text
    assert "this scan cannot detect gains below about" in text, text


@when(
    "learning loop 2's one positive branch, a new playbook, won 9 and lost 2 of 39 items and "
    "was confirmed 6 to 2 on 8 fresh pairs",
    target_fixture="text",
)
def lone_confirmed(ctx: Ctx) -> str:
    mine = flipped(ctx.incumbent, 9, 2, prefix="b")
    branch = _stepped(2, 1, mine, ctx.incumbent, outcome="positive")
    held = Confirmation(
        candidate=tuple(mine[:8]), incumbent=tuple(ctx.incumbent[:8]), wins=6, losses=2, held=True
    )
    confirm = _stepped(
        5, 1, mine, ctx.incumbent, phase="confirm", outcome="promoted", confirmation=held,
        confirms=2,
    )  # fmt: skip
    return loop_finding(2, "prompt", [branch], confirm, detectable_gain(ctx.incumbent, 39))


@then(parsers.parse('it says "{part}"'))
def it_says(text: str, part: str) -> None:
    assert part in text, text


@when(
    "learning loop 2's validation of interventions 1 and 3 won 8 and lost 2 of 39 items",
    target_fixture="text",
)
def validated(ctx: Ctx) -> str:
    first = _stepped(
        2, 1, flipped(ctx.incumbent, 7, 1, prefix="a"), ctx.incumbent, outcome="positive"
    )
    third = _stepped(
        4, 3, flipped(ctx.incumbent, 6, 0, prefix="c"), ctx.incumbent, outcome="positive"
    )
    combination = _stepped(
        5, 4, flipped(ctx.incumbent, 8, 2, prefix="v"), ctx.incumbent, phase="validate",
        outcome="promoted", combines=(2, 4), label="interventions 1 and 3 together",
    )  # fmt: skip
    return loop_finding(
        2, "prompt", [first, third], combination, detectable_gain(ctx.incumbent, 39)
    )


@then("it says the smallest gain the scan detects")
def detects(text: str) -> None:
    assert "this scan cannot detect gains below about" in text, text


# --- B139.19: the unconfirmed combination's note ----------------------------------------------


@given(
    "a context loop whose interventions 1 and 2 were positive and whose validation of them "
    "gained nothing",
    target_fixture="record",
)
def unconfirmed(ctx: Ctx) -> Any:
    ctx.incumbent = item_runs(STANDARD, prefix="i")
    one = flipped(ctx.incumbent, 6, 0, prefix="a")
    two = flipped(ctx.incumbent, 5, 1, prefix="b")
    # The combination keeps two of intervention 1's six fixes and breaks two items.
    both = flipped(ctx.incumbent, 2, 2, prefix="v")
    first = _stepped(2, 1, one, ctx.incumbent, outcome="positive")
    second = _stepped(3, 2, two, ctx.incumbent, outcome="positive")
    validation = _stepped(
        4, 3, both, ctx.incumbent, phase="validate", outcome="not_confirmed", combines=(2, 3),
        label="interventions 1 and 2 together",
    )  # fmt: skip
    attempts = tuple(
        AttemptProposed(
            step=step, layer="prompt", attempt=attempt, surface="playbook",
            analysis=Analysis(
                pattern=f"pattern {attempt}", surface="playbook", aim=f"aim {attempt}"
            ),
            parent=START, candidate=s.candidate, lines=(f"+ item {attempt}",),
        )
        for step, attempt, s in ((2, 1, first), (3, 2, second))
    )  # fmt: skip
    ctx.data["diagnosis"] = PhaseDiagnosed(
        layer="prompt", config=validation.candidate or START, runs=(), of_step=4,
        clusters=(
            DiagnosedCluster(
                signature="DB/wrong_write/exchange", surface="context content", support=2
            ),
        ),
    )  # fmt: skip
    return LoopRecord(
        loop=2, run="exp-x-layers-s1", phase="prompt", finished=None, attempts=attempts,
        steps=(first, second, validation), start=tuple(ctx.incumbent),
        start_from="exp-x-layers-s0",
    )  # fmt: skip


@when("its note is derived twice from its records", target_fixture="notes")
def derived(ctx: Ctx, record: Any) -> Any:
    detectable = detectable_gain(ctx.incumbent, 39)
    return [combination_note(record, 4, ctx.data["diagnosis"], detectable) for _ in range(2)]


@then("the two notes are the same")
def same(notes: Any) -> None:
    assert notes[0] == notes[1]


@then(
    "the note holds the start, each branch's aim, change, result, and the items it fixed and broke"
)
def note_branches(notes: Any) -> None:
    note = notes[0]
    assert note.start_from == "exp-x-layers-s0"
    assert note.start_items == 39
    assert [b.aim for b in note.branches] == ["aim 1", "aim 2"]
    assert [b.change for b in note.branches] == [("+ item 1",), ("+ item 2",)]
    assert [len(b.fixed) for b in note.branches] == [6, 5]
    assert [len(b.broke) for b in note.branches] == [0, 1]
    assert all(b.low is not None and b.high is not None for b in note.branches)


@then("it holds the combination's parts, its result and the items it played")
def note_combination(notes: Any) -> None:
    note = notes[0]
    assert note.combination.combines == (2, 3)
    assert note.combination.played == 39
    assert note.combination.gain is not None


@then("it holds, per item, the start's, each branch's and the combination's outcome")
def note_items(notes: Any) -> None:
    rows = notes[0].items
    assert len(rows) == 39
    assert all(len(r.branches) == 2 for r in rows)


@then("it counts the items each branch fixed alone that the combination lost")
def note_lost(notes: Any) -> None:
    lost = {row.step: row.lost for row in notes[0].lost}
    assert lost[2] == 4, notes[0].lost


@then("it holds the combination's diagnosed failure clusters")
def note_failures(notes: Any) -> None:
    assert any("DB/wrong_write/exchange" in line for line in notes[0].failures)


@then("its first lead is the best positive branch alone, confirmed on fresh pairs")
def lead_one(notes: Any) -> None:
    assert "intervention 1 alone" in notes[0].leads[0], notes[0].leads
    assert "fresh pairs" in notes[0].leads[0]


@then("its second lead is the combination without the branch whose fixed items it lost most")
def lead_two(notes: Any) -> None:
    assert "without intervention 1" in notes[0].leads[1], notes[0].leads


# --- B140.7 -------------------------------------------------------------------------------------


@then(parsers.parse('loop {n:d} of "{layer}" reads "{name}"'))
def named(n: int, layer: str, name: str) -> None:
    assert loop_name(n, layer) == name  # type: ignore[arg-type]


@then(
    "when both branches addressed one failure pattern, its third lead names the lower-ranked "
    "branch, the other and the pattern"
)
def lead_three(ctx: Ctx, record: Any) -> None:
    same = tuple(
        a.model_copy(
            update={"analysis": a.analysis.model_copy(update={"pattern": "DB/wrong_write/x"})}
        )
        for a in record.attempts
        if a.analysis is not None
    )
    note = combination_note(
        record.model_copy(update={"attempts": same}), 4, ctx.data["diagnosis"], 0.2
    )
    assert note.leads[2] == (
        "the combination without intervention 2's change, which addressed the same failure "
        "pattern as intervention 1's (DB/wrong_write/x)"
    ), note.leads
