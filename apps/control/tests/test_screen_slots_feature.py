"""Step definitions for features/screen_slots.feature (design note 154 §7). Offline: the
screen's scheduler with a fake ask that counts what is in flight, and a sandbox pool's health
on a mock transport."""

import threading
import time
from dataclasses import dataclass, field

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.screen_slots import (
    UNKNOWN_POOL,
    ask_all,
    plugin_slots,
    sandbox_workers,
)

scenarios("screen_slots.feature")

POOL = "http://sandbox-pool:8080"


@dataclass
class Ctx:
    in_flight: int = 0
    # Which arms carry a plugin: the start is arm 0.
    plugged_arms: tuple[bool, ...] = (True, True)
    client: httpx.Client | None = None
    said: list[str] = field(default_factory=list[str])
    lock: threading.Lock = field(default_factory=threading.Lock)
    now: dict[bool, int] = field(default_factory=lambda: {True: 0, False: 0})
    most: dict[bool, int] = field(default_factory=lambda: {True: 0, False: 0})
    answered: int = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _health(workers: int | None) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/healthz"
        body: dict[str, object] = {"name": "habitat-sandbox", "version": "0.0.1"}
        if workers is not None:
            body["workers"] = workers
        return httpx.Response(200, json=body)

    return httpx.Client(transport=httpx.MockTransport(handle))


@given(parsers.parse("a screen of {count:d} asks in flight whose arms carry a plugin"))
def plugged(ctx: Ctx, count: int) -> None:
    ctx.in_flight = count
    ctx.plugged_arms = (True, True)


@given(
    parsers.parse(
        "a screen of {count:d} asks in flight whose start carries no plugin and whose variant "
        "carries one"
    )
)
def mixed(ctx: Ctx, count: int) -> None:
    ctx.in_flight = count
    ctx.plugged_arms = (False, True)


@given("a sandbox pool that cannot be asked for its size")
def unreachable(ctx: Ctx) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to the pool", request=request)

    ctx.client = httpx.Client(transport=httpx.MockTransport(handle))


@given(parsers.parse("a sandbox pool of {workers:d} workers"))
def pool_of(ctx: Ctx, workers: int) -> None:
    ctx.client = _health(workers)


@when(parsers.parse("the screen's {count:d} asks run"))
def run_asks(ctx: Ctx, count: int) -> None:
    assert ctx.client is not None
    slots, note = plugin_slots(sandbox_workers(ctx.client, POOL), ctx.in_flight)
    if note is not None:
        ctx.said.append(note)
    # Half the asks at each arm, as a screen of one variant asks them.
    jobs = [(index % 2, index) for index in range(count)]

    def ask(job: tuple[int, int]) -> int:
        kind = ctx.plugged_arms[job[0]]
        with ctx.lock:
            ctx.now[kind] += 1
            ctx.most[kind] = max(ctx.most[kind], ctx.now[kind])
        time.sleep(0.02)
        with ctx.lock:
            ctx.now[kind] -= 1
            ctx.answered += 1
        return job[1]

    found = ask_all(jobs, ask, lambda job: ctx.plugged_arms[job[0]], slots)
    assert found == [index for _, index in jobs]


@then(parsers.parse("up to {count:d} plugin asks were in flight at once"))
def up_to(ctx: Ctx, count: int) -> None:
    assert 4 < ctx.most[True] <= count


@then("the screen said once that plugin asks may wait on 503")
def said_once(ctx: Ctx) -> None:
    assert ctx.said == [UNKNOWN_POOL]


@then(
    parsers.parse(
        "at most {count:d} plugin asks were in flight at once, and every ask was answered"
    )
)
def at_most_all(ctx: Ctx, count: int) -> None:
    assert 0 < ctx.most[True] <= count
    assert ctx.answered == 60


@then(parsers.parse("at most {count:d} plugin asks were in flight at once"))
def at_most(ctx: Ctx, count: int) -> None:
    assert 0 < ctx.most[True] <= count


@then(parsers.parse("more than {count:d} asks without a plugin were in flight at once"))
def more_than(ctx: Ctx, count: int) -> None:
    assert ctx.most[False] > count
