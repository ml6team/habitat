"""Step definitions for features/variants.feature (design notes 026 and 027). Offline.

Records on variants are built here the way the env runtime writes them: setup calls before
the log, blocked calls marked and not stepped, replaced observations kept beside the pack's
result. A scripted seat stands in for the env runtime when gold is played through a variant.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.environment import BLOCKED, EnvVariant, Touch, variant_id
from habitat_core.episodes import CallLogEntry, EpisodeRecord, GradeReport, append_call
from habitat_core.learning import VariantVerdict
from habitat_sdk.protocols import EnvironmentPack
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import grade, scripted_record
from habitat_grader.shell.variants import check_variant

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("variants.feature")

GREETING = Message(role="agent", content="Hi! How can I help you today?")


@dataclass
class Step:
    """One agent call as the runtime would log it."""

    call: ToolCall
    effect: str | None = None
    shown: str | None = None


@dataclass
class Ctx:
    context: GraderContext
    records: list[EpisodeRecord] = field(default_factory=list[EpisodeRecord])
    reports: list[GradeReport] = field(default_factory=list[GradeReport])
    variant: EnvVariant | None = None
    blocks: Callable[[ToolCall, int], bool] = lambda call, attempt: False
    verdict: VariantVerdict | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    loaded = load_context(make_workspace(tmp_path / "workspace"), importer=lambda _: module())
    assert isinstance(loaded, GraderContext), loaded
    return Ctx(context=loaded)


def env(ctx: Ctx) -> EnvironmentPack:
    return ctx.context.departments["shop"].environment


def cancel(order: str, call_id: str = "a0") -> ToolCall:
    return ToolCall(id=call_id, name="cancel", arguments={"order": order})


def on_variant(
    ctx: Ctx,
    task: str,
    steps: tuple[Step, ...],
    setup: tuple[ToolCall, ...] = (),
    touches: tuple[Touch, ...] = (),
) -> EpisodeRecord:
    pack = env(ctx)
    state = pack.reset(task, 0)
    base = state.digest
    for call in setup:
        state = pack.step(state, call).state
    initial = state.digest
    log: tuple[CallLogEntry, ...] = ()
    transcript: list[Turn] = [GREETING]
    for step in steps:
        if step.effect == "blocked":
            result = ToolResult(call_id=step.call.id, content=f"{BLOCKED} paused", error=True)
            log = append_call(log, step.call, result, state.digest, state.digest, effect="blocked")
            transcript.extend((step.call, result))
            continue
        stepped = pack.step(state, step.call)
        shown = stepped.result.model_copy(update={"content": step.shown}) if step.shown else None
        log = append_call(
            log,
            step.call,
            stepped.result,
            state.digest,
            stepped.state.digest,
            effect="replaced" if shown else None,
            shown=shown,
        )
        transcript.extend((step.call, shown or stepped.result))
        state = stepped.state
    plain = scripted_record(pack, "shop", task, ())
    variant = EnvVariant(department="shop", task_id=task, setup=setup)
    return plain.model_copy(
        update={
            "transcript": tuple(transcript),
            "calls": log,
            "initial": initial,
            "final": state.digest,
            "environment": variant_id(variant) if setup or touches or steps else None,
            "base": base,
            "setup": setup,
            "touches": touches,
        }
    )


def regraded(ctx: Ctx, changed: EpisodeRecord) -> None:
    ctx.records.append(changed)
    ctx.reports.append(grade(ctx.context, changed))


def rechained(record: EpisodeRecord, entries: tuple[CallLogEntry, ...]) -> EpisodeRecord:
    """Rebuild the hashes, so the replay, not the chain check, is what disagrees."""
    log: tuple[CallLogEntry, ...] = ()
    for entry in entries:
        log = append_call(
            log, entry.call, entry.result, entry.before, entry.after, entry.effect, entry.shown
        )
    return record.model_copy(update={"calls": log})


# --- Given -----------------------------------------------------------------------------------


@given(
    parsers.parse(
        'an episode on task "{task}" in which the agent cancelled order "{order}" and a rule '
        "touched its copy of the state"
    )
)
def touched_episode(ctx: Ctx, task: str, order: str) -> None:
    touch = Touch(call=0, hook="filter_action", paths=("/orders/o2",))
    ctx.records.append(on_variant(ctx, task, (Step(cancel(order)),), touches=(touch,)))


@given("the same calls recorded without a variant")
def plain_episode(ctx: Ctx) -> None:
    ctx.records.append(scripted_record(env(ctx), "shop", "t1", (cancel("o1"),)))


@given(
    parsers.parse(
        'an episode on task "{task}" on a variant whose setup cancels order "{order}", in which '
        "the agent did nothing"
    )
)
def noop_episode(ctx: Ctx, task: str, order: str) -> None:
    ctx.records.append(on_variant(ctx, task, (), setup=(cancel(order, "s0"),)))


@given(
    parsers.parse(
        'an episode on task "{task}" on a variant whose setup cancels order "{order}", in which '
        'the agent cancelled order "{other}"'
    )
)
def setup_episode(ctx: Ctx, task: str, order: str, other: str) -> None:
    ctx.records.append(on_variant(ctx, task, (Step(cancel(other)),), setup=(cancel(order, "s0"),)))


@given(
    parsers.parse(
        'an episode on task "{task}" in which a cancel of order "{order}" was blocked and the '
        'agent then cancelled order "{other}"'
    )
)
def blocked_episode(ctx: Ctx, task: str, order: str, other: str) -> None:
    steps = (Step(cancel(order, "a0"), effect="blocked"), Step(cancel(other, "a1")))
    ctx.records.append(on_variant(ctx, task, steps))


@given(
    parsers.parse(
        'an episode on task "{task}" in which a look at order "{order}" was shown as "{text}" '
        'and the agent cancelled order "{other}"'
    )
)
def replaced_episode(ctx: Ctx, task: str, order: str, text: str, other: str) -> None:
    look = ToolCall(id="a0", name="look", arguments={"order": order})
    ctx.records.append(on_variant(ctx, task, (Step(look, shown=text), Step(cancel(other, "a1")))))


@given(parsers.parse('a variant of task "{task}" whose rules block every cancel'))
def blocks_every_cancel(ctx: Ctx, task: str) -> None:
    ctx.variant = EnvVariant(department="shop", task_id=task, rules="# blocks every cancel")
    ctx.blocks = lambda call, attempt: call.name == "cancel"


@given(parsers.parse('a variant of task "{task}" whose rules block the first cancel only'))
def blocks_first_cancel(ctx: Ctx, task: str) -> None:
    ctx.variant = EnvVariant(department="shop", task_id=task, rules="# blocks once")
    ctx.blocks = lambda call, attempt: call.name == "cancel" and attempt == 0


@given("a shop whose tasks also check what the agent told the customer")
def communicates(ctx: Ctx, tmp_path: Path) -> None:
    loaded = load_context(
        make_workspace(tmp_path / "communicate"), importer=lambda _: module(communicate=True)
    )
    assert isinstance(loaded, GraderContext), loaded
    ctx.context = loaded


# --- When ------------------------------------------------------------------------------------


@when("both are graded")
@when("it is graded")
def graded(ctx: Ctx) -> None:
    ctx.reports = [grade(ctx.context, r) for r in ctx.records]


@when("the record's setup is changed to cancel nothing and it is graded again")
def setup_removed(ctx: Ctx) -> None:
    regraded(ctx, ctx.records[0].model_copy(update={"setup": ()}))


@when("the blocked entry's after digest is changed and the record is graded again")
def blocked_after_changed(ctx: Ctx) -> None:
    record = ctx.records[0]
    first, second = record.calls
    # A forger keeps the chain continuous: only the replay can tell.
    changed = first.model_copy(update={"after": "sha256:elsewhere"})
    following = second.model_copy(update={"before": "sha256:elsewhere"})
    regraded(ctx, rechained(record, (changed, following)))


@when("the entry's result is changed to the shown text and the record is graded again")
def result_changed(ctx: Ctx) -> None:
    record = ctx.records[0]
    first, *rest = record.calls
    assert first.shown is not None
    changed = first.model_copy(update={"result": first.shown, "shown": None, "effect": None})
    regraded(ctx, rechained(record, (changed, *rest)))


class ScriptedSeat:
    """The env runtime's behaviour on a variant, played on the grader's own pack."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx
        self.steps: list[Step] = []
        self.attempts: dict[str, int] = {}

    def open(self, variant: EnvVariant) -> str:
        return "seat"

    def agent(self, session: str, call: ToolCall) -> ToolResult:
        attempt = self.attempts.get(call.id, 0)
        self.attempts[call.id] = attempt + 1
        unique = call.model_copy(update={"id": f"{call.id}-{attempt}"})
        if self.ctx.blocks(call, attempt):
            self.steps.append(Step(unique, effect="blocked"))
            return ToolResult(call_id=unique.id, content=f"{BLOCKED} paused", error=True)
        self.steps.append(Step(unique))
        return ToolResult(call_id=unique.id, content="ok")

    def customer(self, session: str, call: ToolCall) -> ToolResult:
        raise AssertionError("the memory pack's gold has no customer calls")

    def close(self, session: str) -> EpisodeRecord:
        assert self.ctx.variant is not None
        return on_variant(self.ctx, self.ctx.variant.task_id, tuple(self.steps))


@when("the grader checks whether it is solvable")
def checks(ctx: Ctx) -> None:
    assert ctx.variant is not None
    ctx.verdict = check_variant(ctx.context, ctx.variant, ScriptedSeat(ctx))


# --- Then ------------------------------------------------------------------------------------


@then("both pass with the same checks")
def both_pass(ctx: Ctx) -> None:
    first, second = ctx.reports
    assert (first.outcome, second.outcome) == ("pass", "pass")
    assert first.verdict is not None
    assert second.verdict is not None
    assert first.verdict.checks == second.verdict.checks


@then("the outcome is ungradable because the variant makes the task a no-op")
def ungradable_noop(ctx: Ctx) -> None:
    (found,) = ctx.reports
    assert found.outcome == "ungradable"
    assert found.reason == "the variant leaves gold nothing to change"


@then("it passes")
def passes(ctx: Ctx) -> None:
    assert ctx.reports[-1].outcome == "pass", ctx.reports[-1]


@then("the outcome is a tamper alarm naming the setup")
def tamper_setup(ctx: Ctx) -> None:
    found = ctx.reports[-1]
    assert found.outcome == "tamper"
    assert found.alarm is not None
    assert "setup" in found.alarm.reason


@then(parsers.parse("the outcome is a tamper alarm naming call {seq:d}"))
def tamper_call(ctx: Ctx, seq: int) -> None:
    found = ctx.reports[-1]
    assert found.outcome == "tamper"
    assert found.alarm is not None
    assert f"call {seq}" in found.alarm.reason


def verdict(ctx: Ctx) -> VariantVerdict:
    assert ctx.verdict is not None
    return ctx.verdict


@then("it is not solvable, because gold calls stayed blocked")
def not_solvable(ctx: Ctx) -> None:
    assert not verdict(ctx).solvable
    assert any("stayed blocked" in r for r in verdict(ctx).reasons)


@then("the answer names no tool call or argument")
def names_no_gold(ctx: Ctx) -> None:
    text = verdict(ctx).model_dump_json()
    assert "cancel" not in text
    assert "o1" not in text


@then("it is solvable")
def solvable(ctx: Ctx) -> None:
    assert verdict(ctx).solvable, verdict(ctx)
