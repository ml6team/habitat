"""Step definitions for features/overview.feature (design note 055)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.environment import variant_id
from habitat_core.events import Log
from habitat_core.history import TimelineView, history
from habitat_core.overview import AgentOverview, OverviewView, Ring, overview
from habitat_core.registry import active_artefact, registry
from habitat_core.state import check
from tests import layer_logs as lg

scenarios("overview.feature")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.view: OverviewView | None = None
        self.views: list[OverviewView] = []
        self.timeline: TimelineView | None = None
        self.arts: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def agent_of(view: OverviewView, agent: str) -> AgentOverview:
    return next(a for a in view.agents if a.agent == agent)


def ring(view: OverviewView, agent: str, layer: str) -> Ring:
    return next(r for r in agent_of(view, agent).rings if r.layer == layer)


# --- Givens -----------------------------------------------------------------------------------


@given(parsers.parse('a run in which "{agent}" has its seed context active'))
def seed_context(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")


@given("a context candidate the gate recommended in supervised mode")
def recommended(ctx: Ctx) -> None:
    seed, cand = lg.art("context", "ava", 1), lg.art("context", "ava", 2)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, seed)
    ctx.log = lg.decide(ctx.log, "ava", "context", cand, seed, "promote")


@given("a second context candidate the gate held")
def held(ctx: Ctx) -> None:
    seed, cand = lg.art("context", "ava", 1), lg.art("context", "ava", 3)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, seed)
    ctx.log = lg.decide(ctx.log, "ava", "context", cand, seed, "hold", mode="autonomous")


@given("a third context candidate the gate rejected")
def rejected(ctx: Ctx) -> None:
    seed, cand = lg.art("context", "ava", 1), lg.art("context", "ava", 4)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, seed)
    ctx.log = lg.decide(ctx.log, "ava", "context", cand, seed, "reject")
    assert check(ctx.log) == ()


@given(parsers.parse('a run in which "{agent}" has its seed context, harness and model active'))
def seeds_everywhere(ctx: Ctx, agent: str) -> None:
    for layer in ("context", "harness", "model"):
        ctx.log = lg.seed(ctx.log, agent, layer)


@given("a person promoted a new context, then a new harness, then a new model")
def promoted_each(ctx: Ctx) -> None:
    for layer in ("context", "harness", "model"):
        ctx.log, ctx.arts[layer] = lg.improve(ctx.log, "ava", layer, lg.art(layer, "ava", 1), 2)


@given("a person rolled the context back to its seed")
def rolled_back(ctx: Ctx) -> None:
    ctx.log = lg.roll_back(
        ctx.log, "ava", "context", ctx.arts["context"], lg.art("context", "ava", 1)
    )
    assert check(ctx.log) == ()


@given(parsers.parse('a run in which "{agent}" works at home in retail'))
def at_home(ctx: Ctx, agent: str) -> None:
    pass  # ava's first badge is retail in the factories' agents


@given("retail adopted a curriculum, then another, then the first again")
def adoptions(ctx: Ctx) -> None:
    first, second = lg.variant("retail", "1", 1), lg.variant("retail", "2", 2)
    ctx.log = lg.adoptable(lg.adoptable(ctx.log, "retail", first), "retail", second)
    a, b = (variant_id(first),), (variant_id(second),)
    ctx.log = lg.adopt(ctx.log, "retail", a, ())
    ctx.log = lg.adopt(ctx.log, "retail", (*a, *b), a)
    ctx.log = lg.adopt(ctx.log, "retail", a, (*a, *b))
    assert check(ctx.log) == ()


@given(parsers.parse('a run in which "{agent}" was promoted a new context at seq {seq:d}'))
def promoted_at(ctx: Ctx, agent: str, seq: int) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    seed = lg.art("context", agent, 1)
    ctx.log = lg.propose(ctx.log, agent, "context", lg.art("context", agent, 2), seed)
    while len(ctx.log) < seq - 1:
        ctx.log = lg.evaluate(ctx.log, agent, "context", lg.art("context", agent, 2), 1)
    ctx.log = lg.decide(ctx.log, agent, "context", lg.art("context", agent, 2), seed, "promote")
    ctx.log = lg.promote(ctx.log, agent, "context", lg.art("context", agent, 2), seed, seq - 1)
    assert ctx.log[seq].payload.type == "ArtefactPromoted"
    while len(ctx.log) < seq + 60:
        ctx.log = lg.evaluate(ctx.log, agent, "context", lg.art("context", agent, 2), 1)


@given(
    parsers.parse(
        'a run in which a person promoted a context for "{agent}" after sealed evidence of '
        "{candidate:f} against {incumbent:f}"
    )
)
def promoted_after_sealed(ctx: Ctx, agent: str, candidate: float, incumbent: float) -> None:
    for layer in ("context", "harness"):
        ctx.log = lg.seed(ctx.log, agent, layer)
    ctx.log, ctx.arts["context"] = lg.improve(
        ctx.log, agent, "context", lg.art("context", agent, 1), 2,
        evidence=lg.sealed(candidate, incumbent),
    )  # fmt: skip


@given(
    parsers.parse(
        'a run in which the improver "{kind}" has a seed configuration and a promoted successor'
    )
)
def improver_config(ctx: Ctx, kind: str) -> None:
    ctx.log = lg.seed(ctx.log, kind, "improver")
    ctx.log, _ = lg.improve(ctx.log, kind, "improver", lg.art("improver", kind, 1), 2)


@given(
    "a run with a seed, two promotions, a gate rejection, a decline, a hold, a rollback and an "
    "adoption"
)
def everything(ctx: Ctx) -> None:
    log = lg.seed(ctx.log, "ava", "context")
    seed = lg.art("context", "ava", 1)
    log, first = lg.improve(log, "ava", "context", seed, 2)
    log = lg.seed(log, "ava", "harness")
    log, _ = lg.improve(log, "ava", "harness", lg.art("harness", "ava", 1), 2)
    rejected = lg.art("context", "ava", 3)
    log = lg.propose(log, "ava", "context", rejected, first)
    log = lg.decide(log, "ava", "context", rejected, first, "reject")
    declined = lg.art("context", "ava", 4)
    log = lg.propose(log, "ava", "context", declined, first)
    log = lg.decide(log, "ava", "context", declined, first, "promote")
    log = lg.decline(log, "ava", "context", declined, lg.last_seq(log))
    held_ = lg.art("context", "ava", 5)
    log = lg.propose(log, "ava", "context", held_, first)
    log = lg.decide(log, "ava", "context", held_, first, "hold", mode="autonomous")
    log = lg.roll_back(log, "ava", "context", first, seed)
    found = lg.variant("retail", "1", 1)
    log = lg.adoptable(log, "retail", found)
    log = lg.adopt(log, "retail", (variant_id(found),), ())
    assert check(log) == ()
    ctx.log = log


# --- Whens --------------------------------------------------------------------------------------


@when("the overview is projected")
def project(ctx: Ctx) -> None:
    ctx.view = overview(ctx.log)


@when("the overview is projected at each adoption")
def project_each(ctx: Ctx) -> None:
    seqs = [e.seq for e in ctx.log if e.payload.type == "EnvironmentAdopted"]
    ctx.views = [overview(ctx.log, at=s) for s in seqs]
    ctx.views.insert(0, overview(ctx.log, at=seqs[0] - 1))


@when(parsers.parse("the overview is projected at seq {at:d}"))
def project_at(ctx: Ctx, at: int) -> None:
    ctx.view = overview(ctx.log, at=at)


@when(parsers.parse('a person then promotes a new harness for "{agent}"'))
def then_harness(ctx: Ctx, agent: str) -> None:
    ctx.log, _ = lg.improve(ctx.log, agent, "harness", lg.art("harness", agent, 1), 2)


@when("the timeline is projected")
def project_timeline(ctx: Ctx) -> None:
    ctx.timeline = history(ctx.log)


# --- Thens --------------------------------------------------------------------------------------


@then(parsers.parse('the context ring of "{agent}" shows version {version:d}'))
def context_version(ctx: Ctx, agent: str, version: int) -> None:
    assert ctx.view is not None
    assert ring(ctx.view, agent, "context").version == version


@then(
    parsers.parse('the context ring of "{agent}" shows {count:d} candidates waiting for a person')
)
def waiting(ctx: Ctx, agent: str, count: int) -> None:
    assert ctx.view is not None
    assert ring(ctx.view, agent, "context").waiting == count


@then(
    parsers.parse(
        "every ring's artefact of \"{agent}\" equals the registry's active artefact for its layer"
    )
)
def rings_follow_registry(ctx: Ctx, agent: str) -> None:
    assert ctx.view is not None
    found = registry(ctx.log)
    for layer in ("context", "harness"):
        assert ring(ctx.view, agent, layer).artefact == active_artefact(found, agent, layer)


@then(
    parsers.parse(
        'the rings of "{agent}" show harness "{harness}" and context "{context}", and no model '
        "ring (note 121)"
    )
)
def ring_labels(ctx: Ctx, agent: str, harness: str, context: str) -> None:
    assert ctx.view is not None
    labels = {r.layer: r.label for r in agent_of(ctx.view, agent).rings}
    assert (labels["harness"], labels["context"]) == (harness, context)
    assert "model" not in labels
    assert all(r.layer != "model" for r in ctx.view.others)


@then(parsers.parse('the {layer} ring of "{agent}" has no artefact and says "{note}"'))
def empty_ring(ctx: Ctx, layer: str, agent: str, note: str) -> None:
    assert ctx.view is not None
    found = ring(ctx.view, agent, layer)
    assert (found.artefact, found.note) == (None, note)


@then(parsers.parse('the environment ring of "{agent}" shows "{a}", "{b}", "{c}" and "{d}"'))
def environment_labels(ctx: Ctx, agent: str, a: str, b: str, c: str, d: str) -> None:
    labels = [ring(view, agent, "environment").label for view in ctx.views]
    assert labels == [a, b, c, d]


@then(parsers.parse('the context ring of "{agent}" pulses: {pulses}'))
def pulses(ctx: Ctx, agent: str, pulses: str) -> None:
    assert ctx.view is not None
    assert ring(ctx.view, agent, "context").pulse is (pulses == "yes")


@then(parsers.parse('the sealed rate of "{agent}" is {rate:f} and it is {stale}'))
def sealed_rate(ctx: Ctx, agent: str, rate: float, stale: str) -> None:
    ctx.view = overview(ctx.log)
    found = agent_of(ctx.view, agent).sealed
    assert found is not None
    assert found.rate == pytest.approx(rate)
    assert found.stale is (stale == "stale")


@then(parsers.parse('the other layers show "{owner}" on layer "{layer}" at version {version:d}'))
def other_layers(ctx: Ctx, owner: str, layer: str, version: int) -> None:
    assert ctx.view is not None
    found = next(r for r in ctx.view.others if (r.owner, r.layer) == (owner, layer))
    assert (found.version, found.label) == (version, f"i{version:02d}")


@then(parsers.parse('there is a lane for "{owner}" on layer "{layer}" with {count:d} segments'))
def lane_segments(ctx: Ctx, owner: str, layer: str, count: int) -> None:
    assert ctx.timeline is not None
    lane = next(x for x in ctx.timeline.lanes if (x.owner, x.layer) == (owner, layer))
    assert len(lane.segments) == count
    assert lane.owner_kind == "other"


@then("there is one mark per promotion, rejection, decline, hold, rollback and adoption")
def one_mark_each(ctx: Ctx) -> None:
    assert ctx.timeline is not None
    marks = sorted(m.seq for lane in ctx.timeline.lanes for m in lane.marks)
    types = {
        "ArtefactPromoted", "PromotionDeclined", "RolledBack", "EnvironmentAdopted",
    }  # fmt: skip
    expected = sorted(
        e.seq
        for e in ctx.log
        if e.payload.type in types
        or (e.payload.type == "GateDecided" and e.payload.outcome in ("reject", "hold"))
    )
    assert marks == expected
    kinds = sorted(m.kind for lane in ctx.timeline.lanes for m in lane.marks)
    assert kinds == sorted(
        ["seed", "promote", "seed", "promote", "reject", "decline", "hold", "rollback", "adopt"]
    )


@then("each lane's segments follow each other without overlapping")
def segments_follow(ctx: Ctx) -> None:
    assert ctx.timeline is not None
    for lane in ctx.timeline.lanes:
        for before, after in zip(lane.segments, lane.segments[1:], strict=False):
            assert before.end == after.start
            assert before.start < after.start
        if lane.segments:
            assert lane.segments[-1].end is None


# --- V4 (note 063) ----------------------------------------------------------------------------


@given("a context candidate proposed and never gated")
def proposed_only(ctx: Ctx) -> None:
    seed, cand = lg.art("context", "ava", 1), lg.art("context", "ava", 9)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, seed)


@then(parsers.parse('the context ring of "{agent}" shows {count:d} candidate proposed, not gated'))
def proposed_count(ctx: Ctx, agent: str, count: int) -> None:
    assert ctx.view is not None
    assert ring(ctx.view, agent, "context").proposed == count


# --- B055.9: who declined -----------------------------------------------------------------


@given(parsers.parse('a context candidate of "{agent}" the gate recommended, declined by {who}'))
def declined_by(ctx: Ctx, agent: str, who: str) -> None:
    from habitat_core.events import Actor, PersonRequested, PromotionDeclined

    log = lg.seed(ctx.log, agent, "context")
    candidate = lg.art("context", agent, 2)
    log = lg.propose(log, agent, "context", candidate, lg.art("context", agent, 1))
    log = lg.decide(log, agent, "context", candidate, lg.art("context", agent, 1), "promote")
    gate = lg.last_seq(log)
    requested = PersonRequested.model_validate(
        {"route": "gate", "loop": "in", "purpose": "decision", "reason": "supervised_gate",
         "subject": {"kind": "decision", "id": str(gate)},
         "answerers": ["human", "simulated_person"], "agent": agent, "layer": "context"}
    )  # fmt: skip
    log = lg.add(log, requested, lg.SYSTEM)
    actor = (
        Actor(kind="human", id="operator")
        if who == "a person"
        else Actor(kind="simulated_person", id="person.desk_reviewer")
    )
    declined = PromotionDeclined.model_validate(
        {"agent": agent, "layer": "context", "candidate": candidate, "gate": gate,
         "reason": "not now", "request": lg.last_seq(log)}
    )  # fmt: skip
    ctx.log = lg.add(log, declined, actor)
    assert not check(ctx.log), check(ctx.log)


@when("the overview and the timeline are projected")
def both_projected(ctx: Ctx) -> None:
    ctx.view = overview(ctx.log)
    ctx.timeline = history(ctx.log)


@then(parsers.parse("the overview's activity and the timeline's mark say \"{words}\""))
def says_who(ctx: Ctx, words: str) -> None:
    assert ctx.view is not None
    assert ctx.timeline is not None
    assert any(words in a.text for a in ctx.view.recent), [a.text for a in ctx.view.recent]
    marks = [m.text for lane in ctx.timeline.lanes for m in lane.marks]
    assert any(words in m for m in marks), marks
