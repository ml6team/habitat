"""What the designer asks the job API before each model call, which failed calls it retries, and
how it knows the gateway refused one for its key's budget (design note 103). Pure.

A call's size is its prompt's estimated input tokens (characters over 4: the messages and the
tool schemas sent with them) and its maximum output (the call's, else the endpoint's
`max_tokens`, else 8,192). The designer's own count of what its calls used so far goes with it.
A throttled or failed call is retried as EnvHarness's client retried it; a call the gateway
answered 429 with the budget marker never is.
"""

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence

from habitat_core.episodes import Usage
from habitat_core.gateway import gateway_budget_spent
from habitat_core.learning import DEFAULT_MAX_OUTPUT, AdmitRequest, estimated_tokens
from pydantic import JsonValue

# The errors EnvHarness's LiteLLM client retried (its `_transient_excs`), by class name, so no
# provider SDK is imported here; and its schedule as the designer's client configured it.
TRANSIENT = frozenset(
    {"APIConnectionError", "RateLimitError", "ServiceUnavailableError", "InternalServerError",
     "Timeout"}
)  # fmt: skip
RETRIES = 2
FIRST_WAIT = 1.0
LAST_WAIT = 30.0


def prompt_text(contents: Iterable[str], tools: Sequence[Mapping[str, object]] | None) -> str:
    """The text a call sends: its messages' contents in order, then its tools' schemas."""
    return "".join(contents) + (json.dumps(tools) if tools else "")


def max_output(params: Mapping[str, JsonValue]) -> int:
    """An endpoint's maximum output: its `max_tokens`, else 8,192."""
    found = params.get("max_tokens")
    if isinstance(found, int) and not isinstance(found, bool) and found > 0:
        return found
    return DEFAULT_MAX_OUTPUT


def admit_request(role: str, prompt: str, limit: int, used: Usage | None) -> AdmitRequest:
    """B103.4: the call's role and size, and what the designer's calls used so far."""
    return AdmitRequest(
        role=role,
        input_tokens=estimated_tokens(prompt),
        max_output_tokens=limit,
        used_input_tokens=used.input_tokens if used else 0,
        used_cached_input_tokens=used.cached_input_tokens if used else 0,
        used_output_tokens=used.output_tokens if used else 0,
    )


def _causes(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    found: BaseException | None = error
    while found is not None and id(found) not in seen:
        seen.add(id(found))
        yield found
        found = found.__cause__ or found.__context__


def budget_refusal(error: BaseException) -> str | None:
    """B103.5: the gateway's answer when `error`, or one of its causes, is a key past its
    budget; none for anything else, throttling (a 429 without the marker) included."""
    for found in _causes(error):
        status = getattr(found, "status_code", None)
        text = str(found)
        if gateway_budget_spent(status if isinstance(status, int) else None, text):
            return text
    return None


def is_transient(error: BaseException) -> bool:
    """Whether EnvHarness's client would have retried `error`: one of its transient classes."""
    return any(kind.__name__ in TRANSIENT for kind in type(error).__mro__)


def retry_wait(attempt: int) -> float:
    """Seconds before retrying after failed attempt `attempt` (from 0), as EnvHarness waited."""
    return min(LAST_WAIT, FIRST_WAIT * 2**attempt)
