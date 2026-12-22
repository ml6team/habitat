"""Step definitions for features/harness_confirmation.feature (design note 170: a claim is
registered and confirmed once, at an experiment run's end). The synthetic world's loops, as
the deciding loops of note 166 play them under version 2 of the evidence protocol."""

from dataclasses import replace
from pathlib import Path

import pytest
from habitat_core.classes import base_task
from habitat_core.events import (
    CheckPlayed,
    ConfirmationRead,
    ConfirmationRegistered,
    ExperimentRunEnded,
    VisitsReplayed,
)
from habitat_core.evidence_rows import register_of
from habitat_core.lab_types import lab_config_id
from pytest_bdd import given, parsers, scenarios, then, when

from . import test_harness_decisions_feature as decisions
from . import test_harness_evidence_2_feature as evidence_2
from .test_harness_decisions_feature import Ctx

scenarios("harness_confirmation.feature")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return decisions.ctx.__wrapped__(tmp_path)  # type: ignore[attr-defined]


def _all(ctx: Ctx) -> list[object]:
    return [e.payload for _, log in ctx.logs for e in log]


def _of[T](ctx: Ctx, kind: type[T]) -> list[T]:
    return [p for p in _all(ctx) if isinstance(p, kind)]


def _registered(ctx: Ctx) -> ConfirmationRegistered:
    (found,) = _of(ctx, ConfirmationRegistered)
    return found


def _read(ctx: Ctx) -> ConfirmationRead:
    (found,) = _of(ctx, ConfirmationRead)
    return found


def _confirming(ctx: Ctx) -> list[VisitsReplayed]:
    return [r for r in _of(ctx, VisitsReplayed) if r.purpose == "confirmation"]


# --- The world and the spec ----------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    decisions.world(ctx)


@given(
    parsers.parse(
        "a deciding spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    decisions.spec(ctx, agents, plays, n)


@given(parsers.parse("the lab agent decides in {loops:d} loops an experiment run"))
def loops(ctx: Ctx, loops: int) -> None:
    decisions.loops(ctx, loops)


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    decisions.fixes(ctx)


@given("the spec sets the evidence protocol 2")
def protocol(ctx: Ctx) -> None:
    evidence_2.protocol(ctx)


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    decisions.lab_script(ctx, loop, script)


@given(
    parsers.parse('Kai\'s tasks "{learning}" are in the learning partition and "{held}" held out')
)
def partitions(ctx: Ctx, learning: str, held: str) -> None:
    decisions.partitions(ctx, learning, held)


@given(parsers.parse("the spec confirms the experiment runs with at most {groups:d} groups"))
def confirms(ctx: Ctx, groups: int) -> None:
    ctx.harness["confirm"] = {"groups": groups}


@given(
    parsers.parse(
        "Kai holds {n:d} fresh held-out tasks beyond its survey, each failing by a transfer"
    )
)
def pool(ctx: Ctx, n: int) -> None:
    ctx.world = replace(
        ctx.world, confirm_pool={"kai": tuple((f"c{i}", "transfer") for i in range(1, n + 1))}
    )


@when("the experiment plays its deciding loops")
def plays(ctx: Ctx) -> None:
    decisions.plays(ctx)


@when("the experiment plays its deciding loops, each run twice")
def plays_twice(ctx: Ctx) -> None:
    decisions.plays_twice(ctx)


# --- What must not happen ------------------------------------------------------------------------


@then("no confirmation was registered")
def none_registered(ctx: Ctx) -> None:
    assert not _of(ctx, ConfirmationRegistered)
    assert not _of(ctx, ConfirmationRead)


@then("no replay was played for a confirmation")
def none_played(ctx: Ctx) -> None:
    assert not _confirming(ctx)


@then("the confirmation's split manifest holds none of the tasks the held-out replays played")
def manifest_fresh(ctx: Ctx) -> None:
    used = {
        base_task(t.task) for r in _of(ctx, VisitsReplayed) if r.purpose == "held_out"
        for t in r.targets
    }  # fmt: skip
    assert used, "the experiment measured on no held-out task"
    assert not used & set(_registered(ctx).registration.manifest)


@then(parsers.parse("the confirmation's split manifest holds {n:d} groups"))
def manifest_holds(ctx: Ctx, n: int) -> None:
    assert len(_registered(ctx).registration.manifest) == n


@then(parsers.parse('the confirmation reads "{claim}"'))
def reads(ctx: Ctx, claim: str) -> None:
    assert _read(ctx).reading.claim == claim, _read(ctx).reading.text


@then(parsers.parse('it says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    texts = [_read(ctx).reading.text, _registered(ctx).registration.insufficient]
    assert any(words in t for t in texts), texts


@then("one confirmation was registered and read once")
def once(ctx: Ctx) -> None:
    assert len(_of(ctx, ConfirmationRegistered)) == 1
    assert len(_of(ctx, ConfirmationRead)) == 1


@then("the confirmation's replays played each group once an arm")
def each_once(ctx: Ctx) -> None:
    played = [base_task(t.task) for r in _confirming(ctx) for t in r.targets]
    assert sorted(played) == sorted(_registered(ctx).registration.manifest)
    assert all(len(arm) == 1 for r in _confirming(ctx) for arm in (*r.changed, *r.unchanged))


# --- What it gives -------------------------------------------------------------------------------


@then("the confirmation was registered after the end check and before the experiment run's end")
def in_order(ctx: Ctx) -> None:
    payloads = _all(ctx)
    end = max(i for i, p in enumerate(payloads) if isinstance(p, CheckPlayed) and p.kind == "end")
    registered = next(i for i, p in enumerate(payloads) if isinstance(p, ConfirmationRegistered))
    read = next(i for i, p in enumerate(payloads) if isinstance(p, ConfirmationRead))
    ended = next(i for i, p in enumerate(payloads) if isinstance(p, ExperimentRunEnded))
    assert end < registered < read < ended


@then("it registers Kai's configuration in effect against the experiment run's start")
def against_start(ctx: Ctx) -> None:
    registration = _registered(ctx).registration
    (check,) = [c for c in _of(ctx, CheckPlayed) if c.kind == "end"]
    assert registration.agents == ("kai",)
    assert registration.parent == lab_config_id(ctx.start(1))
    assert registration.candidate == lab_config_id(check.in_effect)
    assert registration.digest == _registered(ctx).digest == _read(ctx).registration


@then("the confirmation read the end check's visits as slices")
def slices(ctx: Ctx) -> None:
    (check,) = [c for c in _of(ctx, CheckPlayed) if c.kind == "end"]
    visits = {v.visit for v in check.verdicts}
    assert visits <= {s.name for s in _read(ctx).reading.slices}
    assert all(s.source == "process" for s in _read(ctx).reading.slices if s.name in visits)


@then(parsers.parse('the confirmation\'s replays have the purpose "{purpose}"'))
def purpose_is(ctx: Ctx, purpose: str) -> None:
    assert _confirming(ctx)
    assert all(r.purpose == purpose for r in _confirming(ctx))


@then("the register over the experiment's replays shows every group of the manifest used")
def used_in_register(ctx: Ctx) -> None:
    register = register_of([("an-experiment", r) for r in _of(ctx, VisitsReplayed)])
    used = {g.group for g in register.groups if g.uses}
    assert set(_registered(ctx).registration.manifest) <= used


def _report(ctx: Ctx) -> tuple[str, ...]:
    (ended,) = _of(ctx, ExperimentRunEnded)
    return ended.report


@then(parsers.parse('the experiment run\'s report gives "{words}" under its claims'))
def report_gives(ctx: Ctx, words: str) -> None:
    lines = list(_report(ctx))
    claims = lines.index("Claims:")
    assert any(words in line for line in lines[claims:]), lines[claims:]


@then(parsers.parse('the experiment run\'s report says "{words}"'))
def report_says(ctx: Ctx, words: str) -> None:
    assert any(words in line for line in _report(ctx)), _report(ctx)
