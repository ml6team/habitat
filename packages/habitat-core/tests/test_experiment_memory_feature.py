"""Step definitions for features/experiment_memory.feature (design note 144)."""

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import AgentLoopFinished, MemoryUpdated
from habitat_core.experiment_memory import (
    NOTHING_MEASURABLE,
    LoopSeen,
    checked_shortlist,
    deadline_of,
    deadline_text,
    failure_measures,
    fixed_shortlist,
    fold_memory,
    guard_minutes,
    loop_fits,
    memory_lines,
    rank_open,
    submission_refusal,
)
from habitat_core.lab import LabSpec, ModelLayerSpec
from habitat_core.lab_types import (
    ActionClass,
    AgentMemory,
    JourneyRecord,
    LayerTried,
    LocatedTurn,
    OptionScreen,
    PointAnswers,
    TurnKind,
    VisitFailure,
    VisitRecord,
)
from habitat_core.model_arms import Resolved, resolve_choices
from habitat_core.scenarios import failure_keys, failure_points, point_key, screen_step
from habitat_core.workspace import ModelsManifest

scenarios("experiment_memory.feature")

ROOT = Path(__file__).resolve().parents[3]
STORES = {
    "gus": "retail", "jun": "retail", "lena": "retail", "dev": "airline", "kai": "telecom",
    "fatima": "banking_knowledge",
}  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.catalogue: tuple[str, ...] = ()
        self.declared: tuple[str, ...] = ()
        self.own: tuple[str, ...] = ()
        self.found: Any = None
        self.memories: list[AgentMemory] = []
        self.journeys: list[JourneyRecord] = []
        self.memory: MemoryUpdated | None = None
        self.now = 0.0
        self.loops = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(
    store: str, agent: str, outcome: str, failed_by: str | None = None, *, number: int = 0,
    seconds: float = 300, kind: TurnKind = "missing_write", seats: tuple[str, ...] = (),
) -> VisitRecord:  # fmt: skip
    failure = (
        VisitFailure(agent=failed_by, turn=LocatedTurn(kind=kind, action=4, turn=9, seat=failed_by))
        if failed_by is not None
        else None
    )
    return VisitRecord(
        store=store, task="t", agent=agent, episode=f"{store}-{agent}-{outcome}-{number}",
        run="r", outcome=outcome, seconds=seconds, seats=seats, failure=failure,  # type: ignore[arg-type]
    )  # fmt: skip


def _journey(scenario: str, *found: VisitRecord) -> JourneyRecord:
    outcome = "pass" if all(v.outcome == "pass" for v in found) else "fail"
    return JourneyRecord(scenario=scenario, journey=f"{scenario}~j1", outcome=outcome, visits=found)


def _memory(ctx: Ctx, agent: str) -> AgentMemory:
    assert ctx.memory is not None
    return next(m for m in ctx.memory.agents if m.agent == agent)


def _fold(ctx: Ctx, seen: LoopSeen | None = None, unguarded: tuple[str, ...] = ()) -> None:
    ctx.loops += 1 if seen is not None else 0
    ctx.memory = fold_memory(
        ctx.memory, max(ctx.loops, 1), STORES, ctx.journeys, seen, unguarded=unguarded
    )


# --- B144.1 ----------------------------------------------------------------------------------


@given(
    "a catalogue of e4b-low, e4b-none and qwen2b-low, the profile declaring e2b-low too and "
    "qwen4b-low being the agent's route"
)
def catalogue(ctx: Ctx) -> None:
    ctx.catalogue = ("e4b-low", "e4b-none", "qwen2b-low")
    ctx.declared = (*ctx.catalogue, "e2b-low", "qwen4b-low")
    ctx.own = ("qwen4b-low",)


@when(
    "the planner names nemo-9b, e2b-low, qwen4b-low, e4b-low, e4b-low and qwen2b-low with a "
    "shortlist of 1"
)
def planner_names(ctx: Ctx) -> None:
    named = [
        ("nemo-9b", "a larger model"), ("e2b-low", "small"), ("qwen4b-low", "its own"),
        ("e4b-low", "Gemma reasons over the policy better"), ("e4b-low", "again"),
        ("qwen2b-low", "fast"),
    ]  # fmt: skip
    ctx.found = checked_shortlist(
        named, catalogue=ctx.catalogue, declared=ctx.declared, own=ctx.own,
        labels={"e4b-low": "Gemma 4 E4B, low reasoning"}, size=1,
    )  # fmt: skip


@then("e4b-low is chosen with the planner's reason")
def chosen_e4b(ctx: Ctx) -> None:
    chosen, _ = ctx.found
    assert [(c.option, c.label, c.reason) for c in chosen] == [
        ("e4b-low", "Gemma 4 E4B, low reasoning", "Gemma reasons over the policy better")
    ]


def _discarded(ctx: Ctx, option: str) -> str:
    _, discarded = ctx.found
    return next(d.reason for d in discarded if d.option == option)


@then("nemo-9b is discarded because the profile declares no such option")
def nemo(ctx: Ctx) -> None:
    assert _discarded(ctx, "nemo-9b") == "discarded: the profile declares no such option"


@then("e2b-low is discarded because its server is not in the plan")
def e2b(ctx: Ctx) -> None:
    assert "its server is not in the plan" in _discarded(ctx, "e2b-low")


@then("qwen4b-low is discarded because the agent already runs it")
def own(ctx: Ctx) -> None:
    assert _discarded(ctx, "qwen4b-low") == "discarded: the agent already runs it"


@then("qwen2b-low is discarded as beyond the shortlist of 1")
def beyond(ctx: Ctx) -> None:
    assert _discarded(ctx, "qwen2b-low") == "discarded: beyond the shortlist of 1"
    _, discarded = ctx.found
    assert [d.option for d in discarded].count("e4b-low") == 0


@given(
    "Dev's memory screened qwen2b-low with 6 wins and 1 loss and e4b-none with 1 win and 3 losses"
)
def dev_screened(ctx: Ctx) -> None:
    ctx.memories = [
        AgentMemory(
            agent="dev", store="airline",
            screened=(
                OptionScreen(option="qwen2b-low", label="Qwen3.5 2B", loop=1, wins=6, losses=1),
                OptionScreen(option="e4b-none", label="Gemma 4 E4B", loop=1, wins=1, losses=3),
            ),
        ),
        AgentMemory(agent="fatima", store="banking_knowledge"),
    ]  # fmt: skip


@when("the fixed shortlist of 2 is drawn for Fatima")
def fixed(ctx: Ctx) -> None:
    sizes = {"e4b-low": 4.0, "e4b-none": 4.0, "qwen2b-low": 2.0}
    ctx.found = fixed_shortlist(ctx.catalogue, sizes, ctx.memories, "fatima", 2)


@then("it is qwen2b-low, then e4b-low")
def fixed_order(ctx: Ctx) -> None:
    assert ctx.found == ("qwen2b-low", "e4b-low")


# --- B144.2 ----------------------------------------------------------------------------------


@given(parsers.parse("it is {now}"))
def it_is(ctx: Ctx, now: str) -> None:
    ctx.now = deadline_of(now)


@then(
    parsers.parse("a deadline of {until} is refused, naming the deadline and the 66 minutes needed")
)
def refused(ctx: Ctx, until: str) -> None:
    text = submission_refusal(ctx.now, until)
    assert text is not None
    assert until in text
    assert "need 66" in text
    assert "45 minutes" in text


@then(parsers.parse("a deadline of {until} is accepted"))
def accepted(ctx: Ctx, until: str) -> None:
    assert submission_refusal(ctx.now, until) is None


@then('a deadline of "tomorrow" is refused as not an ISO 8601 time')
def not_iso(ctx: Ctx) -> None:
    text = submission_refusal(ctx.now, "tomorrow")
    assert text is not None
    assert "ISO 8601" in text


# --- B144.16 ---------------------------------------------------------------------------------


@given("a run of the processes where Jun failed twice and Dev once, and the others passed")
def jun_dev(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey("shopping_trip",
                 _visit("retail", "gus", "fail", "jun", number=1, seats=("gus", "jun")),
                 _visit("airline", "dev", "fail", "dev", number=2, seconds=900,
                        kind="wrong_write")),
        _journey("cancelled_trip", _visit("airline", "dev", "pass", number=3, seconds=900),
                 _visit("retail", "gus", "fail", "jun", number=4, seats=("gus", "jun")),
                 _visit("banking_knowledge", "fatima", "pass", number=5, seconds=600)),
        _journey("travel_abroad", _visit("airline", "dev", "pass", number=6, seconds=900),
                 _visit("telecom", "kai", "pass", number=7, seconds=400)),
    ]  # fmt: skip


@given("a run of the processes where every visit passed")
def all_passed(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey("shopping_trip", _visit("retail", "gus", "pass", number=1, seats=("gus", "jun")),
                 _visit("airline", "dev", "pass", number=2)),
        _journey("travel_abroad", _visit("telecom", "kai", "pass", number=3),
                 _visit("banking_knowledge", "fatima", "pass", number=4)),
    ]  # fmt: skip


@when("the memory is folded with no loop yet")
def no_loop(ctx: Ctx) -> None:
    _fold(ctx)


@when("the memory is folded with no loop yet and Jun has no decision it got right to guard")
def no_loop_unguarded(ctx: Ctx) -> None:
    _fold(ctx, unguarded=("jun",))


@then("Jun is set aside, with no decision it got right to guard, and Dev is next")
def jun_unguarded(ctx: Ctx) -> None:
    jun = _memory(ctx, "jun")
    assert jun.status == "unguarded"
    assert jun.status_text == "set aside: no decision it got right to guard"
    assert ctx.memory is not None
    assert ctx.memory.next == "dev"
    assert ctx.journeys is not None
    ranks, chosen, _ = rank_open(ctx.journeys, ctx.memory.agents)
    assert chosen == "dev"
    assert next(r for r in ranks if r.agent == "jun").set_aside


def _tried(ctx: Ctx, agent: str, outcome: str = "not adopted") -> tuple[LayerTried, ...]:
    keys = failure_keys(ctx.journeys, agent)
    return tuple(
        LayerTried(layer=layer, loop=ctx.loops + 1, failures=keys, outcome=outcome)
        for layer in ("prompt", "harness", "environment")
    )


@when(
    "Jun's loop settled its model and tried the context, harness and environment steps at its "
    "failures"
)
def jun_loop(ctx: Ctx) -> None:
    _fold(
        ctx,
        LoopSeen(
            loop=ctx.loops + 1, agent="jun", store="retail",
            failures=failure_keys(ctx.journeys, "jun"), settled="kept", tried=_tried(ctx, "jun"),
            option_label="Qwen3.5 4B, low reasoning",
        ),
    )  # fmt: skip


@when("Dev's loop settled its model and found its failure point unmeasurable")
def dev_loop(ctx: Ctx) -> None:
    keys = failure_keys(ctx.journeys, "dev")
    marked = tuple(point_key(p) for p in failure_points(ctx.journeys, "dev"))
    _fold(
        ctx,
        LoopSeen(
            loop=ctx.loops + 1, agent="dev", store="airline", failures=keys, settled="adopted",
            option="e4b-low", option_label="Gemma 4 E4B, low reasoning",
            tried=(LayerTried(layer="prompt", loop=ctx.loops + 1, failures=keys,
                              outcome="new resolve instructions, not adopted"),),
            unmeasurable=marked, unmeasurable_failures=keys,
        ),
    )  # fmt: skip


@when("every agent's loop settled its model")
def all_settled(ctx: Ctx) -> None:
    for agent, store in STORES.items():
        _fold(ctx, LoopSeen(loop=ctx.loops + 1, agent=agent, store=store, settled="kept"))


@when("the next run of the processes fails Jun at another kind of decision")
def jun_again(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey("shopping_trip",
                 _visit("retail", "gus", "fail", "jun", number=11, seats=("gus", "jun"),
                        kind="wrong_write"),
                 _visit("airline", "dev", "fail", "dev", number=12, seconds=900,
                        kind="wrong_write")),
    ]  # fmt: skip
    _fold(ctx)


@then(
    "Jun is open with the models, context, harness and environment steps not yet tried, and it is "
    "next"
)
def jun_open(ctx: Ctx) -> None:
    jun = _memory(ctx, "jun")
    assert jun.status == "open"
    assert jun.status_text == (
        "open: the models step, the context step, the harness step, the environment step not yet "
        "tried at its 2 located failures"
    )
    assert ctx.memory is not None
    assert ctx.memory.next == "jun"


@then("Kai, without a located failure and with its model not settled, is open")
def kai_open(ctx: Ctx) -> None:
    kai = _memory(ctx, "kai")
    assert kai.status == "open"
    assert "no located failure" in kai.status_text


@then("Jun is done: every layer tried at its failures, and Dev is next")
def jun_done(ctx: Ctx) -> None:
    jun = _memory(ctx, "jun")
    assert jun.status == "done"
    assert jun.status_text == "done: every layer tried at its failures"
    assert jun.settled_loop == 1
    assert jun.settled_how == "kept"
    assert ctx.memory is not None
    assert ctx.memory.next == "dev"


@then("Dev is not measurable at its failures and set aside in the ranking with that status")
def dev_unmeasurable(ctx: Ctx) -> None:
    dev = _memory(ctx, "dev")
    assert dev.status == "not_measurable"
    assert ctx.memory is not None
    ranks, chosen, _ = rank_open(ctx.journeys, ctx.memory.agents)
    rank = next(r for r in ranks if r.agent == "dev")
    assert rank.set_aside
    assert rank.why.startswith("not measurable at its failures")
    assert chosen == "jun"


@then("its unmeasurable points are remembered by their point keys")
def remembered(ctx: Ctx) -> None:
    dev = _memory(ctx, "dev")
    assert dev.unmeasurable == tuple(point_key(p) for p in failure_points(ctx.journeys, "dev"))


@then(
    "Jun is open again with the context, harness and environment steps not yet tried, its model "
    "settled"
)
def jun_open_again(ctx: Ctx) -> None:
    jun = _memory(ctx, "jun")
    assert jun.status == "open"
    assert "the models step" not in jun.status_text
    assert "the context step, the harness step, the environment step" in jun.status_text
    assert jun.settled_loop == 1


@then("no agent is chosen and the reason says no agent is open")
def none_open(ctx: Ctx) -> None:
    assert ctx.memory is not None
    assert ctx.memory.next is None
    _, chosen, reason = rank_open(ctx.journeys, ctx.memory.agents)
    assert chosen is None
    assert reason.startswith("no agent is open")


# --- B144.17, B144.18 ------------------------------------------------------------------------


def _history(*adopted: bool, minutes: tuple[float, ...] = ()) -> list[AgentLoopFinished]:
    return [
        AgentLoopFinished(
            loop=n + 1,
            agent="jun",
            store="retail",
            finding="f",
            nothing_adopted=not a,
            minutes=minutes[n] if n < len(minutes) else 30.0,
        )
        for n, a in enumerate(adopted)
    ]


@when("Jun's loop and Dev's loop each tried every layer at their failures and adopted nothing")
def both_tried(ctx: Ctx) -> None:
    for agent, store in (("jun", "retail"), ("dev", "airline")):
        _fold(
            ctx,
            LoopSeen(
                loop=ctx.loops + 1, agent=agent, store=store,
                failures=failure_keys(ctx.journeys, agent), settled="kept",
                tried=_tried(ctx, agent),
            ),
        )  # fmt: skip


@then(
    "neither is open and the next open agent is chosen, without a stop for loops that adopted "
    "nothing"
)
def next_open(ctx: Ctx) -> None:
    assert ctx.memory is not None
    assert _memory(ctx, "jun").status == "done"
    assert _memory(ctx, "dev").status == "done"
    _, chosen, _ = rank_open(ctx.journeys, ctx.memory.agents)
    assert chosen not in (None, "jun", "dev")
    assert ctx.memory.next == chosen


@then("the guard of a history without a loop is 90 minutes")
def guard_default() -> None:
    assert guard_minutes(()) == 90.0


@then(
    "the guard of adopting loops of 62 and 78 minutes and one of 120 that adopted nothing is 120 "
    "minutes"
)
def guard_measured() -> None:
    # Note 144 §9: every loop now has an environment step and up to three asks a step, so a
    # loop that adopts nothing can be the longest.
    assert guard_minutes(_history(True, True, False, minutes=(62.0, 78.0, 120.0))) == 120.0


@then("at 03:00 a loop with a guard of 78 fits a deadline of 04:53 but not one of 04:52")
def fits() -> None:
    now = datetime.fromisoformat("2026-10-27T03:00:00+00:00").timestamp()
    assert loop_fits(now, deadline_of("2026-10-27T04:53:00Z"), 78.0)
    assert not loop_fits(now, deadline_of("2026-10-27T04:52:00Z"), 78.0)


# --- B144.15 ---------------------------------------------------------------------------------


@when("a loop's harness step refused a plugin, and another's did too")
def refused_plugins(ctx: Ctx) -> None:
    _fold(ctx, LoopSeen(loop=1, agent="jun", store="retail", refused_plugins=1))
    assert ctx.memory is not None
    assert not ctx.memory.plugin_route_closed
    _fold(ctx, LoopSeen(loop=2, agent="dev", store="airline", refused_plugins=1))


@then("the memory counts 2 refused plugins and the plugin route is closed")
def closed(ctx: Ctx) -> None:
    assert ctx.memory is not None
    assert ctx.memory.refused_plugins == 2
    assert ctx.memory.plugin_route_closed


# --- B144.20 ---------------------------------------------------------------------------------


@then(
    "Dev's memory in words says its model was settled in learning loop 1, the context step's try "
    "at its failure and the unmeasurable points"
)
def in_words(ctx: Ctx) -> None:
    lines = memory_lines(_memory(ctx, "dev"))
    assert lines[0] == (
        "Dev's model: Gemma 4 E4B, low reasoning, settled in learning loop 1 (adopted); it is "
        "not screened again."
    )
    assert lines[1] == (
        "Dev, learning loop 1, the context step at the shopping trip at the Airline, a wrong "
        "write: new resolve instructions, not adopted."
    )
    assert lines[2].startswith("Not measurable at one decision (1 failure point): airline-dev-")


# --- B144.4 ----------------------------------------------------------------------------------


def _manifest() -> ModelsManifest:
    root = ROOT / "examples" / "commerce-demo"
    return ModelsManifest.model_validate(
        yaml.safe_load((root / "models.yaml").read_text(encoding="utf-8"))
    )


@then(
    "a model layer with catalogue profile, shortlist 2 and leave_out e2b-none and e2b-low "
    "resolves to every other option the profile declares but its own route"
)
def catalogue_profile() -> None:
    spec = {
        "version": 0, "kind": "layers", "profile": "workstation_fast", "subject": "scenarios",
        "seeds": [0], "chain": True, "budget": {"tokens": 1000},
        "layers": {"model": {
            "baseline": {"model": "qwen3.5:4b-16k", "reasoning": "low"},
            "catalogue": "profile", "shortlist": 2, "leave_out": ["e2b-none", "e2b-low"],
        }},
    }  # fmt: skip
    found = resolve_choices(spec, _manifest(), "workstation_fast", "x.yaml")
    assert isinstance(found, Resolved), found
    loaded = LabSpec.model_validate(found.data)
    model = loaded.layers.model
    assert model is not None
    assert model.options == ("qwen2b-none", "qwen2b-low", "qwen4b-none", "e4b-none", "e4b-low")
    assert model.from_profile
    assert model.shortlist_size == 2
    assert model.leave_out == ("e2b-none", "e2b-low")
    assert {a.option for a in found.arms} == {None, *model.options}
    # Item 11 of the build: the serving plan reaches every catalogue option's server.
    from habitat_core.serving import Arm, ExperimentArms, experiment_arms

    served = experiment_arms(spec, _manifest(), "workstation_fast", "x.yaml")
    assert isinstance(served, ExperimentArms), served
    assert list(served.arms) == [Arm(), *(Arm(option=o) for o in model.options)]


@then("a model layer with a shortlist but no catalogue is refused")
def shortlist_without_catalogue() -> None:
    with pytest.raises(ValidationError):
        ModelLayerSpec.model_validate({"options": ["e4b-low"], "shortlist": 2})
    with pytest.raises(ValidationError):
        ModelLayerSpec.model_validate({"options": []})
    assert ModelLayerSpec.model_validate({"options": ["e4b-low"]}).model_dump(mode="json") == {
        "options": ["e4b-low"]
    }


@then("a scenarios spec with checkpoint final plays no checkpoint every fourth loop")
def checkpoint_final() -> None:
    base: dict[str, Any] = {
        "version": 0, "kind": "layers", "seeds": [0], "budget": {"tokens": 1000},
        "layers": {"model": {"options": ["e4b-low"]}}, "subject": "scenarios", "chain": True,
    }  # fmt: skip
    final = LabSpec.model_validate({**base, "checkpoint": "final"})
    assert final.checkpoint_final
    assert not final.checkpoint_on
    every = LabSpec.model_validate({**base, "checkpoint": True})
    assert every.checkpoint_on
    assert not every.checkpoint_final


# --- Design note 154 §3 (B154.5, B154.6, B154.19) ---------------------------------------------


def _dev_again(ctx: Ctx, number: int) -> list[JourneyRecord]:
    return [
        _journey("shopping_trip",
                 _visit("retail", "gus", "fail", "jun", number=number, seats=("gus", "jun")),
                 _visit("airline", "dev", "fail", "dev", number=number + 1, seconds=900,
                        kind="wrong_write")),
    ]  # fmt: skip


@when("a later loop's screen answered right at Dev's failure in a new run of the processes")
def dev_measured(ctx: Ctx) -> None:
    ctx.journeys = _dev_again(ctx, 31)
    keys = failure_keys(ctx.journeys, "dev")
    _fold(
        ctx,
        LoopSeen(
            loop=ctx.loops + 1, agent="dev", store="airline", failures=keys,
            measured_failures=keys,
        ),
    )  # fmt: skip


@then("Dev is open again")
def dev_open(ctx: Ctx) -> None:
    dev = _memory(ctx, "dev")
    assert dev.status == "open", dev.status_text
    assert dev.unmeasurable_failures == ()


@when("the next run of the processes fails Dev at the same decision in a new visit")
def dev_same(ctx: Ctx) -> None:
    ctx.journeys = _dev_again(ctx, 21)
    _fold(ctx)


@then("its unmeasurable failures are remembered by their failure keys")
def remembered_keys(ctx: Ctx) -> None:
    dev = _memory(ctx, "dev")
    assert dev.unmeasurable_failures == ("shopping_trip/airline/wrong_write",)


@given("a run of the processes where only Dev failed")
def only_dev(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey("shopping_trip", _visit("retail", "gus", "pass", number=1, seats=("gus", "jun")),
                 _visit("airline", "dev", "fail", "dev", number=2, kind="wrong_write")),
        _journey("travel_abroad", _visit("telecom", "kai", "pass", number=3),
                 _visit("banking_knowledge", "fatima", "pass", number=4)),
    ]  # fmt: skip


@when(
    "every other agent's loop settled its model, and Dev's loop found its failure point "
    "unmeasurable"
)
def others_settled_dev_not(ctx: Ctx) -> None:
    for agent, store in STORES.items():
        if agent != "dev":
            _fold(ctx, LoopSeen(loop=ctx.loops + 1, agent=agent, store=store, settled="kept"))
    dev_loop(ctx)


@then("no agent is chosen and the reason says nothing is measurable")
def nothing_measurable(ctx: Ctx) -> None:
    assert ctx.memory is not None
    assert ctx.memory.next is None
    _, chosen, reason = rank_open(ctx.journeys, ctx.memory.agents)
    assert chosen is None
    assert reason == NOTHING_MEASURABLE


# --- Design note 155 (B155.5, B155.6): measured from the answers --------------------------------


def _blind_answer(right: int = 0) -> PointAnswers:
    good: ActionClass = "expected_write"
    bad: ActionClass = "wrong_write"
    return PointAnswers(
        point=0, asks=10, start_right=right, candidate_right=0,
        start_classes=(good,) * right + (bad,) * (10 - right), candidate_classes=(bad,) * 10,
    )  # fmt: skip


@when(
    "Dev's models step found no arm right at its failure point and no writing step screened there"
)
def dev_models_only(ctx: Ctx) -> None:
    points = failure_points(ctx.journeys, "dev")
    ctx.found = failure_measures(
        ctx.journeys, "dev", screen_step(points, [(_blind_answer(),)], "model", least=10)
    )


@when(
    "Dev's models step found no arm right at its failure point and its context step found the "
    "start right there once"
)
def dev_context_right(ctx: Ctx) -> None:
    points = failure_points(ctx.journeys, "dev")
    verdicts = (
        *screen_step(points, [(_blind_answer(),)], "model", least=10),
        *screen_step(points, [(_blind_answer(1),)], "prompt", least=10),
    )
    ctx.found = failure_measures(ctx.journeys, "dev", verdicts)


@then("Dev's failure is neither measured nor remembered as not measurable")
def dev_neither(ctx: Ctx) -> None:
    assert ctx.found == ((), ())


@then("Dev's failure is measured and not remembered as not measurable")
def dev_measured_now(ctx: Ctx) -> None:
    unmeasured, measured = ctx.found
    assert unmeasured == ()
    assert measured == failure_keys(ctx.journeys, "dev")


@then(
    "at 03:00 a loop with a guard of 78 and a final checkpoint played 3 times fits a deadline of "
    "06:03 but not one of 06:02"
)
def fits_with_plays() -> None:
    now = datetime.fromisoformat("2026-10-27T03:00:00+00:00").timestamp()
    assert loop_fits(now, deadline_of("2026-10-27T06:03:00Z"), 78.0, final=105.0)
    assert not loop_fits(now, deadline_of("2026-10-27T06:02:00Z"), 78.0, final=105.0)


@then("the deadline's words name the final checkpoint's 105 minutes")
def words_with_plays() -> None:
    now = datetime.fromisoformat("2026-10-27T03:00:00+00:00").timestamp()
    said = deadline_text(now, "2026-10-27T06:02:00Z", 78.0, final=105.0)
    assert "the final checkpoint (105) need 183" in said, said
