"""Design note 159 §2 and §3: partitions and diagnoses (B159.27, .30, .35, .36)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.dataset import (
    ClassCounts,
    Diagnosis,
    QueryRefused,
    class_query_checked,
    record_of,
)
from habitat_core.partitions import Partition, assign

scenarios("partitions_and_diagnoses.feature")


@dataclass
class Ctx:
    subjects: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    rows: tuple[Partition, ...] = ()
    added: tuple[Partition, ...] = ()
    counts: ClassCounts | None = None
    diagnosis: Diagnosis | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@then("each of these class queries is refused with its reason")
def refused(datatable: list[list[str]]) -> None:
    for query, reason in datatable[1:]:
        found = class_query_checked(query)
        assert isinstance(found, QueryRefused), query
        assert reason in found.reason, (query, found.reason)


@then(parsers.parse('the class query "{query}" is taken'))
def taken(query: str) -> None:
    assert class_query_checked(query) == query


@given(
    parsers.parse(
        "a class that selects {learning:d} learning cases, {passed:d} of them passed, and "
        "{held:d} held-out cases, {held_passed:d} passed"
    )
)
def counted(ctx: Ctx, learning: int, passed: int, held: int, held_passed: int) -> None:
    ctx.counts = ClassCounts(
        learning=learning, learning_passed=passed, held_out=held, held_out_passed=held_passed
    )


@then("its counts say it cannot be tried")
def cannot(ctx: Ctx) -> None:
    assert ctx.counts is not None
    assert not ctx.counts.holds
    assert "cannot be tried" in ctx.counts.text


@then(parsers.parse("its counts say it holds, with a held-out pass rate of {rate:f}"))
def holds(ctx: Ctx, rate: float) -> None:
    assert ctx.counts is not None
    assert ctx.counts.holds
    assert "cannot be tried" not in ctx.counts.text
    assert ctx.counts.held_out_rate == pytest.approx(rate)  # pyright: ignore[reportUnknownMemberType]


@given(parsers.parse('the departments "{first}" with {a:d} tasks and "{second}" with {b:d} tasks'))
def departments(ctx: Ctx, first: str, a: int, second: str, b: int) -> None:
    ctx.subjects = {
        first: [f"{first}-{n}" for n in range(a)],
        second: [f"{second}-{n}" for n in range(b)],
    }


@when(parsers.parse("they are assigned with seed {seed:d}"))
def assigned(ctx: Ctx, seed: int) -> None:
    ctx.rows = assign(ctx.subjects, seed)


def _parts(rows: tuple[Partition, ...], department: str) -> tuple[int, int]:
    mine = [r.part for r in rows if r.department == department]
    return mine.count("learning"), mine.count("held_out")


@then(
    parsers.parse(
        '"{first}" has {a:d} learning and {b:d} held-out tasks, and "{second}" {c:d} and {d:d}'
    )
)
def halves(ctx: Ctx, first: str, a: int, b: int, second: str, c: int, d: int) -> None:
    assert _parts(ctx.rows, first) == (a, b)
    assert _parts(ctx.rows, second) == (c, d)
    assert len({(r.department, r.subject) for r in ctx.rows}) == len(ctx.rows)


@then("the same seed draws the same partitions and another seed draws others")
def seeded(ctx: Ctx) -> None:
    assert assign(ctx.subjects, 3) == ctx.rows
    assert assign(ctx.subjects, 4) != ctx.rows


@when(parsers.parse('a task is added to "{department}" and they are assigned again'))
def again(ctx: Ctx, department: str) -> None:
    ctx.subjects[department].append(f"{department}-new")
    ctx.added = assign(ctx.subjects, 3, ctx.rows)


@then("only the new task gets a row, held out, and no task has moved")
def only_new(ctx: Ctx) -> None:
    assert [(r.subject, r.part) for r in ctx.added] == [("billing-new", "held_out")]
    assert assign(ctx.subjects, 3, (*ctx.rows, *ctx.added)) == ()


FIELDS: dict[str, Any] = {
    "scope": "the desk's failed cases of the last loop",
    "department": "desk",
    "failure_class": "refunds promised without checking the order's state",
    "class_query": "SELECT case_id FROM steps WHERE department = 'desk' AND outcome = 'fail'",
    "cases": ("c-1", "c-2"),
    "cause": "the playbook names the refund before the check",
    "reason": "the order of the playbook's steps is the agent's context",
    "covers": 9,
    "refuted_by": "failed cases of the class in which the check ran first",
}


@given(parsers.parse('a diagnosis of the department "desk" with the lever "{lever}"'))
def diagnosed(ctx: Ctx, lever: str) -> None:
    ctx.diagnosis = Diagnosis(**FIELDS, lever=lever)  # type: ignore[arg-type]


@then("its record is the digest of its content")
def digest(ctx: Ctx) -> None:
    assert ctx.diagnosis is not None
    found = record_of(ctx.diagnosis)
    assert found.startswith("sha256:")
    assert len(found) == 71
    assert found == record_of(Diagnosis.model_validate(ctx.diagnosis.model_dump()))
    assert found != record_of(ctx.diagnosis.model_copy(update={"covers": 10}))


@then("a diagnosis with an unknown lever, or no case read, is refused")
def refused_diagnosis() -> None:
    with pytest.raises(ValidationError):
        Diagnosis(**FIELDS, lever="luck")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Diagnosis(**{**FIELDS, "cases": ()}, lever="context")
    with pytest.raises(ValidationError):
        Diagnosis(**{**FIELDS, "class_query": "DROP TABLE cases"}, lever="context")
