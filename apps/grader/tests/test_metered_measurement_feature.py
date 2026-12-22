"""Step definitions for features/metered_measurement.feature (design note 103). Offline: the
env runtime and the rollout are the fakes of the sealed-traces tests, which keep every model
endpoint the grader sends; the trace store is a directory the test writes as the collector
would, one OTLP JSON line per batch of the gateway's spans.

Whether an aggregate falls short of the arms' archives is control's to read: that scenario
is in apps/control/features/meter.feature.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.gate import MeteredUsage
from habitat_core.gateway import SESSION_ATTRIBUTE
from habitat_core.splits import LOCK_FILE, SplitLock
from habitat_core.traces import METER_ATTRIBUTE, METER_HEADER, SEALED_ATTRIBUTE, SEALED_HEADER
from pytest_bdd import given, parsers, scenario, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.traces import TRACES, TraceStore

from .desk_pack import SEALED, make_desk_workspace
from .test_sealed_traces_feature import FakeServices, context, endpoint, headers
from .triage_pack import triage_module

FEATURE = "metered_measurement.feature"
HARNESS = "habitat.dspy_react"
TOKEN = "sealed-token-for-tests"
OTHER = "run-b/measure/-"
MODELS = {
    "agent.robin.resolve": "gemini-3.5-flash-lite",
    "agent.robin.triage": "gemini-3.5-flash-lite",
    "customer.desk": "gemini-3.1-flash-lite",
}
# Each answered call's usage: input tokens, the cached part of them, output tokens.
USAGE = (1000, 400, 50)


@scenario(
    FEATURE,
    "B103.13 The measurement's aggregate holds no identifier of a task, an episode or a session",
)
def test_the_aggregate_holds_no_identifier() -> None:
    """B103.13."""


@scenario(FEATURE, "B103.13 The aggregate sums every tagged sealed call, retries included")
def test_the_aggregate_sums_every_tagged_call() -> None:
    """B103.13."""


@scenario(
    FEATURE,
    "B103.13 Every endpoint of a sealed request carries the request's tag and the sealed mark",
)
def test_every_endpoint_carries_the_tag() -> None:
    """B103.13."""


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.services = FakeServices()
        self.store = root / "trace-store"
        self.meter = ""
        self.spans: list[dict[str, Any]] = []
        self.slept: list[float] = []
        self.response: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def attribute(key: str, value: str | int) -> dict[str, Any]:
    encoded = {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}
    return {"key": key, "value": encoded}


def span(ctx: Ctx, tag: str, role: str, status: int) -> None:
    """A sealed model call's server span as agentgateway exports it, with its session and its
    task's words in the payload, and the outbound span beside it, which carries no tag."""
    n = len(ctx.spans)
    task = SEALED[n % len(SEALED)]
    usage = (
        [
            attribute("gen_ai.usage.input_tokens", USAGE[0]),
            attribute("gen_ai.usage.cache_read.input_tokens", USAGE[1]),
            attribute("gen_ai.usage.output_tokens", USAGE[2]),
        ]
        if status == 200
        else []
    )
    server = {
        "traceId": f"{n:032x}",
        "spanId": f"{2 * n + 1:016x}",
        "name": "POST /v1/chat/completions",
        "kind": 2,
        "startTimeUnixNano": str(1760270400000000000 + n * 1000000),
        "endTimeUnixNano": str(1760270400500000000 + n * 1000000),
        "attributes": [
            attribute("gen_ai.operation.name", "chat"),
            attribute("gen_ai.request.model", MODELS[role]),
            *usage,
            attribute("http.status", status),
            attribute("habitat.role", role),
            attribute(METER_ATTRIBUTE, tag),
            attribute(SEALED_ATTRIBUTE, "true"),
            attribute(SESSION_ATTRIBUTE, f"sealed-session-{n}"),
            attribute("gen_ai.input.messages", json.dumps([{"role": "user", "content": task}])),
        ],
        "status": {},
    }
    outbound = {
        "traceId": f"{n:032x}",
        "spanId": f"{2 * n + 2:016x}",
        "name": "POST aiplatform.eu.rep.googleapis.com",
        "kind": 3,
        "attributes": [
            attribute("agentgateway.outbound.kind", "llm"),
            attribute("http.status", status),
        ],
        "status": {},
    }
    ctx.spans.append(
        {
            "resourceSpans": [
                {
                    "resource": {"attributes": [attribute("service.name", "agentgateway")]},
                    "scopeSpans": [
                        {"scope": {"name": "agentgateway"}, "spans": [server, outbound]}
                    ],
                }
            ]
        }
    )


def calls(ctx: Ctx, tag: str, answered: int, throttled: int = 0) -> None:
    """`answered` calls across the request's roles, and `throttled` refused with 429 before
    their retry answered."""
    roles = sorted(MODELS)
    for i in range(throttled):
        span(ctx, tag, roles[i % len(roles)], 429)
    for i in range(answered):
        span(ctx, tag, roles[i % len(roles)], 200)


def grader(ctx: Ctx) -> GraderContext:
    workspace = make_desk_workspace(ctx.root / "workspace", repeats=2)
    first = load_context(workspace, importer=lambda _: triage_module())
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: triage_module())
    assert isinstance(found, GraderContext), found
    return found


def post(ctx: Ctx) -> None:
    """The sealed measurement through the grader's API, with a trace store the test wrote."""
    ctx.store.mkdir(parents=True, exist_ok=True)
    (ctx.store / TRACES).write_text("".join(json.dumps(line) + "\n" for line in ctx.spans))
    triage = endpoint("agent.robin.triage", temperature=0)
    body: dict[str, object] = {
        "purpose": "measure",
        "meter": ctx.meter,
        "agent": {
            "id": "robin",
            "name": "Robin",
            "role_card": "Desk agent.",
            "harness": HARNESS,
            "modules": ["resolve"],
        },
        "candidate": context("Cancel."),
        "incumbent": context("Wait."),
        "models": {"resolve": endpoint("agent.robin.resolve", temperature=0)},
        "customers": {"desk": endpoint("customer.desk", temperature=0)},
        "tools": {"desk": {"mcp_url": "http://env.invalid/mcp/desk"}},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
        "triage": {
            "candidate": {"model": triage, "instructions": "candidate"},
            "incumbent": {"model": triage, "instructions": "incumbent"},
        },
    }
    app = create_app(
        grader(ctx),
        sealed_token=TOKEN,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
        traces=TraceStore(ctx.store, sleep=ctx.slept.append),
    )
    ctx.response = TestClient(app).post("/gate/sealed", json=body)


def metered(ctx: Ctx) -> tuple[MeteredUsage, ...]:
    assert ctx.response.status_code == 200, ctx.response.text
    return tuple(MeteredUsage.model_validate(u) for u in ctx.response.json()["metered"])


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a sealed measurement request tagged "{tag}"'))
def measurement(ctx: Ctx, tag: str) -> None:
    ctx.meter = tag
    calls(ctx, tag, answered=7)


@given(
    parsers.parse(
        'a sealed measurement request tagged "{tag}" whose episodes made {n:d} model calls, '
        "{retried:d} of them retried after throttling"
    )
)
def measurement_with_retries(ctx: Ctx, tag: str, n: int, retried: int) -> None:
    ctx.meter = tag
    calls(ctx, tag, answered=n, throttled=retried)


@given(parsers.parse("the trace store holds those spans and {n:d} spans of another request"))
def another_request(ctx: Ctx, n: int) -> None:
    calls(ctx, OTHER, answered=n)


# --- When ----------------------------------------------------------------------------------


@when("the grader returns its evidence")
def returns_evidence(ctx: Ctx) -> None:
    post(ctx)


@when("the grader builds the endpoints of its episodes")
def builds_endpoints(ctx: Ctx) -> None:
    post(ctx)


# --- Then ----------------------------------------------------------------------------------


@then("the evidence's metered usage is a list of per-role sums")
def per_role_sums(ctx: Ctx) -> None:
    found = metered(ctx)
    assert [u.role for u in found] == sorted(MODELS)
    # Seven answered calls over three roles, in turn: 3, 2 and 2.
    assert [u.calls for u in found] == [3, 2, 2]
    for usage in found:
        assert usage.model == MODELS[usage.role]
        assert usage.answered == usage.calls
        assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == tuple(
            n * usage.calls for n in USAGE
        )
    # Read after the settle time, for the spans of the last batch (note 103).
    assert ctx.slept


@then("it holds no task id, episode id or session id")
def no_identifier(ctx: Ctx) -> None:
    for usage in ctx.response.json()["metered"]:
        assert set(usage) <= set(MeteredUsage.model_fields)
    text = json.dumps(ctx.response.json()["metered"])
    assert "sealed-session" not in text
    assert not any(task in text for task in SEALED)
    assert "episode" not in text


@then(
    parsers.parse(
        "the metered usage counts the request's {n:d} calls and none of the other request's"
    )
)
def counts_the_request(ctx: Ctx, n: int) -> None:
    found = metered(ctx)
    assert sum(u.calls for u in found) == n
    assert sum(u.calls - u.answered for u in found) == 3  # the throttled answers
    answered = sum(u.answered for u in found)
    assert sum(u.input_tokens for u in found) == answered * USAGE[0]
    assert sum(u.output_tokens for u in found) == answered * USAGE[2]


@then(parsers.parse('every agent and customer endpoint sends the tag "{tag}" and the sealed mark'))
def every_endpoint(ctx: Ctx, tag: str) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    sent = [*ctx.services.models, *ctx.services.triage, *ctx.services.customers]
    assert ctx.services.models
    assert ctx.services.triage
    assert ctx.services.customers
    for found in sent:
        assert headers(found) == {METER_HEADER: tag, SEALED_HEADER: "true"}, found
