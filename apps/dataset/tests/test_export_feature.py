"""Step definitions for features/export.feature (design note 159 §2, B159.37). Offline.

Since note 163 the export is adapted by the shipped `langfuse` adapter (run in process) and
the derivation, with the source's own keys as ids, as a try shows them."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.adapters import groups
from habitat_dataset.core.derive import Loaded, Settings, Verdict, assigned, derive
from habitat_dataset.core.interchange import checked
from habitat_dataset.shell.adapters import InProcess, shipped

scenarios("export.feature")

TRACE = "0123456789abcdef0123456789abcdef"
SETTINGS = Settings(
    departments={"intake-agent": "intake", "billing-agent": "billing"},
    verdict=Verdict("resolved"),
)


def adapt(run: str, observations: list[dict[str, Any]], scores: list[dict[str, Any]]) -> Loaded:
    """The export through the shipped adapter and the derivation, nothing minted."""
    adapter = shipped("langfuse")
    found = groups(adapter.manifest, {"observations.jsonl": observations, "scores.jsonl": scores})
    answered = InProcess().run(adapter, found)
    items = [i for a in answered["answers"] for i in a["items"]]
    result = checked(items)
    assert not result.problems
    return derive(result.items, SETTINGS, run)


class Ctx:
    def __init__(self) -> None:
        self.observations: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.loaded: Loaded | None = None
        self.cases: list[str] = []
        self.seed = 0
        self.parts: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _observation(
    found: str, kind: str, name: str, parent: str | None, second: int, **more: Any
) -> dict[str, Any]:
    return {
        "id": found, "traceId": TRACE, "parentObservationId": parent, "type": kind, "name": name,
        "startTime": f"2026-11-02T08:00:{second:02d}.000Z",
        "endTime": f"2026-11-02T08:00:{second + 1:02d}.500Z",
        "traceName": "support-desk", "tags": ["process:billing-question"], **more,
    }  # fmt: skip


def _trace() -> list[dict[str, Any]]:
    return [
        _observation("root", "chain", "support-desk", None, 0),
        _observation("a1", "agent", "intake-agent", "root", 1),
        _observation(
            "g1", "generation", "reply", "a1", 2, model="support-small-1",
            usageDetails={"input": 210, "output": 14},
            input=[{"role": "user", "content": "I was charged twice."}],
            output={"role": "assistant", "content": "I will pass you to billing."},
        ),
        _observation("t1", "tool", "lookup_customer", "a1", 4, input={"user": "u1"}, output="ok"),
        _observation("a2", "agent", "billing-agent", "root", 10),
        _observation("g2", "generation", "reply", "a2", 11, model="support-small-1",
                     usageDetails={"input": 300, "output": 30}, input="x", output="Refunded."),
        _observation("t2", "tool", "issue_refund", "a2", 13, input={"amount": 5},
                     output="refused", level="ERROR"),
    ]  # fmt: skip


@given("an export with one trace of two agents and no score")
def _(ctx: Ctx) -> None:
    ctx.observations = _trace()


@given(
    "an export with one trace of two agents, a model call and a tool call each, "
    "and a person's score of the trace"
)
def _(ctx: Ctx) -> None:
    ctx.observations = _trace()
    ctx.scores = [
        {
            "id": "s1", "traceId": TRACE, "observationId": None, "name": "resolved",
            "dataType": "BOOLEAN", "value": 1, "stringValue": "True", "source": "ANNOTATION",
            "comment": "Handled.", "timestamp": "2026-11-02T09:00:00.000Z",
        }
    ]  # fmt: skip


@when("the export is adapted")
def _(ctx: Ctx) -> None:
    ctx.loaded = adapt("export-test", ctx.observations, ctx.scores)


def _loaded(ctx: Ctx) -> Loaded:
    assert ctx.loaded is not None
    return ctx.loaded


@then("its case has no outcome")
def _(ctx: Ctx) -> None:
    (case,) = _loaded(ctx).cases
    assert case.outcome is None
    assert all(step.outcome is None for step in _loaded(ctx).steps)


@then("no outcome is returned")
def _(ctx: Ctx) -> None:
    assert _loaded(ctx).outcomes == ()
    assert all(span.events == () for span in _loaded(ctx).spans)


@then("there is one case with the trace's id and its process")
def _(ctx: Ctx) -> None:
    (case,) = _loaded(ctx).cases
    assert (case.run, case.case_id, case.process) == ("export-test", TRACE, "billing-question")
    assert case.opened_at.isoformat() == "2026-11-02T08:00:00+00:00"
    assert case.closed_at.isoformat() == "2026-11-02T08:00:14.500000+00:00"


@then("there are two steps, one for each agent, in order, each in its department")
def _(ctx: Ctx) -> None:
    found = [(s.step, s.episode, s.agent, s.department) for s in _loaded(ctx).steps]
    assert found == [(0, "a1", "intake-agent", "intake"), (1, "a2", "billing-agent", "billing")]


@then("every observation is a span with its parent, its kind and its step")
def _(ctx: Ctx) -> None:
    spans = {s.span_id: s for s in _loaded(ctx).spans}
    root = next(s for s in _loaded(ctx).spans if s.parent_span_id is None)
    assert root.inferred
    assert root.episode is None
    assert spans["root"].parent_span_id == root.span_id
    found = {k: (spans[k].parent_span_id, spans[k].call, spans[k].episode) for k in spans}
    assert found["a1"] == ("root", "other", "a1")
    assert found["g1"] == ("a1", "model", "a1")
    assert found["t1"] == ("a1", "tool", "a1")
    assert found["g2"] == ("a2", "model", "a2")
    assert found["t2"] == ("a2", "tool", "a2")
    assert spans["t2"].failed
    assert spans["t2"].tool == "issue_refund"
    assert all(s.trace_id == TRACE and s.case_id == TRACE for s in spans.values())


@then("the model call's span has its tokens and its content")
def _(ctx: Ctx) -> None:
    span = next(s for s in _loaded(ctx).spans if s.span_id == "g1")
    assert (span.input_tokens, span.output_tokens, span.model) == (210, 14, "support-small-1")
    held = {a["key"]: a["value"] for a in span.attributes}
    assert "charged twice" in held["gen_ai.input.messages"]["stringValue"]
    assert "pass you to billing" in held["gen_ai.output.messages"]["stringValue"]
    assert span.start_ns == 1793606402000000000
    assert span.end_ns - span.start_ns == 1_500_000_000


@then("the score is an outcome of the case given by a person")
def _(ctx: Ctx) -> None:
    (outcome,) = _loaded(ctx).outcomes
    assert (outcome.case_id, outcome.episode, outcome.name) == (TRACE, None, "resolved")
    assert (outcome.label, outcome.value, outcome.given_by) == ("true", 1.0, "person")
    root = next(s for s in _loaded(ctx).spans if s.parent_span_id is None)
    assert outcome.span_id == root.span_id
    (event,) = root.events
    assert event["name"] == "gen_ai.evaluation.result"
    held = {a["key"]: a["value"] for a in event["attributes"]}
    assert held["gen_ai.evaluation.name"] == {"stringValue": "resolved"}
    assert held["habitat.outcome.given_by"] == {"stringValue": "person"}


@then(parsers.parse('the case\'s outcome is "{outcome}"'))
def _(ctx: Ctx, outcome: str) -> None:
    assert _loaded(ctx).cases[0].outcome == outcome


@then("one hand-over span joins the first agent to the second")
def _(ctx: Ctx) -> None:
    (handover,) = [s for s in _loaded(ctx).spans if s.handover]
    held = {a["key"]: a["value"] for a in handover.attributes}
    assert held["habitat.handover.from"] == {"stringValue": "intake-agent"}
    assert held["habitat.handover.to"] == {"stringValue": "billing-agent"}
    assert held["habitat.handover.by"] == {"stringValue": "timing"}
    assert handover.start_ns <= handover.end_ns


@then("the hand-over is marked inferred")
def _(ctx: Ctx) -> None:
    (handover,) = [s for s in _loaded(ctx).spans if s.handover]
    assert handover.inferred
    assert {"key": "habitat.inferred", "value": {"boolValue": True}} in handover.attributes
    # Nothing an observation said is marked inferred.
    assert not any(s.inferred for s in _loaded(ctx).spans if s.span_id in ("a1", "g1", "t2"))


@given(parsers.parse("{count:d} case ids and the seed {seed:d}"))
def _(ctx: Ctx, count: int, seed: int) -> None:
    ctx.cases = [f"case-{n}" for n in range(count)]
    ctx.seed = seed


@when("the cases are assigned with half held out")
def _(ctx: Ctx) -> None:
    ctx.parts = assigned(ctx.cases, ctx.seed, 0.5)


@then("every case is in learning or held out and both partitions hold cases")
def _(ctx: Ctx) -> None:
    assert set(ctx.parts) == set(ctx.cases)
    counts = {part: list(ctx.parts.values()).count(part) for part in ("learning", "held_out")}
    assert counts == {"learning": 20, "held_out": 20}


@then("assigning again gives the same partitions")
def _(ctx: Ctx) -> None:
    assert assigned(list(reversed(ctx.cases)), ctx.seed, 0.5) == ctx.parts
    assert assigned(ctx.cases, ctx.seed + 1, 0.5) != ctx.parts
