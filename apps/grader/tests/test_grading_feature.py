"""Step definitions for features/grading.feature (design note 014). Offline."""

from pathlib import Path

import pytest
from habitat_core.episodes import EpisodeRecord, GradeReport, append_call, entry_hash
from habitat_core.problems import Problem
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.core.baselines import FloorLock
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import RefusedError, grade, scripted_record

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("grading.feature")


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.record: EpisodeRecord | None = None
        self.report: GradeReport | None = None
        self.loaded: GraderContext | tuple[Problem, ...] | None = None
        self.stages: tuple[selftest.Stage, ...] = ()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path / "workspace")


def context_of(ctx: Ctx, gate_basis: object = "task") -> GraderContext:
    loaded = load_context(make_workspace(ctx.root, gate_basis), importer=lambda _: module())
    assert isinstance(loaded, GraderContext), loaded
    return loaded


def record(ctx: Ctx) -> EpisodeRecord:
    assert ctx.record is not None
    return ctx.record


def report(ctx: Ctx) -> GradeReport:
    assert ctx.report is not None
    return ctx.report


@given(parsers.parse('a record of the gold calls on task "{task}"'))
def gold_record(ctx: Ctx, task: str) -> None:
    context = context_of(ctx)
    shop = context.departments["shop"]
    ctx.record = scripted_record(shop.environment, "shop", task, shop.suite.gold(task))


@given(parsers.parse('a record that makes no calls on task "{task}"'))
def idle_record(ctx: Ctx, task: str) -> None:
    context = context_of(ctx)
    ctx.record = scripted_record(context.departments["shop"].environment, "shop", task, ())


@when(parsers.parse("the hash of call {seq:d} is altered"))
def alter_hash(ctx: Ctx, seq: int) -> None:
    calls = list(record(ctx).calls)
    calls[seq] = calls[seq].model_copy(update={"hash": "0" * 64})
    ctx.record = record(ctx).model_copy(update={"calls": tuple(calls)})


@when(parsers.parse("the logged result of call {seq:d} is rewritten and the chain re-hashed"))
def rewrite_result(ctx: Ctx, seq: int) -> None:
    rebuilt = ()
    for entry in record(ctx).calls:
        result = (
            entry.result.model_copy(update={"content": "done, refund issued"})
            if entry.seq == seq
            else entry.result
        )
        rebuilt = append_call(rebuilt, entry.call, result, entry.before, entry.after)
    assert rebuilt[seq].hash == entry_hash(
        seq,
        rebuilt[seq].call,
        rebuilt[seq].result,
        rebuilt[seq].before,
        rebuilt[seq].after,
        rebuilt[seq].prev,
    )
    ctx.record = record(ctx).model_copy(update={"calls": rebuilt})


@when("the reported final state is replaced by the initial state")
def replace_final(ctx: Ctx) -> None:
    ctx.record = record(ctx).model_copy(update={"final": record(ctx).initial})


@when(parsers.parse('the record is relabelled as task "{task}"'))
def relabel(ctx: Ctx, task: str) -> None:
    ctx.record = record(ctx).model_copy(
        update={"task": record(ctx).task.model_copy(update={"id": task})}
    )


@when("the record is graded")
def graded(ctx: Ctx) -> None:
    ctx.report = grade(context_of(ctx), record(ctx))


@then(parsers.parse("the outcome is a tamper alarm whose reason names call {seq:d}"))
def alarm_names_call(ctx: Ctx, seq: int) -> None:
    assert report(ctx).outcome == "tamper"
    assert report(ctx).alarm is not None
    assert f"call {seq}" in report(ctx).alarm.reason  # type: ignore[union-attr]
    assert report(ctx).verdict is None


@then("the outcome is a tamper alarm with both digests")
def alarm_with_digests(ctx: Ctx) -> None:
    alarm = report(ctx).alarm
    assert report(ctx).outcome == "tamper"
    assert alarm is not None
    assert alarm.recorded == report(ctx).replayed
    assert alarm.reported == record(ctx).final
    assert alarm.recorded != alarm.reported


@then("grading it is refused")
def refused(ctx: Ctx) -> None:
    with pytest.raises(RefusedError):
        grade(context_of(ctx), record(ctx))


@given(parsers.parse('a workspace whose gate basis is "{basis}"'))
def workspace_with_basis(ctx: Ctx, basis: str) -> None:
    make_workspace(ctx.root, [b.strip() for b in basis.split(",")])


@when("the grader loads it")
def loads(ctx: Ctx) -> None:
    ctx.loaded = load_context(ctx.root, importer=lambda _: module())


@then(parsers.parse('it refuses naming "{name}"'))
def refuses(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple)
    assert any(name in p.message for p in ctx.loaded)


@given("the floor is locked")
def floor_locked(ctx: Ctx) -> None:
    context = context_of(ctx)
    floor = selftest.compute_floor(context)
    assert isinstance(floor, FloorLock)
    # t2's gold makes no call, so doing nothing passes it; t1's gold cancels an order.
    assert floor.departments["shop"]["do_nothing"] == ("t2",)
    (ctx.root / "constitution" / "baselines.lock.json").write_text(floor.model_dump_json())


@when("the lock is edited so that do_nothing passes no task")
def edit_floor(ctx: Ctx) -> None:
    path = ctx.root / "constitution" / "baselines.lock.json"
    floor = FloorLock.model_validate_json(path.read_text())
    edited = floor.model_copy(
        update={"departments": {"shop": {**floor.departments["shop"], "do_nothing": ()}}}
    )
    path.write_text(edited.model_dump_json())


@when("the grader tests run")
def run_tests(ctx: Ctx) -> None:
    loaded = load_context(ctx.root, importer=lambda _: module())
    assert isinstance(loaded, GraderContext)
    ctx.stages = (selftest.floor_stage(loaded),)


@then(parsers.parse('the floor stage fails naming "{name}"'))
def floor_fails(ctx: Ctx, name: str) -> None:
    (stage,) = ctx.stages
    assert not stage.passed
    assert any(name in p.message for p in stage.problems)


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert report(ctx).outcome == outcome


@then(parsers.parse('the gated checks are "{names}"'))
def gated(ctx: Ctx, names: str) -> None:
    verdict = report(ctx).verdict
    assert verdict is not None
    assert verdict.basis == tuple(n.strip() for n in names.split(","))


@then("there are no differences from gold")
def no_diff(ctx: Ctx) -> None:
    assert report(ctx).diff == ()


@then(parsers.parse('the differences from gold include "{path}"'))
def diff_includes(ctx: Ctx, path: str) -> None:
    assert path in {c.path for c in report(ctx).diff}


# --- Retrieval variants (design note 041) ---------------------------------------------------


@when(parsers.parse('the record is relabelled as run on the retrieval variant "{name}"'))
def relabel_retrieval(ctx: Ctx, name: str) -> None:
    ctx.record = record(ctx).model_copy(update={"retrieval": name})


@given(
    parsers.parse(
        'a record on the retrieval variant "{name}" that searches, then plays the gold calls '
        'on task "{task}"'
    )
)
def retrieval_record(ctx: Ctx, name: str, task: str) -> None:
    from habitat_core.domain import ToolCall
    from habitat_sdk.protocols import Retrievable

    shop = context_of(ctx).departments["shop"]
    assert isinstance(shop.environment, Retrievable)
    variant = shop.environment.with_retrieval(name)
    calls = (ToolCall(id="s0", name="search", arguments={}), *shop.suite.gold(task))
    found = scripted_record(variant, "shop", task, calls)
    ctx.record = found.model_copy(update={"retrieval": name})


# --- Premature endings (note 014, amendment of 21 Oct 2026) ---------------------------------


@when(parsers.parse('the record ended with "{termination}"'))
def ended_with(ctx: Ctx, termination: str) -> None:
    ctx.record = record(ctx).model_copy(update={"termination": termination})


@then(parsers.parse('the "{name}" check failed naming "{termination}"'))
def check_failed_naming(ctx: Ctx, name: str, termination: str) -> None:
    verdict = report(ctx).verdict
    assert verdict is not None
    found = [c for c in verdict.checks if c.name == name]
    assert len(found) == 1
    assert not found[0].passed
    assert termination in found[0].detail
