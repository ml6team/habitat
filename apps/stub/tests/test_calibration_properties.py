"""Laws of the calibration recorder (design note 088): B088.6 as properties."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_stub.core.calibration import CallRecord, Read, apply, calibrate, spread
from habitat_stub.core.script import Sample, default_script


def key(sample: Sample) -> tuple[float, int, int]:
    return (sample.latency, sample.output_tokens, sample.reasoning_tokens)


ROLES = ("agent.ava.resolve", "agent.ava.triage", "customer.retail", "judge.quality")


@st.composite
def records(draw: st.DrawFn) -> CallRecord:
    status = draw(st.sampled_from((200, 200, 200, 429, 400)))
    if status != 200:
        return CallRecord(role=draw(st.sampled_from(ROLES)), status=status, seconds=0.1)
    output = draw(st.integers(0, 4000))
    inputs = draw(st.integers(1, 20_000))
    return CallRecord(
        role=draw(st.sampled_from(ROLES)),
        status=200,
        seconds=draw(st.floats(0, 30, allow_nan=False)),
        input_tokens=inputs,
        cached_input_tokens=draw(st.integers(0, inputs)),
        output_tokens=output,
        reasoning_tokens=draw(st.integers(0, output)),
        prompt_chars=draw(st.none() | st.integers(1, 80_000)),
    )


@settings(max_examples=60)
@given(st.lists(records(), max_size=60), st.randoms(use_true_random=False), st.integers(1, 16))
def test_b088_6_the_same_records_in_any_order_give_the_same_calibration(
    found: list[CallRecord], shuffler: object, limit: int
) -> None:
    shuffled = list(found)
    shuffler.shuffle(shuffled)  # type: ignore[attr-defined]
    first = calibrate(Read(records=tuple(found)), recorded="d", profile="fast", limit=limit)
    second = calibrate(Read(records=tuple(shuffled)), recorded="d", profile="fast", limit=limit)
    assert first == second
    for role in first.roles.values():
        assert len(role.samples) == min(role.calls, limit)
        assert role.calls + role.unmeasured + role.throttled + role.failed >= len(role.samples)


@settings(max_examples=60)
@given(st.lists(records(), max_size=60), st.integers(1, 32))
def test_b088_8_a_pool_never_exceeds_its_roles_samples(found: list[CallRecord], limit: int) -> None:
    calibration = calibrate(Read(records=tuple(found)), recorded="d", profile="fast", limit=limit)
    script = apply(default_script(), calibration, limit=limit)
    agents = [r for name, r in calibration.roles.items() if name.startswith("agent.")]
    pooled = script.models["stub-agent"].samples
    assert {key(s) for s in pooled} <= {key(s) for r in agents for s in r.samples}
    assert len(pooled) <= sum(len(r.samples) for r in agents)


@given(st.lists(st.integers(), max_size=200), st.integers(1, 50))
def test_spread_keeps_the_extremes_and_the_count(items: list[int], k: int) -> None:
    ordered = sorted(items)
    kept = spread(ordered, k)
    assert len(kept) == min(len(ordered), k)
    if ordered and k >= 2:
        assert kept[0] == ordered[0]
        assert kept[-1] == ordered[-1]
