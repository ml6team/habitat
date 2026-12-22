"""Step definitions for features/stage_join.feature (design note 145 §2e).

The two logs are cut from the stage's graduated fixture run (web/tests/fixtures/stage-run/),
which holds both runs' events in one log: the comparison's up to its claim, then the gate's,
appended again under a gate run of their own with its own RunStarted.
"""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_core.events import (
    ArtefactPromoted,
    ComparisonClaimed,
    GateDecided,
    Log,
    PersonRequested,
    RunStarted,
    append,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.stage_join import join_logs

scenarios("stage_join.feature")

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "web"
    / "tests"
    / "fixtures"
    / "stage-run"
    / "graduated"
    / "events.jsonl"
)


@dataclass
class Ctx:
    comparison: Log = ()
    gate: Log = ()
    joined: Log = ()


def whole() -> Log:
    # An image that holds the packages alone has no web fixtures: the join is checked in the
    # repository.
    if not FIXTURE.is_file():
        pytest.skip("the stage's fixture runs are not in this checkout")
    loaded = load(FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    return loaded.log


def split() -> tuple[Log, Log]:
    """The comparison's events through its claim, and the rest as a gate run of their own."""
    log = whole()
    claimed = next(e.seq for e in log if isinstance(e.payload, ComparisonClaimed))
    comparison = log[: claimed + 1]
    started = log[0].payload
    assert isinstance(started, RunStarted)
    gate: Log = ()
    first = log[claimed + 1]
    gate = append(
        gate,
        run="gate-run",
        at=first.at - timedelta(seconds=1),
        actor=log[0].actor,
        payload=started.model_copy(update={"run_id": "gate-run"}),
    )
    offset = claimed + 1 - len(gate)
    for e in log[claimed + 1 :]:
        payload = e.payload
        # The gate's own numbering: what names an event names it in the gate run.
        if isinstance(payload, PersonRequested) and payload.subject.kind == "decision":
            subject = payload.subject.model_copy(
                update={"id": str(int(payload.subject.id) - offset)}
            )
            payload = payload.model_copy(update={"subject": subject})
        if isinstance(payload, ArtefactPromoted):
            payload = payload.model_copy(
                update={
                    "request": None if payload.request is None else payload.request - offset,
                    "gate": None if payload.gate is None else payload.gate - offset,
                }
            )
        gate = append(gate, run="gate-run", at=e.at, actor=e.actor, payload=payload)
    return comparison, gate


@given("a comparison's log and a gate log that holds only its RunStarted", target_fixture="ctx")
def only_started() -> Ctx:
    comparison, gate = split()
    return Ctx(comparison=comparison, gate=gate[:1])


@given("a comparison's log and the log of the gate that followed it", target_fixture="ctx")
def both() -> Ctx:
    comparison, gate = split()
    return Ctx(comparison=comparison, gate=gate)


@when("the two are joined")
def joined(ctx: Ctx) -> None:
    ctx.joined = join_logs(ctx.comparison, ctx.gate)


@then("the joined log holds the comparison's events, in order, under the comparison's run")
def same_events(ctx: Ctx) -> None:
    assert [e.payload for e in ctx.joined] == [e.payload for e in ctx.comparison]
    assert {e.run for e in ctx.joined} == {ctx.comparison[0].run}


@then(
    "the joined log loads and holds every event of both but the gate's RunStarted, in order of time"
)
def every_event(ctx: Ctx) -> None:
    loaded = load(export_jsonl(ctx.joined))
    assert isinstance(loaded, Loaded), loaded
    assert len(ctx.joined) == len(ctx.comparison) + len(ctx.gate) - 1
    assert [e.seq for e in ctx.joined] == list(range(len(ctx.joined)))
    assert all(a.at <= b.at for a, b in zip(ctx.joined, ctx.joined[1:], strict=False))
    assert sum(isinstance(e.payload, RunStarted) for e in ctx.joined) == 1
    # The joined log is the fixture's own story, payload for payload.
    assert [e.payload for e in ctx.joined] == [e.payload for e in whole()]


@then("the request names the joined number of the gate's decision")
def request_names_decision(ctx: Ctx) -> None:
    decided = next(e.seq for e in ctx.joined if isinstance(e.payload, GateDecided))
    asked = next(e.payload for e in ctx.joined if isinstance(e.payload, PersonRequested))
    assert asked.subject.id == str(decided)


@then("the promotion names the joined numbers of the request and of the decision")
def promotion_names_both(ctx: Ctx) -> None:
    decided = next(e.seq for e in ctx.joined if isinstance(e.payload, GateDecided))
    asked = next(e.seq for e in ctx.joined if isinstance(e.payload, PersonRequested))
    promoted = [e.payload for e in ctx.joined if isinstance(e.payload, ArtefactPromoted)][-1]
    assert promoted.request == asked
    assert promoted.gate == decided
