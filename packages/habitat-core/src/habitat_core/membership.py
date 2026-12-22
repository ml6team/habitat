"""Design note 170, part 2: membership of a confirmation by a typed predicate.

A predicate is a conjunction of clauses over a declared feature table. Each feature has a type
and says when it is known: before the agent decides, or only after. A predicate that names an
unknown feature, a feature known only after the decision, a comparison that does not exist or
a value of the wrong type is refused, naming the clause. There is no clause for text or SQL,
so no model's query decides which held-out work a claim is measured on (B170.2). Pure.
"""

from collections.abc import Mapping, Sequence
from typing import Final, Literal, get_args

from pydantic import Field

from .canonical import canonical_json, sha256_hex
from .domain import Value

FeatureKind = Literal["text", "number", "texts"]
Known = Literal["before", "after"]
Op = Literal["eq", "ne", "in", "not_in", "ge", "le"]
OPS: Final = get_args(Op)
FeatureValue = str | float | tuple[str, ...]
Unit = Literal["group"]


class Feature(Value):
    """One column of the feature table: its name, its type and when it is known."""

    name: str = Field(min_length=1)
    kind: FeatureKind
    known: Known = "before"


# The table control keeps per held-out group (part 2). `requires` and `ending` describe the
# request, not what an agent did with it; the commerce stack does not state them. The `after`
# features are declared so that a predicate naming them is refused as such, not as unknown.
FEATURES: Final[tuple[Feature, ...]] = (
    Feature(name="department", kind="text"),
    Feature(name="agent", kind="text"),
    Feature(name="family", kind="text"),
    Feature(name="requires", kind="texts"),
    Feature(name="ending", kind="text"),
    Feature(name="outcome", kind="text", known="after"),
    Feature(name="grade", kind="number", known="after"),
    Feature(name="termination", kind="text", known="after"),
    Feature(name="tools_called", kind="texts", known="after"),
    Feature(name="handed_over", kind="text", known="after"),
)
# The features every environment states; the others only where it states the request.
EVERYWHERE: Final = ("department", "agent", "family")


class Clause(Value):
    """`feature op value`. The comparison is a word, checked against the table by
    `predicate_problems`, so a word that is no comparison is refused with a reason."""

    feature: str
    op: str
    value: FeatureValue

    @property
    def text(self) -> str:
        shown = ", ".join(self.value) if isinstance(self.value, tuple) else f"{self.value:g}" if (
            isinstance(self.value, float)
        ) else self.value  # fmt: skip
        return f"{self.feature} {self.op} {shown}"


class Predicate(Value):
    """B170.12: the clauses, all of which must hold, and the unit they select."""

    clauses: tuple[Clause, ...] = Field(min_length=1)
    unit: Unit = "group"

    @property
    def digest(self) -> str:
        """The same for the same clauses in any order."""
        ordered = sorted(canonical_json(c.model_dump(mode="json")) for c in self.clauses)
        return "sha256:" + sha256_hex(canonical_json({"clauses": ordered, "unit": self.unit}))

    @property
    def text(self) -> str:
        return "; ".join(c.text for c in self.clauses)


def _kind_of(value: FeatureValue) -> FeatureKind:
    if isinstance(value, tuple):
        return "texts"
    return "number" if isinstance(value, float) else "text"


def clause_problem(clause: Clause, table: Sequence[Feature] = FEATURES) -> str | None:
    """B170.2: why one clause cannot select a confirmation's members; none when it can."""
    features = {f.name: f for f in table}
    found = features.get(clause.feature)
    if found is None:
        return f'"{clause.text}" names no feature of the table'
    if found.known == "after":
        return (
            f'"{clause.text}": {clause.feature} is known only after the decision, so it would '
            "select on the outcome"
        )
    if clause.op not in OPS:
        return f'"{clause.text}": no such comparison; use one of {", ".join(OPS)}'
    given = _kind_of(clause.value)
    if clause.op in ("ge", "le"):
        if found.kind != "number" or given != "number":
            return f'"{clause.text}" compares a {_word(found.kind)} with a {_word(given)}'
        return None
    if clause.op in ("in", "not_in"):
        return None if given in ("texts", "text") and found.kind != "number" else (
            f'"{clause.text}" compares a {_word(found.kind)} with a {_word(given)}'
        )  # fmt: skip
    wanted = "text" if found.kind == "texts" else found.kind
    if given != wanted:
        return f'"{clause.text}" compares a {_word(found.kind)} with a {_word(given)}'
    return None


def _word(kind: FeatureKind) -> str:
    return {"text": "text", "number": "number", "texts": "list of texts"}[kind]


def predicate_problems(
    predicate: Predicate, table: Sequence[Feature] = FEATURES
) -> tuple[str, ...]:
    """B170.2: every clause that cannot select members, each with its reason."""
    return tuple(p for c in predicate.clauses if (p := clause_problem(c, table)) is not None)


def _values(value: FeatureValue) -> tuple[str, ...]:
    return value if isinstance(value, tuple) else (str(value),)


def holds(clause: Clause, row: Mapping[str, FeatureValue]) -> bool:
    """Whether a group's features satisfy one clause. A feature the row does not state
    satisfies no clause: an unstated request is not selected."""
    if clause.feature not in row:
        return False
    have = row[clause.feature]
    if clause.op in ("ge", "le"):
        if not isinstance(have, float) or not isinstance(clause.value, float):
            return False
        return have >= clause.value if clause.op == "ge" else have <= clause.value
    held = set(_values(have))
    wanted = set(_values(clause.value))
    match clause.op:
        case "eq":
            return wanted <= held if isinstance(have, tuple) else held == wanted
        case "ne":
            return not (wanted <= held) if isinstance(have, tuple) else held != wanted
        case "in":
            return bool(held & wanted)
        case "not_in":
            return not held & wanted
        case _:
            return False


def members(
    predicate: Predicate, rows: Mapping[str, Mapping[str, FeatureValue]]
) -> tuple[str, ...]:
    """B170.12: the groups whose features satisfy every clause, by name."""
    return tuple(
        sorted(g for g, row in rows.items() if all(holds(c, row) for c in predicate.clauses))
    )


def default_predicate(agents: Sequence[str]) -> Predicate:
    """Part 2: every held-out group of the agents' departments: the broad first pass."""
    return Predicate(clauses=(Clause(feature="agent", op="in", value=tuple(sorted(agents))),))
