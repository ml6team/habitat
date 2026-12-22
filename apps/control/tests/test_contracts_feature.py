"""Step definitions for features/contracts.feature (design note 087).

Offline scenarios check the rules on answers in the shape agentgateway v1.5.0 returns for
Gemini on Vertex AI: built from its source (`conversion/vertex_gemini.rs`, read 10 Oct 2026)
and Google's documented usage fields, never recorded from a hosted model. `@live` scenarios
share one contract run per session, against the `eu` endpoint through agentgateway, and skip
with what is missing when the project, its credentials or Docker are not there.
"""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from habitat_core.problems import Problem
from habitat_core.workspace import Route, Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core import contracts as core
from habitat_control.core.endpoints import endpoint
from habitat_control.shell import contracts as shell

scenarios("contracts.feature")

REPO = Path(__file__).resolve().parents[3]
REFERENCE = REPO / "examples" / "commerce-demo"
CONTRACTS = REPO / "gateway" / "contracts.yaml"
ADC = "/home/someone/.config/habitat/gcloud/application_default_credentials.json"
REFLECTED = "```\nConfirm before cancelling.\n```"


def completion(
    content: str | None = "ok",
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    prompt: int = 1200,
    cached: int | None = None,
    output: int = 80,
    reasoning: int | None = None,
    total: int | None = None,
    model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """An OpenAI chat completion as agentgateway v1.5.0 builds it from Gemini's answer:
    `prompt_tokens` holds the cached part, `completion_tokens` the thinking part, and the
    details appear only when Gemini reports them."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": output,
        "total_tokens": prompt + output if total is None else total,
    }
    if cached is not None:
        usage["prompt_tokens_details"] = {"cached_tokens": cached}
    if reasoning is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-contract",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": usage,
    }


def dspy_answer(reply: str, calls: list[dict[str, Any]]) -> str:
    return (
        f"[[ ## reply ## ]]\n{reply}\n\n[[ ## tool_calls ## ]]\n"
        f"{json.dumps({'tool_calls': calls})}\n\n[[ ## completed ## ]]"
    )


def tool_call(name: str, arguments: str, call_id: str) -> dict[str, Any]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def reference() -> Workspace:
    found = load_workspace(REFERENCE)
    assert isinstance(found, Workspace), found
    return found


def with_route(
    workspace: Workspace, pattern: str, route: Route, profile: str = "fast"
) -> Workspace:
    profiles = {**workspace.models.profiles}
    profiles[profile] = {**profiles[profile], pattern: route}
    models = workspace.models.model_copy(update={"profiles": profiles})
    return workspace.model_copy(update={"models": models})


def fake_answer(probe: core.Probe) -> core.Reply:
    """A gateway that answers every probe as a well-behaved model would: about four bytes of
    request to a token, output within the probe's limit."""
    bounded = min(probe.max_tokens, 200)
    prompt = max(1, core.input_bound(probe) // 4)
    match probe.check:
        case "dspy_tool_call":
            text = dspy_answer(
                "",
                [{"name": probe.tools[0], "args": {"first_name": "Yusuf", "last_name": "Rossi"}}],
            )
            body = completion(text, prompt=prompt, output=bounded, reasoning=bounded // 2)
        case "native_tool_call":
            call = tool_call(probe.tools[0], "{}", "call_1__thought__c2lnbmF0dXJl")
            body = completion(None, tool_calls=[call], prompt=prompt, output=bounded)
        case "judge":
            text = '{"score": 1, "feedback": "Done."}'
            body = completion(text, prompt=prompt, output=bounded, reasoning=50)
        case "structured":
            text = '{"score": 0.5, "feedback": "Partly."}'
            body = completion(text, prompt=prompt, output=bounded)
        case "person":
            text = '{"verdict": "ok", "note": "Fine."}'
            body = completion(text, prompt=prompt, output=bounded)
        case _:
            body = completion("Brussels", prompt=prompt, output=bounded, reasoning=bounded // 2)
    return core.Reply(status=200, body=body, seconds=0.5)


@dataclass
class Ctx:
    environ: dict[str, str] = field(default_factory=dict[str, str])
    credentials: bool = False
    docker: bool = False
    missing: tuple[str, ...] = ()
    calls: int = 0
    workspace: Workspace | None = None
    cap: float = 1.0
    run: core.ContractRun | None = None
    answer: core.Answer | None = None
    probe_id: str = ""
    reasons: tuple[str, ...] = ()
    sent: str = ""
    steps: tuple[core.Step, ...] = ()
    texts: tuple[str, ...] = ()
    thinking: dict[str, int] = field(default_factory=dict[str, int])
    cache: tuple[int, ...] = ()
    previous: core.Probe | None = None
    follow: core.Probe | None = None
    body: dict[str, Any] = field(default_factory=dict[str, Any])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@pytest.fixture(scope="session")
def contracts() -> core.Contracts:
    return shell.load_contracts(CONTRACTS)


@pytest.fixture(scope="session")
def prompts() -> core.ProbePrompts:
    return shell.load_prompts()


def plan_for(workspace: Workspace, prompts: core.ProbePrompts) -> tuple[core.Probe, ...]:
    found = shell.plan_probes(workspace, REFERENCE, "fast", prompts)
    assert isinstance(found, core.ProbePlan), found
    return found.probes


def probe_named(probes: tuple[core.Probe, ...], name: str) -> core.Probe:
    return next(p for p in probes if p.id == name)


def run_against_fake(ctx: Ctx, contracts: core.Contracts, prompts: core.ProbePrompts) -> None:
    workspace = ctx.workspace or reference()

    def send(probe: core.Probe) -> core.Reply:
        ctx.calls += 1
        return fake_answer(probe)

    ctx.run = core.run_probes(
        plan_for(workspace, prompts),
        send,
        prices=workspace.prices,
        contracts=contracts,
        cap=ctx.cap,
        prompts=prompts,
    )


def verdict_of(ctx: Ctx, name: str) -> core.Verdict:
    assert ctx.run is not None
    return next(v for v in ctx.run.verdicts if v.probe == name)


# --- B087.1 -----------------------------------------------------------------------------------


@given("no project id, no credentials file and no Docker")
def nothing(ctx: Ctx) -> None:
    ctx.environ = {}


@given(
    "a project id, a credentials file, no Docker, and a running gateway named without its keys file"
)
def named_gateway(ctx: Ctx) -> None:
    ctx.environ = {
        "GOOGLE_CLOUD_PROJECT": "habitat-fast-example",
        "HABITAT_ADC_FILE": ADC,
        "HABITAT_CONTRACT_GATEWAY_URL": "http://127.0.0.1:14000",
    }
    ctx.credentials = True


@when("the contract run's prerequisites are checked")
def prerequisites(ctx: Ctx) -> None:
    ctx.missing = core.missing(ctx.environ, credentials=ctx.credentials, docker=ctx.docker)


@then(parsers.parse('it skips with one message naming "{a}", "{b}" and "{c}"'))
def skip_names_three(ctx: Ctx, a: str, b: str, c: str) -> None:
    message = core.skip_message(ctx.missing)
    assert message is not None
    assert all(word in message for word in (a, b, c)), message
    assert message.count("\n") >= 2


@then(parsers.parse('it skips with one message naming "{named}" and not "{absent}"'))
def skip_names_one(ctx: Ctx, named: str, absent: str) -> None:
    message = core.skip_message(ctx.missing)
    assert message is not None
    assert named in message
    assert absent not in message


@then("no call is made")
def no_call(ctx: Ctx) -> None:
    assert ctx.calls == 0
    assert core.skip_message(()) is None


# --- B087.2, B087.3, B087.4, B087.16 (offline runs) -----------------------------------------------


@given(parsers.parse("the fast probes of the reference workspace and a cap of {cap:g} dollars"))
def fast_probes(ctx: Ctx, cap: float) -> None:
    ctx.workspace = reference()
    ctx.cap = cap


@given(parsers.parse('the fast probes with "{role}" routed to an unpriced model "{model}"'))
def unpriced(ctx: Ctx, role: str, model: str) -> None:
    ctx.workspace = with_route(reference(), "person.*", Route(backend="vertex_eu", model=model))


@given(
    parsers.parse(
        'the fast probes with "{pattern}" routed to a priced model the contracts do not list'
    )
)
def unlisted(ctx: Ctx, pattern: str) -> None:
    workspace = reference()
    assert workspace.prices is not None
    flash = workspace.prices.models["gemini-3.5-flash"]
    prices = workspace.prices.model_copy(
        update={"models": {**workspace.prices.models, "gemini-0-unlisted": flash}}
    )
    ctx.workspace = with_route(
        workspace.model_copy(update={"prices": prices}),
        pattern,
        Route(backend="vertex_eu", model="gemini-0-unlisted", temperature=0),
    )


@given(parsers.parse('the fast probes with "{pattern}" routed to "{model}" at temperature 0'))
def rejecting(ctx: Ctx, pattern: str, model: str) -> None:
    workspace = reference()
    assert workspace.prices is not None
    priced = {**workspace.prices.models}
    priced.setdefault(model, workspace.prices.models["gemini-3.5-flash"])
    workspace = workspace.model_copy(
        update={"prices": workspace.prices.model_copy(update={"models": priced})}
    )
    ctx.workspace = with_route(
        workspace, pattern, Route(backend="vertex_eu", model=model, temperature=0)
    )


@when("the run sends them to a gateway that answers every call")
def run_fake(ctx: Ctx, contracts: core.Contracts, prompts: core.ProbePrompts) -> None:
    run_against_fake(ctx, contracts, prompts)


@then("fewer probes were sent than planned")
def fewer(ctx: Ctx) -> None:
    assert ctx.run is not None
    calls = [v for v in ctx.run.verdicts if v.kind == "call"]
    sent = [v for v in calls if v.sent]
    assert 0 < len(sent) < len(calls)
    assert ctx.calls == len(sent)


@then("the report says the run stopped at the cap before the first probe not sent")
def stopped(ctx: Ctx) -> None:
    assert ctx.run is not None
    first = next(v for v in ctx.run.verdicts if v.kind == "call" and not v.sent)
    assert ctx.run.stopped_at == first.probe
    assert f"stopped before {first.probe}" in core.report(ctx.run)


@then(parsers.parse("the recorded spend is at most {cap:g} dollars"))
def within_cap(ctx: Ctx, cap: float) -> None:
    assert ctx.run is not None
    assert ctx.run.spent <= cap
    assert ctx.run.spent == pytest.approx(sum(v.cost or 0 for v in ctx.run.verdicts))


@then(parsers.parse('"{probe}" is not sent and fails naming "{a}" and "{b}"'))
def not_sent_two(ctx: Ctx, probe: str, a: str, b: str) -> None:
    found = verdict_of(ctx, probe)
    assert not found.sent
    assert not found.passed
    assert a in " ".join(found.reasons)
    assert b in " ".join(found.reasons)


@then(parsers.parse('"{probe}" is not sent and fails naming "{a}"'))
def not_sent_one(ctx: Ctx, probe: str, a: str) -> None:
    found = verdict_of(ctx, probe)
    assert not found.sent
    assert not found.passed
    assert a in " ".join(found.reasons), found.reasons


# --- B087.5 -----------------------------------------------------------------------------------

FAULTS: dict[str, dict[str, Any]] = {
    "no choices": {**completion(), "choices": []},
    "no prompt tokens": {
        **completion(),
        "usage": {"completion_tokens": 10, "total_tokens": 10},
    },
    "more cached than prompt tokens": completion(prompt=100, cached=200),
    "more reasoning than completion tokens": completion(output=10, reasoning=20),
    "a total other than prompt plus completion": completion(prompt=100, output=10, total=100),
    "more completion tokens than max_tokens": completion(output=99_999),
}


@given(parsers.parse('an answer to "{probe}" with {fault}'))
def faulty(ctx: Ctx, probe: str, fault: str) -> None:
    ctx.probe_id = probe
    ctx.body = FAULTS[fault]


@when("the answer is checked")
def checked(ctx: Ctx) -> None:
    ctx.answer = core.answer_of(core.Reply(status=200, body=ctx.body, seconds=1.0), max_tokens=2048)
    ctx.reasons = ctx.answer.problems


@then(parsers.parse('the probe fails naming "{named}"'))
def fails_naming(ctx: Ctx, named: str) -> None:
    assert ctx.reasons, "the probe passed"
    assert named in " ".join(ctx.reasons), ctx.reasons


@then("the probe passes")
def passes(ctx: Ctx) -> None:
    assert ctx.reasons == (), ctx.reasons


# --- B087.6 -----------------------------------------------------------------------------------


@given(parsers.parse('the fast profile routes "agent.*" with reasoning effort "{effort}"'))
def fast_effort(ctx: Ctx, effort: str) -> None:
    base = reference().models.profiles["fast"]["agent.*"]
    ctx.workspace = with_route(
        reference(), "agent.*", base.model_copy(update={"reasoning_effort": effort})
    )
    ctx.environ = {"profile": "fast"}


@given("the local_fast profile")
def local_fast(ctx: Ctx) -> None:
    ctx.workspace = reference()
    ctx.environ = {"profile": "local_fast"}


@when(parsers.parse('control builds the endpoint of "{role}" through the gateway'))
def build_endpoint(ctx: Ctx, role: str) -> None:
    assert ctx.workspace is not None
    found = endpoint(
        ctx.workspace,
        profile=ctx.environ["profile"],
        role=role,
        transport="gateway",
        gateway_url="http://agentgateway:4000",
        keys={role: "virtual-key"},  # pragma: allowlist secret
        environ={},
    )
    assert not isinstance(found, Problem), found
    ctx.sent = str(found.params["reasoning_effort"])


@then(parsers.parse('it sends reasoning effort "{sent}"'))
def sends(ctx: Ctx, sent: str) -> None:
    assert ctx.sent == sent


# --- B087.7 -----------------------------------------------------------------------------------


@when("the standalone gateway's commands are built with a credentials file")
def commands(ctx: Ctx) -> None:
    ctx.steps = core.gateway_commands(
        tag="t1",
        gateway_image="cr.agentgateway.dev/agentgateway:v1.5.0@sha256:" + "0" * 64,
        collector_image="otel/opentelemetry-collector-contrib:0.162.0@sha256:" + "1" * 64,
        credentials=ADC,
    )


@then("only the gateway's container receives the credentials, read-only and owned by its user")
def credentials_only_gateway(ctx: Ctx) -> None:
    copies = [s for s in ctx.steps if isinstance(s, core.CopyCredentials)]
    assert len(copies) == 1
    (copy,) = copies
    gateway = next(s for s in ctx.steps if isinstance(s, core.Docker) and s.creates == "gateway")
    assert copy.container == gateway.name
    assert copy.uid == core.GATEWAY_UID
    assert copy.mode == 0o400
    for step in ctx.steps:
        if isinstance(step, core.Docker):
            assert ADC not in " ".join(step.args)


@then(parsers.parse('only the gateway\'s container sets "{variable}"'))
def variable_only_gateway(ctx: Ctx, variable: str) -> None:
    setting = [s for s in ctx.steps if isinstance(s, core.Docker) and variable in " ".join(s.args)]
    assert [s.creates for s in setting] == ["gateway"]


@then("every published port binds 127.0.0.1")
def loopback(ctx: Ctx) -> None:
    published = [
        s.args[i + 1]
        for s in ctx.steps
        if isinstance(s, core.Docker)
        for i, a in enumerate(s.args)
        if a == "-p"
    ]
    assert published
    assert all(p.startswith("127.0.0.1:") for p in published)


# --- B087.8 to B087.15 offline ---------------------------------------------------------------

AGENT_ANSWERS = {
    "calls find_user_id_by_name_zip with object arguments": dspy_answer(
        "", [{"name": "find_user_id_by_name_zip", "args": {"first_name": "Yusuf", "zip": "19122"}}]
    ),
    "calls an unlisted tool": dspy_answer("", [{"name": "refund_everything", "args": {}}]),
    "replies without calling a tool": dspy_answer("Let me look that up.", []),
}


def assess(
    ctx: Ctx, name: str, body: dict[str, Any], contracts: core.Contracts, prompts: core.ProbePrompts
) -> None:
    # The tool result's probe exists only once the tool probe was answered (B087.9).
    probe = (
        ctx.follow
        if name == "customer.tool_result" and ctx.follow is not None
        else probe_named(plan_for(reference(), prompts), name)
    )
    answer = core.answer_of(core.Reply(status=200, body=body, seconds=1.0), probe.max_tokens)
    ctx.reasons = (*answer.problems, *core.assess(probe, answer, contracts))
    ctx.answer = answer


@given(parsers.parse('the agent\'s answer "{kind}"'))
def agent_answer(ctx: Ctx, kind: str) -> None:
    ctx.body = completion(AGENT_ANSWERS[kind], output=300, reasoning=200)


@when(parsers.parse('the answer to "{name}" is checked'))
def answer_checked(
    ctx: Ctx, name: str, contracts: core.Contracts, prompts: core.ProbePrompts
) -> None:
    assess(ctx, name, ctx.body, contracts, prompts)
    if name == "customer.tools":
        tools = probe_named(plan_for(reference(), prompts), "customer.tools")
        assert ctx.answer is not None
        follow = core.follow_up(tools, ctx.answer, prompts)
        assert isinstance(follow, core.Probe), follow
        ctx.follow = follow


@given(
    "the customer's answer calls the offered tool with JSON arguments under an id with a "
    "thought signature"
)
def customer_tool(ctx: Ctx) -> None:
    call = tool_call("check_status_bar", "{}", "call_7__thought__c2lnbmF0dXJl")
    ctx.body = completion(None, tool_calls=[call], output=24, model="gemini-3.1-flash-lite")


@then("the follow-up sends the tool's result under the same id")
def follow_up_same_id(ctx: Ctx) -> None:
    assert ctx.follow is not None
    messages = ctx.follow.messages
    assistant = next(m for m in messages if m.get("role") == "assistant")
    tool = next(m for m in messages if m.get("role") == "tool")
    calls = assistant["tool_calls"]
    assert isinstance(calls, list)
    first = calls[0]
    assert isinstance(first, dict)
    assert first["id"] == "call_7__thought__c2lnbmF0dXJl"
    assert tool["tool_call_id"] == "call_7__thought__c2lnbmF0dXJl"


@given("the follow-up is answered with text")
def follow_text(ctx: Ctx) -> None:
    ctx.body = completion("It shows the airplane icon and no bars.", model="gemini-3.1-flash-lite")


@given(parsers.parse('three customer answers "{a}" , "{b}" and "{c}"'))
def customer_texts(ctx: Ctx, a: str, b: str, c: str) -> None:
    ctx.texts = (a, b, c)


@when("the customer's answers are compared")
def compare_customer(ctx: Ctx, contracts: core.Contracts) -> None:
    ctx.reasons = core.compare_same(ctx.texts, contracts.models["gemini-3.1-flash-lite"])


@given(parsers.parse("a reflection answer with text and {n:d} reasoning tokens"))
def reflection_with(ctx: Ctx, n: int) -> None:
    ctx.body = completion(REFLECTED, output=n + 40, reasoning=n, model="gemini-3.5-flash")


@given("a reflection answer with text and no reasoning tokens")
def reflection_without(ctx: Ctx) -> None:
    ctx.body = completion(REFLECTED, output=40, model="gemini-3.5-flash")


@given(parsers.parse("a judge answer '{text}'"))
def judge_answer(ctx: Ctx, text: str) -> None:
    ctx.body = completion(text, output=300, reasoning=200, model="gemini-3.5-flash")


@given(parsers.parse("a structured judge answer '{text}'"))
def structured_answer(ctx: Ctx, text: str) -> None:
    ctx.body = completion(text, output=300, reasoning=200, model="gemini-3.5-flash")


@given(parsers.parse("a person answer '{text}'"))
def person_answer(ctx: Ctx, text: str) -> None:
    ctx.body = completion(text, output=120, model="claude-sonnet-5-5")


@given(
    parsers.parse(
        "thinking answers with reasoning tokens: default {d:d}, none {n:d}, low {lo:d}, medium "
        "{m:d}, high {h:d}"
    )
)
def thinking_answers(ctx: Ctx, d: int, n: int, lo: int, m: int, h: int) -> None:
    ctx.thinking = {"default": d, "none": n, "low": lo, "medium": m, "high": h}


@when("the thinking probes are compared")
def compare_thinking(ctx: Ctx, contracts: core.Contracts) -> None:
    ctx.reasons = core.compare_thinking(ctx.thinking, contracts.models["gemini-3.5-flash-lite"])


@given(
    parsers.parse(
        "cache answers with cached input tokens {a:d}, {b:d}, {c:d} and {d:d} of {total:d} each"
    )
)
def cache_answers(ctx: Ctx, a: int, b: int, c: int, d: int, total: int) -> None:
    ctx.cache = (a, b, c, d)
    ctx.body = {"total": total}


@when("the cache probes are compared")
def compare_cache(ctx: Ctx) -> None:
    total = int(ctx.body["total"])
    ctx.reasons = core.compare_cache(tuple((c, total) for c in ctx.cache))


# --- B087.16 ----------------------------------------------------------------------------------


@then("every call is recorded as a call record with its role, model, status, latency and usage")
def recorded(ctx: Ctx) -> None:
    run = ctx.run
    assert run is not None
    sent = [v for v in run.verdicts if v.kind == "call" and v.sent]
    assert len(run.records) == len(sent) > 0
    for record in run.records:
        assert set(record) >= {
            "version", "role", "model", "status", "seconds", "input_tokens",
            "cached_input_tokens", "output_tokens", "reasoning_tokens", "prompt_chars", "source",
        }  # fmt: skip
        assert record["source"] == "contract"
        assert record["status"] == 200 or record["input_tokens"] is None


@then("the run's spend is the sum of the calls' costs at the price table")
def spend_sum(ctx: Ctx) -> None:
    assert ctx.run is not None
    costs = [v.cost for v in ctx.run.verdicts if v.kind == "call" and v.sent]
    assert all(c is not None and c > 0 for c in costs)
    assert ctx.run.spent == pytest.approx(sum(c or 0 for c in costs))
    assert ctx.run.spent <= ctx.cap


# --- Live -------------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def live_run(contracts: core.Contracts, prompts: core.ProbePrompts) -> core.ContractRun:
    environ: Mapping[str, str] = os.environ
    found = shell.prerequisites(environ)
    message = core.skip_message(found)
    if message is not None:
        pytest.skip(message)
    return shell.contract_run(REFERENCE, environ, contracts=contracts, prompts=prompts)


@given("the contract run against the eu endpoint through agentgateway")
def against_eu(ctx: Ctx, live_run: core.ContractRun) -> None:
    ctx.run = live_run
    ctx.cap = live_run.cap


@then(parsers.parse('the probes "{names}" pass'))
def probes_pass(ctx: Ctx, names: str) -> None:
    assert ctx.run is not None
    for name in (n.strip() for n in names.split(",")):
        found = verdict_of(ctx, name)
        assert found.sent, f"{name}: not sent: {'; '.join(found.reasons)}"
        assert found.passed, f"{name}: {'; '.join(found.reasons)}"


@then("the run's spend is at most its cap")
def live_within_cap(ctx: Ctx) -> None:
    assert ctx.run is not None
    assert ctx.run.spent <= ctx.run.cap
