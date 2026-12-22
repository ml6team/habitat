"""Step definitions for features/person_answers_gates.feature (design notes 083 and 121).

Offline. A person runs the context gate by hand in supervised mode; the gate defers to the
requests queue, and a scripted person job under the real orchestrator answers it, as the stack
does without an autopilot. Replaces B083.11, which needed the autopilot to run the gate."""

import time

from habitat_core.context import context_id
from habitat_core.registry import active_artefact, registry
from habitat_core.requests import request_rows
from habitat_core.scorecard import scorecard
from habitat_core.state import check
from pytest_bdd import given, parsers, scenarios, then, when

from .test_person_in_the_stack_feature import (
    CANDIDATE,
    DIGEST,
    Ctx,
    ctx,
    episode,
    new_orchestrator,
    recommendation_waits,
    request_on,
    run_until,
)

__all__ = ["ctx"]

scenarios("person_answers_gates.feature")


@given("fake services and the real orchestrator on a workspace with a proposed context for ava")
def workspace_with_candidate(ctx: Ctx) -> None:
    episode(ctx, "2", "pass", False)
    new_orchestrator(ctx)


@given("a scripted person job serving the workspace run")
def person_job(ctx: Ctx) -> None:
    result = ctx.cli(
        "jobs", "submit", "person", "--workspace", str(ctx.root), "--scripted", str(ctx.script),
        "--interval", "1",
    )  # fmt: skip
    assert result.exit_code == 0, result.output


@when("a person runs the context gate on that candidate in supervised mode")
def gate_by_hand(ctx: Ctx) -> None:
    recommendation_waits(ctx)
    ctx.decision_request = request_on(ctx.log(), "decision")

    def answered() -> bool:
        rows = [r for r in request_rows(ctx.log()) if r.seq == ctx.decision_request]
        return bool(rows) and rows[0].state == "answered"

    run_until(ctx, answered)
    time.sleep(0.1)


@then(
    parsers.parse(
        'the gate\'s decision was answered through its request by "{who}" as a simulated person, '
        "with its digest"
    )
)
def gate_answered(ctx: Ctx, who: str) -> None:
    log = ctx.log()
    (row,) = [r for r in request_rows(log) if r.seq == ctx.decision_request]
    assert (row.state, row.answered_by, row.answerer) == ("answered", "simulated_person", who)
    assert row.answerer_digest == DIGEST
    assert row.answer == "ArtefactPromoted"
    assert check(log) == ()


@then("the candidate is the agent's active context")
def candidate_active(ctx: Ctx) -> None:
    assert active_artefact(registry(ctx.log()), "ava", "context") == context_id(CANDIDATE)


@then("no autopilot job exists")
def no_autopilot(ctx: Ctx) -> None:
    kinds = {v.job.spec.kind for v in ctx.jobs()}
    assert kinds == {"person"}, kinds


@then("the scorecard counts the decision as decided by people, none of them real")
def decided_by_simulated(ctx: Ctx) -> None:
    environment = scorecard(ctx.log()).environment
    assert environment.decided.all is not None
    assert environment.decided.all > 0
    assert environment.decided.real == 0
