"""A module's model call, timed, and retried when the model throttles it or cannot be
reached (design note 069); a key past its gateway budget stops it at once (design note 103).

The client that makes a call retries it: on HTTP 429, or a connection that failed, the call
waits the endpoint's truncated exponential backoff and tries again, up to its attempts; the
libraries underneath make no retries of their own (`num_retries: 0`). Without a backoff a
call is made once, as the libraries make it. A 429 whose answer names the exceeded budget is
not throttling: it is never retried. Clock, sleep and the jitter's draw are passed in.
"""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable

from habitat_core.gateway import gateway_budget_spent
from habitat_core.pacing import Backoff, wait

from habitat_rollout.core.render import CallTiming

Sleep = Callable[[float], Awaitable[None]]


class ThrottledError(RuntimeError):
    """A model call answered 429 on every attempt: the infrastructure's, never graded."""


class GatewayBudgetError(RuntimeError):
    """A model call the gateway refused because the role's key is past its budget (design
    note 103): made once, never graded, and the run stops for its budget. The episode's
    summary starts with this name, the core's `GATEWAY_BUDGET_ERROR`."""


class ModelConnectionError(RuntimeError):
    """A model call whose connection failed on its last attempt: the infrastructure's."""


# What LiteLLM and the OpenAI client raise when a connection fails before any answer.
# A gateway or server briefly unavailable: the infrastructure's, as transient as a 429.
UNAVAILABLE_STATUSES = frozenset({502, 503, 504})
CONNECTION_ERRORS = frozenset(
    {"APIConnectionError", "APITimeoutError", "ConnectError", "ReadError", "RemoteProtocolError"}
)


def budget_refusal(error: BaseException) -> BaseException | None:
    """The gateway's answer to a key past its budget, HTTP 429 naming the exceeded budget, as
    LiteLLM's and the OpenAI client's errors report it, here or in a cause (design note 103)."""
    found: BaseException | None = error
    while found is not None:
        if gateway_budget_spent(getattr(found, "status_code", None), str(found)):
            return found
        found = found.__cause__ or found.__context__
    return None


def is_throttled(error: BaseException) -> bool:
    """HTTP 429, as LiteLLM's and the OpenAI client's errors report it, here or in a cause."""
    found: BaseException | None = error
    while found is not None:
        if getattr(found, "status_code", None) == 429:
            return True
        found = found.__cause__ or found.__context__
    return False


def is_unreachable(error: BaseException) -> bool:
    """A connection that failed before any answer, as LiteLLM reports it (it names some of
    them internal server errors), or a gateway or server briefly unavailable (502 to 504,
    design note 130 §6), here or in a cause: DSPy raises its own error from LiteLLM's."""
    found: BaseException | None = error
    while found is not None:
        if (
            type(found).__name__ in CONNECTION_ERRORS
            or "Connection error" in str(found)
            or getattr(found, "status_code", None) in UNAVAILABLE_STATUSES
        ):
            return True
        found = found.__cause__ or found.__context__
    return False


def spent(role: str, refusal: BaseException) -> GatewayBudgetError:
    """The error that names the role whose key is spent and the gateway's own words."""
    words = str(refusal).split("\n", 1)[0][:200]
    return GatewayBudgetError(f"{role}'s key is past its gateway budget: {words}")


async def timed[T](
    call: Callable[[], T],
    backoff: Backoff | None,
    *,
    role: str,
    sleep: Sleep = asyncio.sleep,
    draw: Callable[[], float] = random.random,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[T, CallTiming]:
    """`call` in a worker thread for `role`; retried on 429 or a failed connection with
    `backoff`; its latency, its throttled answers and its waits. A budget refusal raises at
    once (B103.5)."""
    attempts = backoff.attempts if backoff is not None else 1
    throttled, waited = 0, 0.0
    for attempt in range(1, attempts + 1):
        start = clock()
        try:
            value = await asyncio.to_thread(call)
        except Exception as error:
            refusal = budget_refusal(error)
            if refusal is not None:
                raise spent(role, refusal) from error
            limited = is_throttled(error)
            if not (limited or is_unreachable(error)):
                raise
            throttled += 1 if limited else 0
            if backoff is None or attempt == attempts:
                if limited:
                    raise ThrottledError(
                        f"the model answered 429 on {throttled} of {attempts} attempts"
                    ) from error
                raise ModelConnectionError(
                    f"the model could not be reached on attempt {attempt}: {error}"
                ) from error
            seconds = wait(backoff, attempt, draw())
            waited += seconds
            await sleep(seconds)
            continue
        return value, CallTiming(seconds=clock() - start, throttled=throttled, waited=waited)
    raise AssertionError("unreachable")
