"""B138.6, the pacing's part: when a panel's stop first holds, `on_stop` is told once, so the
caller can abort what is in flight, and nothing new starts (design note 138 §2)."""

import threading
from collections.abc import Mapping
from pathlib import Path

from habitat_core.pacing import Pacing

from habitat_control.shell.pacing import Claim, SlotPools, run_paced_until


def test_the_first_stop_is_told_once_and_starts_nothing_more() -> None:
    pools = SlotPools({"b": Pacing(slots=4, ramp_from=4)})
    started: list[int] = []
    told: list[int] = []
    release = threading.Event()

    def work(item: int) -> tuple[int | None, int, int]:
        started.append(item)
        if item == 0:
            return 0, 1, 0
        # The items in flight end once the caller aborts them.
        release.wait(5)
        return None, 1, 0

    def stop(found: Mapping[int, int | None]) -> bool:
        return 0 in found

    def on_stop() -> None:
        told.append(len(started))
        release.set()

    found = run_paced_until(
        list(range(10)), work, pools, lambda _: Claim(backends=("b",)), stop, on_stop=on_stop
    )
    assert len(told) == 1
    assert len(started) <= 4
    assert found[0] == 0
    assert all(value is None for key, value in found.items() if key != 0)


def test_a_stop_after_every_item_started_is_still_told() -> None:
    """B138.6: when every item started before the stop held, the result that makes it hold
    still tells `on_stop`, so the items in flight are aborted."""
    pools = SlotPools({"b": Pacing(slots=8, ramp_from=8)})
    told: list[int] = []
    release = threading.Event()

    def work(item: int) -> tuple[int | None, int, int]:
        if item == 0:
            return 0, 1, 0
        release.wait(5)
        return None, 1, 0

    def on_stop() -> None:
        told.append(1)
        release.set()

    found = run_paced_until(
        list(range(4)), work, pools, lambda _: Claim(backends=("b",)),
        lambda found: 0 in found, on_stop=on_stop,
    )  # fmt: skip
    assert told == [1]
    assert found[0] == 0


def test_an_aborted_session_is_never_graded(tmp_path: Path) -> None:
    """B138.6: an episode whose session control closed as aborted raises, and its run records
    its start but no grade and no completion."""
    import httpx
    import pytest
    from habitat_core.events import EpisodeCompleted, EpisodeGraded, EpisodeStarted

    from habitat_control.shell.runner import EpisodeAbortedError, ensure_run, run_episode

    from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

    settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")
    fakes = FakeServices()

    def aborted(client: httpx.Client, opened: object) -> tuple[None, str]:
        del client, opened
        return None, "aborted"

    with pytest.raises(EpisodeAbortedError):
        run_episode(
            settings, REGISTRY, department="retail", task_id="1", agent=None, seed=0,
            run_id="r", play=aborted, human_seat="agent",  # type: ignore[arg-type]
            client=lambda: httpx.Client(transport=httpx.MockTransport(fakes.handle)),
        )  # fmt: skip
    log = ensure_run(settings, "r").read()
    kinds = {type(e.payload) for e in log}
    assert EpisodeStarted in kinds
    assert EpisodeGraded not in kinds
    assert EpisodeCompleted not in kinds
