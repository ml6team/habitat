"""Step definitions for features/derive.feature (design note 163 §5). Offline and pure: items
written by hand, or made by an adapter run through the kit's loop."""

import hashlib
from typing import Any

import pytest
from habitat_core import adapter_kit
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.adapters import kit_groups
from habitat_dataset.core.derive import Loaded, Settings, SpanRow, Verdict
from habitat_dataset.core.interchange import checked

from .adapting import derived, evaluation, group, span

scenarios("derive.feature")


class Ctx:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.loaded: Loaded | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _loaded(ctx: Ctx) -> Loaded:
    assert ctx.loaded is not None
    return ctx.loaded


def _attributes(row: SpanRow) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for pair in row.attributes:
        value = pair["value"]
        found[pair["key"]] = next(iter(value.values())) if value else None
    return found


def _source(row: SpanRow) -> tuple[str, str] | None:
    held = _attributes(row)
    if "habitat.source.span" not in held:
        return None
    return held["habitat.source.trace"], held["habitat.source.span"]


def _row(ctx: Ctx, trace: str, key: str) -> SpanRow:
    return next(r for r in _loaded(ctx).spans if _source(r) == (trace, key))


def _conversation(trace: str, at: int, conversation: str | None = "conv-1") -> list[dict[str, Any]]:
    extra = {} if conversation is None else {"gen_ai.conversation.id": conversation}
    return [
        span(
            trace,
            "a",
            at=at,
            length=4,
            name="agent",
            attributes={
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": "desk",
                **extra,
            },
        ),
        span(
            trace,
            "m",
            parent="a",
            at=at + 1,
            name="chat",
            attributes={"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 10, **extra},
        ),
    ]


@given(parsers.parse('a span of trace "{trace}" and an evaluation of trace "{other}"'))
def _(ctx: Ctx, trace: str, other: str) -> None:
    ctx.items = [span(trace, "s1"), evaluation("resolved", {"trace": other}, label="true")]


@given("an agent span with a model span and an execute_tool span under it")
def _(ctx: Ctx) -> None:
    ctx.items = [
        span(
            "t1",
            "a",
            length=5,
            name="desk",
            attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "desk"},
        ),
        span(
            "t1",
            "m",
            parent="a",
            at=1,
            name="chat",
            attributes={"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 5},
        ),
        span(
            "t1",
            "x",
            parent="a",
            at=2,
            name="lookup",
            attributes={
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": "lookup",
                "gen_ai.usage.input_tokens": 5,
            },
        ),
    ]


@given(
    "a model span carrying gen_ai.system, gen_ai.usage.reasoning_tokens and messages as JSON text"
)
def _(ctx: Ctx) -> None:
    ctx.items = [
        span(
            "t1",
            "a",
            length=5,
            name="desk",
            attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "desk"},
        ),
        span(
            "t1",
            "m",
            parent="a",
            at=1,
            name="chat",
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.system": "acme",
                "gen_ai.usage.reasoning_tokens": 42,
                "gen_ai.usage.input_tokens": 7,
                "gen_ai.output.messages": '[{"role": "assistant", "content": "done"}]',
            },
        ),
    ]


@given(
    parsers.parse(
        'a model span with gen_ai.response.id "{response}" '
        "and an evaluation whose subject is that response id"
    )
)
def _(ctx: Ctx, response: str) -> None:
    ctx.items = [
        span(
            "t1",
            "m",
            name="chat",
            attributes={"gen_ai.operation.name": "chat", "gen_ai.response.id": response},
        ),
        evaluation("groundedness", {"response_id": response}, score=0.8),
    ]


@given(
    parsers.parse(
        'the spans of three traces sharing the conversation "{conversation}" from one source'
    )
)
@given(parsers.parse('the spans of three traces sharing the conversation "{conversation}"'))
def _(ctx: Ctx, conversation: str) -> None:
    ctx.items = [
        i for n, t in enumerate(("t1", "t2", "t3")) for i in _conversation(t, n * 10, conversation)
    ]


@given(
    parsers.parse(
        'an evaluation "{name}" of the conversation "{conversation}" from a second source'
    )
)
def _(ctx: Ctx, name: str, conversation: str) -> None:
    ctx.items.append(evaluation(name, {"case": conversation}, label="resolved"))


@given(
    "three rows with a query, a response and two metric scores each, and no trace id",
    target_fixture="rows",
)
def _() -> list[dict[str, Any]]:
    return [
        {
            "query": f"question {n}",
            "response": f"answer {n}",
            "groundedness": 0.5 + n / 10,
            "relevance": 0.9,
            "at": 1_793_606_400 + n,
        }
        for n in range(3)
    ]


@given("an adapter that makes each row a case with one model span and its evaluations")
def _(ctx: Ctx, rows: list[dict[str, Any]]) -> None:
    source = (
        "from adapter_kit import kit\n\n"
        "def adapt(group):\n"
        "    (r,) = group['records']['rows']\n"
        "    trace = kit.key(group['key'])\n"
        "    items = [kit.span(r, trace=trace, span='call', name='chat', start=r['at'],\n"
        "        duration_s=1, attributes={'gen_ai.operation.name': 'chat',\n"
        "        'gen_ai.input.messages': kit.messages(('user', r['query'])),\n"
        "        'gen_ai.output.messages': kit.messages(('assistant', r['response']))})]\n"
        "    for metric in ('groundedness', 'relevance'):\n"
        "        items.append(kit.evaluation(r, name=metric, score=r[metric], given_by='judge',\n"
        "                                    at=r['at'], trace=trace, span='call'))\n"
        "    return items\n"
    )
    groups = [group([r], key=str(n)) for n, r in enumerate(rows)]
    answers = adapter_kit.run(adapter_kit.instantiate(source), kit_groups(groups))
    assert all(a["error"] is None and a["refused"] is None for a in answers), answers
    found = checked([i for a in answers for i in a["items"]])
    assert not found.problems, found.problems
    ctx.items = [i for a in answers for i in a["items"]]


@given("the spans of two traces, one of them without a conversation id")
def _(ctx: Ctx) -> None:
    ctx.items = [*_conversation("t1", 0), *_conversation("t2", 10, None)]


@given("two agent spans in one trace, the first with habitat.handover.to naming the second agent")
def _(ctx: Ctx) -> None:
    ctx.items = [
        span(
            "t1",
            "a1",
            length=3,
            name="intake",
            attributes={
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": "intake",
                "habitat.handover.to": "billing",
            },
        ),
        span(
            "t1",
            "a2",
            at=4,
            length=3,
            name="billing",
            attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "billing"},
        ),
    ]


@given("two agent spans in one trace and no stated hand-over")
def _(ctx: Ctx) -> None:
    ctx.items = [
        span(
            "t1",
            "a1",
            length=3,
            name="intake",
            attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "intake"},
        ),
        span(
            "t1",
            "a2",
            at=4,
            length=3,
            name="billing",
            attributes={"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "billing"},
        ),
    ]


@given(parsers.parse('two traces, one with the evaluation "{verdict}" and one with only "{other}"'))
def _(ctx: Ctx, verdict: str, other: str) -> None:
    ctx.items = [
        span("t1", "s1"),
        span("t2", "s1", at=10),
        evaluation(verdict, {"trace": "t1"}, label="true"),
        evaluation(other, {"trace": "t2"}, score=0.9),
    ]


@given(parsers.parse('a span of trace "{trace}" with key "{key}"'))
def _(ctx: Ctx, trace: str, key: str) -> None:
    ctx.items = [span(trace, key)]


@when("the items are derived")
def _(ctx: Ctx) -> None:
    ctx.loaded = derived(ctx.items)


@when(
    parsers.re(
        r'the items are derived with the setting "case: (?P<case>\w+)"'
        r'( and the verdict "(?P<verdict>[^"]+)")?$'
    )
)
def _(ctx: Ctx, case: str, verdict: str | None) -> None:
    ctx.loaded = derived(
        ctx.items, Settings(case=case, verdict=Verdict(verdict) if verdict else None)
    )


@when(parsers.parse('the items are derived with the verdict "{verdict}"'))
def _(ctx: Ctx, verdict: str) -> None:
    ctx.loaded = derived(ctx.items, Settings(verdict=Verdict(verdict)))


@when(parsers.parse('the items are derived under the load key "{key}"'))
def _(ctx: Ctx, key: str) -> None:
    ctx.loaded = derived(ctx.items, key=key)


@then("no outcome is derived")
def _(ctx: Ctx) -> None:
    assert _loaded(ctx).outcomes == ()


@then("the report counts one evaluation unmatched")
def _(ctx: Ctx) -> None:
    assert _loaded(ctx).counts.unmatched == 1


@then(parsers.parse('the tool span\'s call is "{tool}" and the model span\'s is "{model}"'))
def _(ctx: Ctx, tool: str, model: str) -> None:
    assert _row(ctx, "t1", "x").call == tool
    assert _row(ctx, "t1", "x").tool == "lookup"
    assert _row(ctx, "t1", "m").call == model


@then(parsers.parse('the agent span\'s call is "{call}"'))
def _(ctx: Ctx, call: str) -> None:
    assert _row(ctx, "t1", "a").call == call


@then(
    "its row reads the provider, the reasoning tokens and an interaction as from the current names"
)
def _(ctx: Ctx) -> None:
    row = _row(ctx, "t1", "m")
    assert row.provider == "acme"
    assert row.reasoning_tokens == 42
    assert row.input_tokens == 7
    (interaction,) = _loaded(ctx).interactions
    assert interaction.content == '[{"role": "assistant", "content": "done"}]'
    assert interaction.span_id == row.span_id


@then("its attributes are stored as they were given")
def _(ctx: Ctx) -> None:
    held = _attributes(_row(ctx, "t1", "m"))
    assert held["gen_ai.system"] == "acme"
    assert held["gen_ai.usage.reasoning_tokens"] == "42"  # OTLP JSON carries ints as text
    assert "gen_ai.provider.name" not in held
    assert "gen_ai.usage.reasoning.output_tokens" not in held


@then("the outcome is on that model span")
def _(ctx: Ctx) -> None:
    (outcome,) = _loaded(ctx).outcomes
    assert outcome.span_id == _row(ctx, "t1", "m").span_id
    assert outcome.value == 0.8


@then(parsers.parse('the evaluation is an outcome of the one case "{case}"'))
def _(ctx: Ctx, case: str) -> None:
    loaded = _loaded(ctx)
    assert [c.case_id for c in loaded.cases] == [case]
    (outcome,) = loaded.outcomes
    assert outcome.case_id == case
    root = next(s for s in loaded.spans if s.inferred and s.parent_span_id is None)
    assert outcome.span_id == root.span_id


@then("that case has a verdict")
def _(ctx: Ctx) -> None:
    (case,) = _loaded(ctx).cases
    assert case.outcome == "right"


@then("there are three cases of one step each")
def _(ctx: Ctx) -> None:
    loaded = _loaded(ctx)
    assert len(loaded.cases) == 3
    assert len(loaded.steps) == 3
    assert {s.case_id for s in loaded.steps} == {c.case_id for c in loaded.cases}


@then("each case has one model span and two outcomes")
def _(ctx: Ctx) -> None:
    loaded = _loaded(ctx)
    for case in loaded.cases:
        models = [s for s in loaded.spans if s.case_id == case.case_id and s.call == "model"]
        assert len(models) == 1
        found = [o for o in loaded.outcomes if o.case_id == case.case_id]
        assert sorted(o.name for o in found) == ["groundedness", "relevance"]
        assert {o.span_id for o in found} == {models[0].span_id}


@then("there is one case")
def _(ctx: Ctx) -> None:
    assert len(_loaded(ctx).cases) == 1


@then(parsers.re(r"there are (?P<count>two|three) cases$"))
def _(ctx: Ctx, count: str) -> None:
    assert len(_loaded(ctx).cases) == {"two": 2, "three": 3}[count]


@then("the report counts one case keyed by its trace")
def _(ctx: Ctx) -> None:
    assert _loaded(ctx).counts.keyed_by_trace == 1


def _handover(ctx: Ctx) -> SpanRow:
    (found,) = [s for s in _loaded(ctx).spans if s.handover]
    held = _attributes(found)
    assert (held["habitat.handover.from"], held["habitat.handover.to"]) == ("intake", "billing")
    return found


@then("the hand-over from the first agent to the second is not marked inferred")
def _(ctx: Ctx) -> None:
    found = _handover(ctx)
    assert not found.inferred
    held = _attributes(found)
    assert held["habitat.handover.by"] == "stated"
    assert "habitat.inferred" not in held
    assert _loaded(ctx).counts.handovers_stated == 1


@then("the hand-over from the first agent to the second is marked inferred")
def _(ctx: Ctx) -> None:
    found = _handover(ctx)
    assert found.inferred
    held = _attributes(found)
    assert held["habitat.handover.by"] == "timing"
    assert held["habitat.inferred"] is True
    assert _loaded(ctx).counts.handovers_inferred == 1


@then("the first case has a verdict and the second has none")
def _(ctx: Ctx) -> None:
    first, second = _loaded(ctx).cases
    assert (first.case_id, first.outcome) == ("t1", "right")
    assert (second.case_id, second.outcome) == ("t2", None)


@then(parsers.parse('the stored trace id is the first 32 hex of SHA-256 of "{text}"'))
def _(ctx: Ctx, text: str) -> None:
    row = _row(ctx, "t1", "s1")
    assert row.trace_id == hashlib.sha256(text.encode()).hexdigest()[:32]


@then(parsers.parse('the stored span id is the first 16 hex of SHA-256 of "{text}"'))
def _(ctx: Ctx, text: str) -> None:
    assert _row(ctx, "t1", "s1").span_id == hashlib.sha256(text.encode()).hexdigest()[:16]


@then(
    parsers.parse('the span carries habitat.source.trace "{trace}" and habitat.source.span "{key}"')
)
def _(ctx: Ctx, trace: str, key: str) -> None:
    held = _attributes(_row(ctx, "t1", "s1"))
    assert (held["habitat.source.trace"], held["habitat.source.span"]) == (trace, key)
