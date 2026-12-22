"""Properties of the verification map on drawn episodes (design note 145 §3, B145.16 to
B145.18)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.verification import exact_upper, recommend, verification_map
from habitat_core.verification_types import (
    DecisionFailed,
    DecisionKind,
    DecisionMade,
    EpisodeFlags,
    Flag,
    GradedEpisodeChecks,
    VerificationPolicy,
)

POLICY = VerificationPolicy.model_validate(
    {
        "version": 0,
        "risk_classes": {"reversible": {"tolerance": 0.1}, "irreversible": {"tolerance": 0.02}},
        "departments": {
            department: {
                "tools": {
                    "lookup": {"kind": "read", "risk": "reversible"},
                    "update": {"kind": "reversible_write", "risk": "reversible"},
                    "refund": {"kind": "irreversible_write", "risk": "irreversible"},
                    "transfer": {"kind": "hand_over", "risk": "reversible"},
                },
                "hand_over": "reversible",
                "final_reply": "reversible",
            }
            for department in ("finance", "operations")
        },
    }
)
KINDS: dict[str, DecisionKind] = {
    "lookup": "read",
    "update": "reversible_write",
    "refund": "irreversible_write",
    "transfer": "hand_over",
    "hand_over": "hand_over",
}
FLAGS: tuple[Flag, ...] = ("flagged", "quiet", "not_measured")
flag = st.sampled_from(FLAGS)


@st.composite
def episodes(draw: st.DrawFn, n: int) -> GradedEpisodeChecks:
    tools = draw(st.lists(st.sampled_from(sorted(KINDS)), max_size=4))
    decisions = (
        *(DecisionMade(kind=KINDS[tool], tool=tool, action=i + 1) for i, tool in enumerate(tools)),
        DecisionMade(kind="final_reply", action=len(tools) + 1),
    )
    passed = draw(st.booleans())
    failure: DecisionFailed | None = None
    if not passed and draw(st.booleans()):
        tool = draw(st.sampled_from(sorted(KINDS)))
        failure = DecisionFailed(kind=KINDS[tool], tool=tool, missing=draw(st.booleans()))
    return GradedEpisodeChecks(
        episode_id=f"ep-{n}",
        department=draw(st.sampled_from(("finance", "operations"))),
        agent="ana",
        passed=passed,
        decisions=decisions,
        failure=failure,
        flags=EpisodeFlags(
            programmatic=draw(flag),
            judge=draw(flag),
            person=draw(flag),
            programmatic_tools=tuple(draw(st.lists(st.sampled_from(sorted(KINDS)), max_size=2))),
            premature=draw(st.booleans()),
        ),
    )


runs = st.integers(min_value=0, max_value=40).flatmap(
    lambda size: st.tuples(*(episodes(n) for n in range(size)))
)


@settings(max_examples=60, deadline=None)
@given(found=runs, data=st.data())
def test_b145_16_the_same_episodes_in_any_order_give_the_same_map(
    found: tuple[GradedEpisodeChecks, ...], data: st.DataObject
) -> None:
    shuffled = data.draw(st.permutations(found))
    first = verification_map(found, POLICY, run="r", confidence=0.95)
    again = verification_map(shuffled, POLICY, run="r", confidence=0.95)
    assert first == again
    assert first.model_dump(mode="json") == again.model_dump(mode="json")


@settings(max_examples=60, deadline=None)
@given(found=runs)
def test_b145_16_counts_hold_together(found: tuple[GradedEpisodeChecks, ...]) -> None:
    drawn = verification_map(found, POLICY, run="r", confidence=0.95)
    assert drawn.episodes == len(found)
    assert sum(r.failures for r in drawn.rows) == sum(not e.passed for e in found)
    for row in drawn.rows:
        assert 0 <= row.failures <= row.decisions
        for tier in row.tiers:
            if not tier.measured:
                assert (tier.flagged, tier.failures, tier.missed_upper) == (None, None, None)
            else:
                assert tier.flagged is not None
                assert tier.failures is not None
                assert tier.flagged <= tier.failures <= row.failures


@given(
    decisions=st.integers(min_value=1, max_value=400),
    data=st.data(),
    confidence=st.sampled_from((0.9, 0.95, 0.99)),
)
def test_b145_16_the_exact_bound_covers_the_rate_and_grows_with_failures(
    decisions: int, data: st.DataObject, confidence: float
) -> None:
    failures = data.draw(st.integers(min_value=0, max_value=decisions))
    upper = exact_upper(failures, decisions, confidence)
    assert failures / decisions <= upper <= 1
    if failures < decisions:
        assert exact_upper(failures + 1, decisions, confidence) >= upper
    if failures == 0:
        # The closed form at zero failures.
        assert abs(upper - (1 - ((1 - confidence) / 2) ** (1 / decisions))) < 1e-9


@given(decisions=st.integers(min_value=1, max_value=60))
def test_b145_17_too_few_decisions_err_towards_a_person(decisions: int) -> None:
    # At 2% and 95%, even no failure in fewer than 183 decisions bounds above the tolerance.
    assert recommend(decisions, 0, (), 0.02, 0.95) == "person_not_enough_evidence"
