"""Properties of the overview, the timeline and the frontier (B055.3, B055.8, B056.4)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.events import Layer, Log
from habitat_core.history import history
from habitat_core.overview import overview
from habitat_core.races import FrontierPoint, dominated, frontier_of
from habitat_core.registry import active_artefact, registry
from habitat_core.state import check
from tests import layer_logs as lg

# Note 121: the owned model's layer is gone; the overview and the registry hold two layers.
LAYERS: tuple[Layer, ...] = ("context", "harness")
Step = tuple[str, Layer]  # (action, layer): improve, reject, rollback


def build(steps: list[Step]) -> Log:
    """A valid run: seeds on every layer, then improvements, rejections and rollbacks."""
    log = lg.started()
    for layer in LAYERS:
        log = lg.seed(log, "ava", layer)
    promoted: dict[str, list[str]] = {layer: [lg.art(layer, "ava", 1)] for layer in LAYERS}
    active = {layer: lg.art(layer, "ava", 1) for layer in LAYERS}
    made = dict.fromkeys(LAYERS, 1)
    for action, layer in steps:
        made[layer] += 1
        if action == "improve":
            log, new = lg.improve(log, "ava", layer, active[layer], made[layer])
            promoted[layer].append(new)
            active[layer] = new
        elif action == "reject":
            cand = lg.art(layer, "ava", made[layer])
            log = lg.propose(log, "ava", layer, cand, active[layer])
            log = lg.decide(log, "ava", layer, cand, active[layer], "reject")
        else:
            earlier = [a for a in promoted[layer] if a != active[layer]]
            if earlier:
                log = lg.roll_back(log, "ava", layer, active[layer], earlier[0])
                active[layer] = earlier[0]
    return log


steps_strategy = st.lists(
    st.tuples(st.sampled_from(["improve", "reject", "rollback"]), st.sampled_from(LAYERS)),
    max_size=12,
)


@settings(max_examples=60, deadline=None)
@given(steps_strategy)
def test_rings_equal_the_registry_and_versions_follow_first_promotion(steps: list[Step]) -> None:
    """B055.3: every ring is the registry's active artefact; its version is the position
    among distinct promoted artefacts."""
    log = build(steps)
    assert check(log) == ()
    found = registry(log)
    (ava,) = (a for a in overview(log).agents if a.agent == "ava")
    for layer in LAYERS:
        ring = next(r for r in ava.rings if r.layer == layer)
        assert ring.artefact == active_artefact(found, "ava", layer)
        order: list[str] = []
        for h in found.history:
            if (h.agent, h.layer, h.kind) == (
                "ava",
                ring.layer,
                "promote",
            ) and h.artefact not in order:
                order.append(h.artefact)
        assert ring.artefact is not None
        assert ring.version == order.index(ring.artefact) + 1


@settings(max_examples=60, deadline=None)
@given(steps_strategy)
def test_timeline_segments_follow_and_marks_match_decisions(steps: list[Step]) -> None:
    """B055.8: segments follow each other in log order; one mark per decision event."""
    log = build(steps)
    view = history(log)
    for lane in view.lanes:
        for before, after in zip(lane.segments, lane.segments[1:], strict=False):
            assert before.end == after.start
            assert before.start < after.start
    marks = sorted(m.seq for lane in view.lanes for m in lane.marks)
    expected = sorted(
        e.seq
        for e in log
        if e.payload.type in ("ArtefactPromoted", "RolledBack", "PromotionDeclined")
        or (e.payload.type == "GateDecided" and e.payload.outcome in ("reject", "hold"))
    )
    assert marks == expected


def _point(agent: int, cost: int, success: float) -> FrontierPoint:
    return FrontierPoint(
        agent=f"a{agent}", epoch=0, start=0, end=None, episodes=10, passed=round(success * 10),
        success=success, measured=10, tokens_per_task=float(cost), owned=False,
    )  # fmt: skip


@settings(max_examples=200, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(100, 5000), st.sampled_from([i / 10 for i in range(11)])),
        min_size=1,
        max_size=8,
    )
)
def test_the_frontier_is_exactly_the_undominated_points(raw: list[tuple[int, float]]) -> None:
    """B056.4: no point on the frontier is dominated; every point off it is dominated by one
    on it."""
    points = tuple(_point(i, cost, success) for i, (cost, success) in enumerate(raw))
    on = set(frontier_of(points))
    for p in points:
        if p.agent in on:
            assert not dominated(p, points)
        else:
            assert dominated(p, [q for q in points if q.agent in on])
