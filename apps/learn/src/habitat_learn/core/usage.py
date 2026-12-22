"""What a learner's models used, from DSPy's history of their calls (design note 100). Pure.

DSPy keeps one history entry per call a language model answered, with the usage its provider
reported (`prompt_tokens`, `prompt_tokens_details.cached_tokens`, `completion_tokens`). A
round's usage is every entry of every model it built, summed per role.
"""

from collections.abc import Iterable, Mapping, Sequence

from habitat_core.episodes import Usage
from habitat_core.learning import reported_usage, summed_usage

History = Iterable[Mapping[str, object]]


def history_usage(role: str, history: History) -> Usage | None:
    """One model's calls on its role, one per history entry; none when it answered none."""
    return reported_usage(role, (entry.get("usage") for entry in history))


def round_usage(models: Iterable[tuple[str, History]]) -> tuple[Usage, ...]:
    """Every model a round built, as (role, history), summed per role."""
    found = (history_usage(role, history) for role, history in models)
    return summed_usage(usage for usage in found if usage is not None)


def tokens_of(usage: Iterable[Usage]) -> int:
    """The input and output tokens of every role: what an agent's token cap counts (design
    note 159, B159.42). Cached input tokens are input tokens and are counted once."""
    return sum(found.input_tokens + found.output_tokens for found in usage)


def token_cap_error(cap: int, iterations: int) -> str:
    """B159.42: why an agent stopped at its token cap, as its result's error text."""
    return f"token cap of {cap} reached after {iterations} iterations"


def answered_iterations(steps: int, answered: Sequence[object]) -> int:
    """The iterations an agent completed: the steps it began, less a last one whose model call
    was refused. `answered` is the main model's history, one entry a call it answered."""
    return min(steps, len(answered))
