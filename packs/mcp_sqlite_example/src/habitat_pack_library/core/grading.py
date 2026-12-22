"""SQL assertions as a check: which assertions the observed values leave unmet."""

from collections.abc import Sequence
from dataclasses import dataclass

from habitat_pack_library.core.schema import Scalar
from habitat_pack_library.core.tasks import SqlAssertion


@dataclass(frozen=True, slots=True)
class QueryFailed:
    """An assertion whose query did not run."""

    message: str


def unmet(
    assertions: Sequence[SqlAssertion], observed: Sequence[Scalar | QueryFailed]
) -> tuple[str, ...]:
    return tuple(
        f"{a.query} failed: {o.message}"
        if isinstance(o, QueryFailed)
        else f"{a.query} returned {o!r}, expected {a.expected!r}"
        for a, o in zip(assertions, observed, strict=True)
        if isinstance(o, QueryFailed) or o != a.expected
    )
