"""Design note 159, "Control and learn hold the same harness contract": the digest of the
records an ask of the harness carries.

Control and the learn service each hold their image's copy of this package, and the records
forbid unknown fields: a learn service built before a record gained a field refuses the ask
that carries it. The digest tells two copies apart before a loop is paid for (B159.113). It is
the SHA-256 of the JSON schemas of every ask and answer, their nested records included, with
the words a schema holds for a reader (titles, descriptions) left out, so a docstring changes
nothing (B159.115).
"""

import hashlib
import json
from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, JsonValue

from .harness_asks import (
    ImplementAnswer,
    ImplementAsk,
    LabAnswer,
    LabAsk,
    PlanAnswer,
    PlanAsk,
    ReviewAnswer,
    ReviewAsk,
    TrackAnswer,
    TrackAsk,
)

# Every ask control sends the learn service for the harness and every answer it reads, in a
# fixed order.
CONTRACT: Final[tuple[type[BaseModel], ...]] = (
    PlanAsk, PlanAnswer, ImplementAsk, ImplementAnswer, TrackAsk, TrackAnswer, LabAsk,
    LabAnswer, ReviewAsk, ReviewAnswer,
)  # fmt: skip
# A schema's words for a reader: never part of what is validated.
WORDS: Final = ("title", "description")
# The name of the digest in the learn service's answer (B159.116).
HEALTH_FIELD: Final = "harness_contract"
REBUILD: Final = "rebuild learn with control"
# The learn service's path that states its digest.
CONTRACT_PATH: Final = "/harness/contract"
# B159.117: the digest as last recorded. `make check` fails where the records' digest is
# another: record the new one here, and rebuild control and learn on the stack together.
RECORDED: Final = "f69738740bcb037fd79823e3edee4d3f5ba869a80f94fec8b4218e7361cdba88"


def _bare(schema: JsonValue, fields: bool = False) -> JsonValue:
    """A JSON schema without its titles and descriptions. `fields` is whether the mapping is
    one of names (`properties`, `$defs`), whose keys are never words to leave out."""
    if isinstance(schema, list):
        return [_bare(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        key: _bare(value, key in ("properties", "$defs") and not fields)
        for key, value in schema.items()
        if fields or key not in WORDS
    }


def digest_of(records: Sequence[type[BaseModel]]) -> str:
    """The digest of `records`' schemas, in their order."""
    schemas = [_bare(record.model_json_schema()) for record in records]
    return hashlib.sha256(json.dumps(schemas, sort_keys=True).encode()).hexdigest()


def contract_digest() -> str:
    """B159.115: the digest of the harness contract this copy of the package holds."""
    return digest_of(CONTRACT)


def contract_problem(mine: str, theirs: str | None) -> str | None:
    """B159.113, B159.114: why a loop of the harness may not start on a learn service that
    states the digest `theirs` (none: it states no digest); nothing when it is control's."""
    if theirs == mine:
        return None
    stated = theirs[:12] if theirs else "none (an image of before the digest)"
    return (
        f"the learn service holds another harness contract than control (control {mine[:12]}, "
        f"learn {stated}): an ask would be refused. {REBUILD[:1].upper()}{REBUILD[1:]}, with no "
        "job running (design note 159)"
    )
