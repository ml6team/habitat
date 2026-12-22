"""Sealed episodes in the slots the request's pacing allows (design note 069).

Up to the pacing's slots run at once, on worker threads; the limit ramps up as episodes
finish and halves under sustained throttling (`habitat_core.pacing`). Results come back by
their place in the plan, never by when they finished.
"""

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait

from habitat_core.pacing import Pacing, Slots, admit, finish, opened


class SlotPool:
    """One backend's slots in this process."""

    def __init__(self, pacing: Pacing | None) -> None:
        self._pacing = pacing
        self._slots: Slots = opened(pacing)
        self._changed = threading.Condition()
        self.peak = 0

    def acquire(self) -> None:
        with self._changed:
            while (admitted := admit(self._slots)) is None:
                self._changed.wait()
            self._slots = admitted
            self.peak = max(self.peak, admitted.in_flight)

    def release(self, calls: int, throttled: int) -> None:
        with self._changed:
            self._slots = finish(self._slots, self._pacing, calls, throttled)
            self._changed.notify_all()


def run_paced[T](
    indices: Sequence[int], work: Callable[[int], tuple[T, int, int]], pacing: Pacing | None
) -> dict[int, T]:
    """`work` for every index, at most the current limit at once; the first failure stops
    what has not started and is raised."""
    pool = SlotPool(pacing)

    def one(index: int) -> T:
        pool.acquire()
        calls = throttled = 0
        try:
            result, calls, throttled = work(index)
            return result
        finally:
            pool.release(calls, throttled)

    workers = pacing.slots if pacing is not None else 1
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sealed") as executor:
        futures: dict[Future[T], int] = {executor.submit(one, i): i for i in indices}
        done, pending = wait(futures, return_when=FIRST_EXCEPTION)
        failed = next((f for f in done if f.exception() is not None), None)
        if failed is not None:
            for future in pending:
                future.cancel()
            raise failed.exception()  # type: ignore[misc]
        return {futures[f]: f.result() for f in futures}
