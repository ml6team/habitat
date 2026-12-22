"""Retrying what the network breaks, and only that (design note 036).

Connection errors, timeouts and 502 to 504 answers are the infrastructure's, not the agent's:
they are retried with backoff and, if they persist, interrupt the run instead of becoming a
failed case. A rollout that reports its own transport error is treated the same way.
"""

import time
from collections.abc import Callable, Sequence

import httpx
from habitat_core import episodes
from habitat_core.episodes import EpisodeSummary

from habitat_control.shell.runner import ModelsAwayError, TransientError

DELAYS = (2.0, 8.0, 30.0, 60.0)
# The names that say the infrastructure failed live in the core (notes 036 and 069), where
# the grader reads them too.
TRANSPORT_ERRORS = episodes.TRANSPORT_ERRORS


def is_transient(error: BaseException) -> bool:
    return isinstance(error, (httpx.TransportError, TransientError))


def transient_summary(summary: EpisodeSummary | None) -> bool:
    """A rollout that stopped because it could not reach a model or a tool."""
    return episodes.transient_summary(summary)


def retrying[T](
    call: Callable[[], T],
    *,
    delays: Sequence[float] = DELAYS,
    sleep: Callable[[float], None] = time.sleep,
    notify: Callable[[str], None] = lambda _: None,
) -> T:
    """`call`, retried after each delay while it fails transiently; the last failure is raised,
    a models-away failure as one (design note 161, B161.9)."""
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            return call()
        except (httpx.TransportError, TransientError) as error:
            if delay is None:
                gave_up = ModelsAwayError if isinstance(error, ModelsAwayError) else TransientError
                raise gave_up(f"gave up after {attempt} attempts: {error}") from error
            notify(f"transient failure ({type(error).__name__}: {error}); retry in {delay:g} s")
            sleep(delay)
    raise AssertionError("unreachable")
