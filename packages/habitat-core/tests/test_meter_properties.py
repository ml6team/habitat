"""Properties of the meter (design note 103): the fold does not depend on order or on reading
a span twice (B103.7); the reading never counts low (B103.10)."""

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.meter import UsageRecord, Work, fold, parse_tag, reading
from habitat_core.workspace import PricesManifest

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
PRICES = PricesManifest.model_validate(
    {
        "version": 0,
        "per_tokens": 1_000_000,
        "retrieved": "2026-10-15",
        "source": "https://example.com/prices",
        "models": {"m": {"input": 0.3, "cached_input": 0.03, "output": 2.5}},
    }
)

tags = st.one_of(
    st.none(),
    st.builds(
        lambda a, w, e: f"run-{a}/w{w}/ep{e}",
        st.integers(0, 2),
        st.integers(0, 2),
        st.integers(0, 4),
    ),
)


@st.composite
def records(draw: st.DrawFn) -> list[UsageRecord]:
    n = draw(st.integers(0, 40))
    found: list[UsageRecord] = []
    for i in range(n):
        tag = draw(tags)
        input_tokens = draw(st.integers(0, 100_000))
        found.append(
            UsageRecord(
                tag=parse_tag(tag),
                raw_tag=tag,
                role=draw(st.sampled_from(["agent.ava.resolve", "customer.retail", "judge.q"])),
                model=draw(st.sampled_from(["m", "unpriced"])),
                status=draw(st.sampled_from([200, 200, 429, 403])),
                end=NOW,
                input_tokens=input_tokens,
                cached_input_tokens=draw(st.integers(0, input_tokens)),
                output_tokens=draw(st.integers(0, 10_000)),
                span=f"s{i}",
            )
        )
    return found


@settings(max_examples=200, deadline=None)
@given(found=records(), order=st.randoms(use_true_random=False))
def test_the_fold_ignores_order_and_spans_read_twice(found: list[UsageRecord], order) -> None:  # type: ignore[no-untyped-def]
    shuffled = list(found)
    order.shuffle(shuffled)
    assert fold(found, PRICES) == fold(shuffled, PRICES) == fold([*found, *found], PRICES)
    metered = fold(found, PRICES)
    for account in metered.accounts():
        total = metered.account(account)
        assert total.calls == sum(1 for r in found if r.tag and r.tag.account == account)


@settings(max_examples=200, deadline=None)
@given(
    found=records(),
    estimate=st.floats(0, 1),
    archive=st.floats(0, 1),
    ago=st.integers(0, 60),
    state=st.sampled_from(["running", "finished", "failed"]),
)
def test_the_reading_never_counts_low(  # type: ignore[no-untyped-def]
    found: list[UsageRecord], estimate: float, archive: float, ago: int, state
) -> None:
    metered = fold(found, PRICES)
    work = Work(
        account="run-0",
        work="w0",
        episode="ep0",
        state=state,
        ended=NOW - timedelta(seconds=ago),
        estimate_usd=estimate,
        archive_usd=archive,
        archive_calls={"agent": 1},
    )
    read = reading(metered, (work,), now=NOW, settle=15)
    recorded = metered.total(metered.select(episode="ep0")).usd or 0.0
    assert read.episode_usd("ep0") >= recorded - 1e-9
    if state == "running":
        assert read.episode_usd("ep0") >= estimate - 1e-9
    if state == "failed" and ago < 15:
        assert read.episode_usd("ep0") >= estimate - 1e-9
    assert read.total_usd >= (sum(r.totals.usd or 0.0 for r in metered.rows)) - 1e-6
