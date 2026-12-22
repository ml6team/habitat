"""Step definitions for features/stub_model.feature (design note 068). Offline: the app runs
in-process; sleeping only records the wait."""

import asyncio
import re
from typing import Any

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_stub.core.answers import HANDOVER, answer
from habitat_stub.core.prompts import text_of
from habitat_stub.core.script import STOP, Persona, StubScript, Timing, default_script

from .conftest import prompts
from .stubs import Sleeper, app_for, post, post_all, stats, with_held

scenarios("stub_model.feature")

DSPY = prompts("dspy_prompts.json")
TAU = prompts("tau_customer.json")
FIELD = re.compile(r"\[\[ ## (\w+) ## \]\]\n(.*?)\n\n(?=\[\[ ## )", re.DOTALL)


class Ctx:
    def __init__(self) -> None:
        self.script: StubScript = default_script()
        self.sleeper = Sleeper()
        self.responses: list[httpx.Response] = []
        self.app: Any = None
        self.first: dict[int, tuple[float | None, bool]] = {}
        self.second: dict[int, tuple[float | None, bool]] = {}
        self.said = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def body(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    return {"model": model, "messages": messages, "temperature": 0}


def resolve_body(model: str = "stub-agent", step: int = 0) -> dict[str, Any]:
    return body(model, DSPY[f"resolve_step{step}"])


def last(ctx: Ctx) -> httpx.Response:
    return ctx.responses[-1]


def fields(text: str) -> dict[str, str]:
    return dict(FIELD.findall(text))


# --- Given ----------------------------------------------------------------------------------


@given(
    parsers.parse(
        "the default script with latencies from {low:d} to {high:d} milliseconds and seed {seed:d}"
    )
)
def default(ctx: Ctx, low: int, high: int, seed: int) -> None:
    ctx.script = default_script(Timing(low=low / 1000, high=high / 1000)).model_copy(
        update={"seed": seed}
    )


@given(parsers.parse("a throttle rate of {rate:g}"))
def throttle_rate(ctx: Ctx, rate: float) -> None:
    ctx.script = ctx.script.model_copy(update={"throttle_rate": rate})


@given(parsers.parse("a capacity of {n:d} calls in flight"))
def capacity(ctx: Ctx, n: int) -> None:
    ctx.script = ctx.script.model_copy(update={"capacity": n})


@given(parsers.parse("{n:d} calls are in flight"))
def calls_in_flight(ctx: Ctx, n: int) -> None:
    ctx.held = n  # type: ignore[attr-defined]


@given(
    parsers.parse(
        "the agent persona has recorded latencies of {first:d} and {second:d} milliseconds"
    )
)
def recorded(ctx: Ctx, first: int, second: int) -> None:
    agent = ctx.script.models["stub-agent"]
    timing = Timing(recorded=(first / 1000, second / 1000))
    models = {**ctx.script.models, "stub-agent": agent.model_copy(update={"timing": timing})}
    ctx.script = ctx.script.model_copy(update={"models": models})


# --- When -----------------------------------------------------------------------------------


@when(parsers.parse('a request for model "{model}" is posted'))
def post_unknown(ctx: Ctx, model: str) -> None:
    ctx.app = app_for(ctx.script, ctx.sleeper)
    ctx.responses.append(post(ctx.app, resolve_body(model)))


@when(parsers.parse('a resolve request for model "{model}" is posted'))
def post_resolve(ctx: Ctx, model: str) -> None:
    ctx.app = app_for(ctx.script, ctx.sleeper)
    held: int = getattr(ctx, "held", 0)
    if held:
        others = [resolve_body(model, step) for step in range(held)]
        ctx.responses.append(
            asyncio.run(with_held(ctx.app, ctx.sleeper, others, resolve_body(model, 2)))
        )
    else:
        ctx.responses.append(post(ctx.app, resolve_body(model)))


def numbered(n: int) -> list[dict[str, Any]]:
    base = DSPY["resolve_step0"]
    return [
        body("stub-agent", [base[0], {"role": "user", "content": f"{base[1]['content']} #{i}"}])
        for i in range(n)
    ]


def outcomes(responses: list[httpx.Response]) -> dict[int, tuple[float | None, bool]]:
    found: dict[int, tuple[float | None, bool]] = {}
    for index, response in enumerate(responses):
        latency = response.headers.get("x-stub-latency")
        found[index] = (float(latency) if latency else None, response.status_code == 429)
    return found


@when(
    parsers.parse(
        "{n:d} different requests are answered in one order and then in the reverse order"
    )
)
def both_orders(ctx: Ctx, n: int) -> None:
    requests = numbered(n)
    forward = asyncio.run(post_all(app_for(ctx.script, Sleeper()), requests))
    backward = asyncio.run(post_all(app_for(ctx.script, Sleeper()), list(reversed(requests))))
    ctx.first = outcomes(forward)
    ctx.second = {n - 1 - i: v for i, v in outcomes(backward).items()}


def long_prompt(tokens: int, more: str = "") -> list[dict[str, Any]]:
    system = DSPY["resolve_step0"][0]
    user = DSPY["resolve_step0"][1]["content"]
    filler = "x" * max(0, tokens * 4 - len(system["content"]) - len(user))
    return [
        {"role": "system", "content": system["content"] + filler},
        {"role": "user", "content": user + more},
    ]


@when(parsers.parse('a resolve request of {tokens:d} tokens is posted twice for model "{model}"'))
def twice(ctx: Ctx, tokens: int, model: str) -> None:
    ctx.app = app_for(ctx.script, ctx.sleeper)
    request = body(model, long_prompt(tokens))
    ctx.responses = asyncio.run(post_all(ctx.app, [request, request]))


@when(parsers.parse('a resolve request of {tokens:d} tokens is posted for model "{model}"'))
def long_request(ctx: Ctx, tokens: int, model: str) -> None:
    ctx.app = app_for(ctx.script, ctx.sleeper)
    ctx.messages = long_prompt(tokens)  # type: ignore[attr-defined]
    ctx.responses = asyncio.run(post_all(ctx.app, [body(model, ctx.messages)]))  # type: ignore[attr-defined]


@when(parsers.parse('the same request with a longer conversation is posted for model "{model}"'))
def longer(ctx: Ctx, model: str) -> None:
    messages: list[dict[str, Any]] = ctx.messages  # type: ignore[attr-defined]
    extended = [messages[0], {"role": "user", "content": messages[1]["content"] + "\nMore."}]
    ctx.extended = extended  # type: ignore[attr-defined]
    ctx.responses += asyncio.run(post_all(ctx.app, [body(model, extended)]))


@when(parsers.parse('the same request is posted for model "{model}"'))
def other_model(ctx: Ctx, model: str) -> None:
    messages: list[dict[str, Any]] = ctx.messages  # type: ignore[attr-defined]
    ctx.responses += asyncio.run(post_all(ctx.app, [body(model, messages)]))


@when(parsers.parse("{n:d} resolve requests are answered"))
def many(ctx: Ctx, n: int) -> None:
    ctx.app = app_for(ctx.script, ctx.sleeper)
    ctx.responses = asyncio.run(post_all(ctx.app, numbered(n)))


@when(parsers.parse("the agent persona answers DSPy's resolve prompt after {n:d} agent actions"))
def resolve_after(ctx: Ctx, n: int) -> None:
    ctx.said = answer(ctx.script.models["stub-agent"], DSPY[f"resolve_step{n}"])


@when("the agent persona answers DSPy's verifier prompt")
def verifier(ctx: Ctx) -> None:
    ctx.said = answer(ctx.script.models["stub-agent"], DSPY["verify"])


@when(
    parsers.parse(
        'the agent persona answers Habitat\'s triage prompt listing "{first}" and "{second}"'
    )
)
def triage(ctx: Ctx, first: str, second: str) -> None:
    messages = DSPY["triage"]
    assert f"- {first}:" in messages[0]["content"]
    assert f"- {second}:" in messages[0]["content"]
    ctx.said = answer(ctx.script.models["stub-agent"], messages)


@when(parsers.parse("the customer persona answers after speaking {turns:d} times"))
def customer(ctx: Ctx, turns: int) -> None:
    system = TAU["second_turn"]["messages"][0]
    messages = [system, {"role": "user", "content": "Hi! How can I help you today?"}]
    for i in range(turns):
        messages += [
            {"role": "assistant", "content": f"line {i}"},
            {"role": "user", "content": "Go on."},
        ]
    ctx.said = answer(ctx.script.models["stub-customer"], messages)


@when("the customer persona is asked for its handover note after the conversation")
def handover(ctx: Ctx) -> None:
    system = TAU["second_turn"]["messages"][0]
    messages = [
        system,
        {"role": "user", "content": "Hi! How can I help you today?"},
        {"role": "assistant", "content": "###STOP###"},
        {"role": "user", "content": f"{HANDOVER} The conversation with the company has ended."},
    ]
    ctx.said = answer(ctx.script.models["stub-customer"], messages)


# --- Then -----------------------------------------------------------------------------------


@then(parsers.parse('the answer is 404 naming "{model}"'))
def not_found(ctx: Ctx, model: str) -> None:
    assert last(ctx).status_code == 404
    assert model in last(ctx).json()["error"]["message"]


@then("the ledger counts no call")
def no_call(ctx: Ctx) -> None:
    assert stats(ctx.app)["models"] == {}


@then("the answer is 429 with a rate-limit error and no usage")
def throttled(ctx: Ctx) -> None:
    assert last(ctx).status_code == 429
    found = last(ctx).json()
    assert found["error"]["type"] == "rate_limit_exceeded"
    assert "usage" not in found


@then(parsers.parse('the ledger counts {n:d} throttled call for "{model}"'))
def counted(ctx: Ctx, n: int, model: str) -> None:
    found = stats(ctx.app)["models"][model]
    assert (found["throttled"], found["calls"]) == (n, 0)


@then("each request got the same latency and the same throttle decision both times")
def same_draws(ctx: Ctx) -> None:
    assert ctx.first == ctx.second
    decisions = {throttled for _, throttled in ctx.first.values()}
    assert decisions == {True, False}, "a rate of 0.5 over 12 requests throttles some, not all"


def usage(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    return response.json()["usage"]


@then("the second answer reports no cached input tokens")
def not_cached(ctx: Ctx) -> None:
    assert usage(ctx.responses[1])["prompt_tokens_details"]["cached_tokens"] == 0


@then("the second answer reports cached input tokens equal to the shared prefix's whole blocks")
def cached_prefix(ctx: Ctx) -> None:
    first = text_of(ctx.messages)  # type: ignore[attr-defined]
    second = text_of(ctx.extended)  # type: ignore[attr-defined]
    shared = next(
        (i for i, (a, b) in enumerate(zip(first, second, strict=False)) if a != b),
        min(len(first), len(second)),
    )
    block = ctx.script.cache_block_tokens * ctx.script.chars_per_token
    expected = (shared // block) * ctx.script.cache_block_tokens
    assert usage(ctx.responses[1])["prompt_tokens_details"]["cached_tokens"] == expected


@then(parsers.parse("the cached input tokens are at least {n:d}"))
def at_least(ctx: Ctx, n: int) -> None:
    found = usage(ctx.responses[1])
    assert n <= found["prompt_tokens_details"]["cached_tokens"] <= found["prompt_tokens"]


@then(parsers.parse("every latency lies between {low:d} and {high:d} milliseconds"))
def within(ctx: Ctx, low: int, high: int) -> None:
    latencies = [float(r.headers["x-stub-latency"]) for r in ctx.responses]
    assert len(latencies) == 20
    assert all(low / 1000 <= s <= high / 1000 for s in latencies)


@then(parsers.parse("every latency is {first:d} or {second:d} milliseconds"))
def recorded_only(ctx: Ctx, first: int, second: int) -> None:
    latencies = {float(r.headers["x-stub-latency"]) for r in ctx.responses}
    assert latencies <= {first / 1000, second / 1000}


TOOLS = ("find_user_id_by_name_zip", "get_order_details", "cancel_pending_order")


@then("the answer calls the first tool the prompt lists and says nothing")
def calls_first(ctx: Ctx) -> None:
    found = fields(ctx.said)
    assert found["reply"] == ""
    assert f'"name": "{TOOLS[0]}"' in found["tool_calls"]


@then("the answer calls the second tool the prompt lists and says nothing")
def calls_second(ctx: Ctx) -> None:
    found = fields(ctx.said)
    assert found["reply"] == ""
    assert f'"name": "{TOOLS[1]}"' in found["tool_calls"]


@then("the answer says the plan's first line and calls no tool")
def says_first(ctx: Ctx) -> None:
    found = fields(ctx.said)
    assert found["reply"] == ctx.script.models["stub-agent"].lines[0]
    assert found["tool_calls"] == '{"tool_calls": []}'


@then("the answer approves with a reason")
def approves(ctx: Ctx) -> None:
    found = fields(ctx.said)
    assert found["approve"] == "True"
    assert found["reason"]
    assert ctx.said.endswith("[[ ## completed ## ]]\n")


@then(parsers.parse('the answer is "{label}"'))
def labelled(ctx: Ctx, label: str) -> None:
    assert ctx.said == label


@then("it says its first line")
def first_line(ctx: Ctx) -> None:
    assert ctx.said == ctx.script.models["stub-customer"].lines[0]


@then("it says its second line")
def second_line(ctx: Ctx) -> None:
    assert ctx.said == ctx.script.models["stub-customer"].lines[1]


@then("it says its handover note, not a line of the conversation")
def says_note(ctx: Ctx) -> None:
    persona = ctx.script.models["stub-customer"]
    assert ctx.said == persona.handover
    assert ctx.said not in (*persona.lines, persona.closing)


@then(parsers.parse('it says "{marker}"'))
def stops(ctx: Ctx, marker: str) -> None:
    assert ctx.said == marker == STOP


def test_a_persona_answers_only_by_its_kind() -> None:
    """Text models never follow the agent's plan: they fill DSPy's fields neutrally."""
    text = Persona(kind="text", lines=("Noted.",), closing="Noted.")
    found = fields(answer(text, DSPY["resolve_step0"]))
    assert found["reply"] == "Noted."
    assert found["tool_calls"] == '{"tool_calls": []}'
