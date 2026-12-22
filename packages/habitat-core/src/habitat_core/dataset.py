"""Diagnoses over the record (design note 159 §2 and §3): the diagnosis record, the checks on
its class query, and what the query's counts on the two partitions say.

A class query is one `SELECT` that returns a column `case_id`, written against the contract's
view names without a schema. The reader runs it on the learning partition; control runs the
same text on the held-out partition and returns counts, never a row.
"""

import hashlib
import re
from typing import Literal

from pydantic import Field, field_validator

from .canonical import canonical_json
from .domain import Value

# Design note 171 (B171.2): `tooling` is a cause outside every agent's surfaces, answered by a
# recommendation to the platform.
Lever = Literal["model", "context", "harness", "environment", "process", "tooling"]
# A held-out class of fewer cases cannot be tried (B159.27, B159.36).
LEAST_HELD_OUT = 5
# The schemas of an environment's database, and Postgres's own.
SCHEMAS = (
    "record", "harness", "analysis", "analysis_held_out", "pg_catalog", "information_schema",
)  # fmt: skip
# A schema's name, bare or quoted, before a dot.
_SCHEMA = re.compile(rf"\b({'|'.join(SCHEMAS)})\b\"?\s*\.", re.IGNORECASE)
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_WRITES = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do|set|"
    r"vacuum|listen|notify|lock|refresh|reindex|comment)\b",
    re.IGNORECASE,
)


class QueryRefused(Value):
    reason: str


def class_query_checked(query: str) -> str | QueryRefused:
    """B159.27: the query, trimmed, or why it is refused: it must be one `SELECT` (or a `WITH`
    that ends in one), name no schema, and return `case_id`. Whether the column is really
    returned is the database's to say when the query runs; this is what the text can show."""
    text = _COMMENTS.sub(" ", query).strip().rstrip(";").strip()
    bare = _STRINGS.sub("''", text)
    if not bare or ";" in bare or not re.match(r"(?is)^(select|with)\b", bare):
        return QueryRefused(reason="a class query is one SELECT")
    if _WRITES.search(bare):
        return QueryRefused(reason="a class query is one SELECT and writes nothing")
    if _SCHEMA.search(bare):
        return QueryRefused(
            reason="a class query names a schema: write the view's name alone (cases, steps)"
        )
    if not re.search(r"\bcase_id\b", bare, re.IGNORECASE):
        return QueryRefused(reason="a class query returns the column case_id")
    return text


class ClassCounts(Value):
    """B159.36: how many cases a class query selects on each partition, and how many of them
    passed."""

    learning: int = Field(ge=0)
    learning_passed: int = Field(ge=0)
    held_out: int = Field(ge=0)
    held_out_passed: int = Field(ge=0)

    @property
    def holds(self) -> bool:
        return self.held_out >= LEAST_HELD_OUT

    @property
    def held_out_rate(self) -> float | None:
        return self.held_out_passed / self.held_out if self.held_out else None

    @property
    def text(self) -> str:
        said = (
            f"selects {self.learning} learning cases ({self.learning_passed} passed) and "
            f"{self.held_out} held-out cases ({self.held_out_passed} passed)"
        )
        if self.holds:
            return said
        return f"{said}: cannot be tried, fewer than {LEAST_HELD_OUT} held-out cases"


class Symptom(Value):
    """Design note 171 (B171.1): the located kind a class shows, and whether the diagnosis
    claims it is a mistake in every case that shows it."""

    kind: str = Field(min_length=1)
    every: bool = False


class Divergence(Value):
    """Design note 171: the earliest actionable divergence: its case, the agent or seat that
    acted, the agent's configuration digest, and the action number."""

    case: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    version: str = ""
    action: int = Field(default=0, ge=0)


class Diagnosis(Value):
    """B159.35: what the diagnostic agent returns for one failure class."""

    scope: str = Field(min_length=1)
    department: str | None = None
    agent: str | None = None
    # The class in the organisation's words, and as a query that selects its cases.
    failure_class: str = Field(min_length=1)
    class_query: str = Field(min_length=1)
    # The cases it read to reach the cause.
    cases: tuple[str, ...] = Field(min_length=1)
    cause: str = Field(min_length=1)
    lever: Lever
    reason: str = Field(min_length=1)
    covers: int = Field(ge=0)
    # What would show it wrong.
    refuted_by: str = Field(min_length=1)
    # Design note 171, part 1: the symptom and its quantifier, the best other explanation,
    # the observation that tells them apart, and the earliest actionable divergence. Each
    # omitted when unset, so a recorded diagnosis keeps its record id.
    symptom: Symptom | None = Field(default=None, exclude_if=lambda v: v is None)
    alternative: str = Field(default="", exclude_if=lambda v: not v)
    test: str = Field(default="", exclude_if=lambda v: not v)
    divergence: Divergence | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("class_query")
    @classmethod
    def _one_select(cls, value: str) -> str:
        checked = class_query_checked(value)
        if isinstance(checked, QueryRefused):
            raise ValueError(checked.reason)
        return checked


def record_of(diagnosis: Diagnosis) -> str:
    """A diagnosis's record id: the digest of its content."""
    body = canonical_json(diagnosis.model_dump(mode="json"))
    return "sha256:" + hashlib.sha256(body.encode()).hexdigest()
