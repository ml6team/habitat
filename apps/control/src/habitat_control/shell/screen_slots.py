"""A screen's asks, the plugin asks among them waiting for a sandbox (design note 154 §7).

The overnight run of 20 to 21 Nov 2026 screened a plugin with 24 asks in flight on a pool of
four sandboxes: 551 asks were answered 503 and asked again. A screen now asks the pool for its
size once (`sandbox_workers`); an ask whose agent carries a plugin takes one of that many
slots before it is sent (B154.11), and asks without a plugin keep the screen's own
concurrency. A pool that cannot be asked leaves the old behaviour, said once (B154.14).
"""

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Final

import httpx

# B154.14: what a screen says once when the pool's size is not known.
UNKNOWN_POOL: Final = (
    "the sandbox pool did not say how many sandboxes it has: plugin asks may wait on 503"
)


@dataclass(frozen=True, slots=True)
class Slots:
    """How many asks a screen has in flight, and how many of them may carry a plugin (none:
    no cap beyond `in_flight`)."""

    in_flight: int
    plugins: int | None


def plugin_slots(workers: int | None, in_flight: int) -> tuple[Slots, str | None]:
    """B154.11, B154.14: the screen's slots for a pool of `workers` sandboxes (none: not
    known), and what to say once when the pool's size is not known."""
    if workers is None or workers < 1:
        return Slots(in_flight=in_flight, plugins=None), UNKNOWN_POOL
    return Slots(in_flight=in_flight, plugins=min(workers, in_flight)), None


def sandbox_workers(client: httpx.Client, url: str | None) -> int | None:
    """The pool's size as its `/healthz` names it; none when it cannot be asked or names
    none (a single sandbox)."""
    if url is None:
        return None
    try:
        answer = client.get(f"{url.rstrip('/')}/healthz", timeout=5.0)
        answer.raise_for_status()
        found: object = answer.json().get("workers")
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return found if isinstance(found, int) and found > 0 else None


def ask_all[J, R](
    jobs: Sequence[J], ask: Callable[[J], R], plugged: Callable[[J], bool], slots: Slots
) -> list[R]:
    """Every job asked, at most `slots.in_flight` at once and at most `slots.plugins` of those
    whose agent carries a plugin, the answers in the jobs' order. A failed ask stops the
    screen: the asks not started yet never start."""
    gate = threading.BoundedSemaphore(slots.plugins) if slots.plugins is not None else None

    def one(job: J) -> R:
        if gate is None or not plugged(job):
            return ask(job)
        with gate:
            return ask(job)

    pool = ThreadPoolExecutor(max_workers=max(slots.in_flight, 1), thread_name_prefix="screen")
    try:
        return list(pool.map(one, jobs))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
