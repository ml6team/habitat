"""Step definitions for features/sandbox_seats.feature (design note 157, D15)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from habitat_core.plugins import Plugin
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.lab_stack_scenarios import replay_arms
from habitat_control.shell.runner import SANDBOX_WORKERS, sandbox_seat

scenarios("sandbox_seats.feature")

V2: Any = SimpleNamespace(version=2)
V1 = Plugin(name="noted", hooks=("on_call",), source="def on_call(call):\n    return call\n")


@dataclass
class Ctx:
    seats: threading.BoundedSemaphore = field(
        default_factory=lambda: threading.BoundedSemaphore(SANDBOX_WORKERS)
    )
    held: int = 0
    most: int = 0
    finished: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    arms: list[tuple[int, int]] = field(default_factory=list[tuple[int, int]])
    at_once: int = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a pool of four sandbox workers")
def pool(ctx: Ctx) -> None:
    assert SANDBOX_WORKERS == 4


@given("a pool of four sandbox workers, all held")
def pool_held(ctx: Ctx) -> None:
    for _ in range(SANDBOX_WORKERS):
        assert ctx.seats.acquire(blocking=False)


def _episode(ctx: Ctx, plugins: Any) -> None:
    with sandbox_seat(plugins, ctx.seats):
        with ctx.lock:
            ctx.held += 1
            ctx.most = max(ctx.most, ctx.held)
        time.sleep(0.05)
        with ctx.lock:
            ctx.held -= 1
            ctx.finished += 1


@when("six episodes whose agent runs a version 2 plugin start at once")
def six(ctx: Ctx) -> None:
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _: _episode(ctx, (V2,)), range(6)))


@then("at most four hold a worker at a time, and all six finish")
def at_most_four(ctx: Ctx) -> None:
    assert ctx.most == SANDBOX_WORKERS
    assert ctx.finished == 6


@when("an episode whose agent runs a version 1 plugin starts, and one with no plugin")
def unseated(ctx: Ctx) -> None:
    done = threading.Event()

    def both() -> None:
        _episode(ctx, (V1,))
        _episode(ctx, ())
        done.set()

    threading.Thread(target=both, daemon=True).start()
    assert done.wait(timeout=5)


@then("both finish without waiting")
def no_wait(ctx: Ctx) -> None:
    assert ctx.finished == 2


@when("the replays of a change whose agent runs a plugin are ordered, 20 a side")
def ordered_sandboxed(ctx: Ctx) -> None:
    ctx.arms, ctx.at_once = replay_arms([True, False], 20)


@when("the replays of a change whose agent runs no plugin are ordered, 20 a side")
def ordered_free(ctx: Ctx) -> None:
    ctx.arms, ctx.at_once = replay_arms([False, False], 20)


@then("they alternate with and without the change, and at most eight are in flight")
def alternate(ctx: Ctx) -> None:
    assert ctx.arms[:4] == [(0, 1), (1, 1), (0, 2), (1, 2)]
    assert sorted(ctx.arms) == [(c, n) for c in range(2) for n in range(1, 21)]
    assert ctx.at_once == 2 * SANDBOX_WORKERS


@then("all forty are in flight at once")
def all_at_once(ctx: Ctx) -> None:
    assert len(ctx.arms) == 40
    assert ctx.at_once == 40
