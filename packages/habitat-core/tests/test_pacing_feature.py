"""Step definitions for features/pacing.feature (design note 069)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.pacing import Backoff, Pacing, Slots, admit, finish, opened, wait

scenarios("pacing.feature")


class Ctx:
    def __init__(self) -> None:
        self.pacing: Pacing | None = None
        self.slots: Slots | None = None
        self.refused = False
        self.backoff = Backoff()
        self.seconds = -1.0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def slots(ctx: Ctx) -> Slots:
    assert ctx.slots is not None
    return ctx.slots


@given(parsers.parse("a backend with {n:d} slots that starts at {start:d}"))
def backend(ctx: Ctx, n: int, start: int) -> None:
    ctx.pacing = Pacing(slots=n, ramp_from=start)
    ctx.slots = opened(ctx.pacing)


@given(
    parsers.parse(
        "a backend with {n:d} slots that starts at {start:d}, a throttle ceiling of "
        "{ceiling:g} and a window of {window:d}"
    )
)
def backend_with_window(ctx: Ctx, n: int, start: int, ceiling: float, window: int) -> None:
    ctx.pacing = Pacing(slots=n, ramp_from=start, throttle_ceiling=ceiling, window=window)
    ctx.slots = opened(ctx.pacing)


@given("a backend without pacing")
def unpaced(ctx: Ctx) -> None:
    ctx.pacing = None


@given(parsers.parse("{n:d} episodes are in flight"))
def in_flight(ctx: Ctx, n: int) -> None:
    for _ in range(n):
        admitted = admit(slots(ctx))
        assert admitted is not None
        ctx.slots = admitted


@when("another episode asks for a slot")
def ask(ctx: Ctx) -> None:
    admitted = admit(slots(ctx))
    ctx.refused = admitted is None
    if admitted is not None:
        ctx.slots = admitted


def _finish(ctx: Ctx, calls: int, throttled: int) -> None:
    admitted = admit(slots(ctx))
    ctx.slots = finish(admitted or slots(ctx), ctx.pacing, calls, throttled)


@when(parsers.parse("{n:d} episodes finish with no throttled call"))
@when(parsers.parse("{n:d} more episodes finish with no throttled call"))
def clean_episodes(ctx: Ctx, n: int) -> None:
    for _ in range(n):
        _finish(ctx, 10, 0)


@when(parsers.parse("an episode finishes with {throttled:d} of its {calls:d} calls throttled"))
def throttled_episode(ctx: Ctx, throttled: int, calls: int) -> None:
    _finish(ctx, calls, throttled)


@when(parsers.parse("{n:d} episodes finish with {throttled:d} of their {calls:d} calls throttled"))
def throttled_episodes(ctx: Ctx, n: int, throttled: int, calls: int) -> None:
    for _ in range(n):
        _finish(ctx, calls, throttled)


@when("its slots are opened")
def open_unpaced(ctx: Ctx) -> None:
    ctx.slots = opened(None)


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert ctx.refused


@then(parsers.parse("the limit is {limit:d}"))
def limit_is(ctx: Ctx, limit: int) -> None:
    assert slots(ctx).limit == limit


@then("the throttle window is empty")
def window_empty(ctx: Ctx) -> None:
    assert slots(ctx).window == ()


@then("the limit is 1 and it never grows")
def never_grows(ctx: Ctx) -> None:
    assert slots(ctx).limit == 1
    for _ in range(5):
        _finish(ctx, 10, 0)
        assert slots(ctx).limit == 1
    assert admit(admit(slots(ctx)) or slots(ctx)) is None


@given(
    parsers.parse(
        "a backoff with base {base:g}, factor {factor:g}, cap {cap:g} and jitter {jitter:g}"
    )
)
def a_backoff(ctx: Ctx, base: float, factor: float, cap: float, jitter: float) -> None:
    ctx.backoff = Backoff(base=base, factor=factor, cap=cap, jitter=jitter)


@when(parsers.parse("the wait before retry {retry:d} is computed"))
def compute_wait(ctx: Ctx, retry: int) -> None:
    ctx.seconds = wait(ctx.backoff, retry, 0.5)


@when(parsers.parse("the wait before retry {retry:d} is computed with the largest draw"))
def compute_wait_largest(ctx: Ctx, retry: int) -> None:
    ctx.seconds = wait(ctx.backoff, retry, 0.999999)


@then(parsers.parse("it is {seconds:g} seconds"))
def it_is(ctx: Ctx, seconds: float) -> None:
    assert ctx.seconds == pytest.approx(seconds)
