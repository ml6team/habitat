"""What the search's designer used, from its model's answers (design note 100). Pure.

EnvHarness's client keeps LiteLLM's answer on each reply (`raw`), whose `usage` reports the
call's prompt tokens, their cached part and its completion tokens.
"""

from collections.abc import Iterable, Mapping
from typing import cast

from habitat_core.episodes import Usage
from habitat_core.learning import reported_usage

DESIGN_ROLE = "design.envsearch"


def answer_usage(raw: object) -> object:
    """The usage report of one answer: LiteLLM's `usage` attribute, or its dict form's key;
    none when the answer reports none."""
    if isinstance(raw, Mapping):
        return cast(Mapping[str, object], raw).get("usage")
    return getattr(raw, "usage", None)


def designer_usage(role: str, answers: Iterable[object]) -> tuple[Usage, ...]:
    """Every call the designer's model answered, summed on its role; empty when none."""
    found = reported_usage(role, (answer_usage(raw) for raw in answers))
    return (found,) if found is not None else ()
