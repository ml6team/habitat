"""Step definitions for features/alarms.feature (design note 078)."""

import hashlib
import json
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.alarms import (
    CanaryUse,
    alarm_requests,
    canary_line,
    canary_uses,
    open_alarms,
)
from habitat_core.events import (
    Actor,
    Log,
    PersonRequested,
    RequestAcknowledged,
)
from habitat_core.gateway import CANARY_RULE, GatewayPlan, plan, render
from habitat_core.state import check
from tests import layer_logs as lg

from .test_gateway_feature import ENDPOINTS, EXPIRES, TARGETS, fake_keys
from .workspaces import reference_tool_lock, reference_workspace

scenarios("alarms.feature")

CANARY = "hab-canaryXq8k1TestValueThatOnlyTheRolloutHolds0000000"
CONTROL = Actor(kind="system", id="control")
OPERATOR = Actor(kind="human", id="operator")
SIMULATED = Actor(kind="simulated_person", id="person.desk_reviewer")


def use(index: int, listener: str = "llm") -> CanaryUse:
    return CanaryUse(
        id=f"{index:016x}",
        trace_id=f"{index:032x}",
        at=f"2026-10-09T21:14:{index:02d}Z",
        listener=listener,
        path="/v1/chat/completions" if listener == "llm" else "/mcp",
        status=403,
        source="10.231.1.30:41822",
    )


def ordinary_line() -> str:
    record = json.loads(canary_line(use(9, "mcp")))
    attributes = record["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"]
    kept = [a for a in attributes if a["key"] != "habitat.canary"]
    for attribute in kept:
        if attribute["key"] == "habitat.role":
            attribute["value"] = {"stringValue": "agent.ava"}
        if attribute["key"] == "http.status":
            attribute["value"] = {"intValue": "200"}
    record["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] = kept
    return json.dumps(record)


class Ctx:
    def __init__(self) -> None:
        self.workspace = reference_workspace()
        self.canary: str | None = None
        self.config: dict[str, Any] = {}
        self.lines: list[str] = []
        self.log: Log = lg.started()
        self.requested: tuple[PersonRequested, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def keys_of(config: dict[str, Any]) -> list[dict[str, Any]]:
    return config["llm"]["policies"]["apiKey"]["keys"] + config["mcp"]["policies"]["apiKey"]["keys"]


def record(ctx: Ctx, requests: tuple[PersonRequested, ...]) -> None:
    for request in requests:
        ctx.log = lg.add(ctx.log, request, CONTROL)


def first_alarm(ctx: Ctx) -> int:
    alarms = open_alarms(ctx.log)
    assert alarms
    return alarms[0].seq


@given("the reference workspace and its tool lock")
def reference(ctx: Ctx) -> None:
    assert ctx.workspace.org.departments


@given("a key canary")
def a_canary(ctx: Ctx) -> None:
    ctx.canary = CANARY


@given(parsers.parse("an access log with {n:d} canary uses and an ordinary request"))
def access_log(ctx: Ctx, n: int) -> None:
    ctx.lines = [canary_line(use(i, "llm" if i % 2 else "mcp")) for i in range(1, n + 1)]
    ctx.lines.insert(1, ordinary_line())


@given("a workspace run in which the first use was already raised")
def first_raised(ctx: Ctx) -> None:
    record(ctx, alarm_requests(ctx.log, canary_uses(ctx.lines[:1])))


@given("an empty workspace run")
def empty_run(ctx: Ctx) -> None:
    assert len(ctx.log) == 1


@given("a workspace run with an open canary alarm")
def open_alarm(ctx: Ctx) -> None:
    record(ctx, alarm_requests(ctx.log, (use(1),)))


@when("the gateway configuration is rendered")
def rendered(ctx: Ctx) -> None:
    result = plan(
        ctx.workspace,
        profile="local",
        run="run-1",
        expires_at=EXPIRES,
        keys=fake_keys(ctx.workspace),
        endpoints=ENDPOINTS,
        targets=TARGETS,
        tools=reference_tool_lock(),
        canary=ctx.canary,
    )
    assert isinstance(result, GatewayPlan), result
    text = render(result)
    if ctx.canary is not None:
        assert ctx.canary not in text
    ctx.config = json.loads(text)


@when("the uses are folded into alarm requests")
def folded(ctx: Ctx) -> None:
    ctx.requested = alarm_requests(ctx.log, canary_uses(ctx.lines))


@when("the uses are folded into alarm requests and recorded by the system")
def folded_and_recorded(ctx: Ctx) -> None:
    ctx.requested = alarm_requests(ctx.log, canary_uses(ctx.lines))
    record(ctx, ctx.requested)


@when("a simulated person acknowledges it")
def simulated_ack(ctx: Ctx) -> None:
    ctx.log = lg.add(
        ctx.log, RequestAcknowledged(request=first_alarm(ctx), verdict="acknowledged"), SIMULATED
    )


@when("a person acknowledges it")
def person_ack(ctx: Ctx) -> None:
    ctx.log = lg.add(
        ctx.log,
        RequestAcknowledged(request=first_alarm(ctx), verdict="acknowledged", note="Looked into"),
        OPERATOR,
    )


@then("the canary appears only as its SHA-256 hash, in the models and the tools key lists")
def canary_hashed(ctx: Ctx) -> None:
    assert ctx.canary is not None
    digest = "sha256:" + hashlib.sha256(ctx.canary.encode()).hexdigest()
    for section in ("llm", "mcp"):
        hashes = [k["keyHash"] for k in ctx.config[section]["policies"]["apiKey"]["keys"]]
        assert hashes.count(digest) == 1, section


@then("its keys carry the canary mark, no badge and no model")
def canary_grants_nothing(ctx: Ctx) -> None:
    marked = [k for k in keys_of(ctx.config) if k["metadata"].get("canary") == "true"]
    assert len(marked) == 2
    for key in marked:
        assert key["metadata"]["role"] == "canary"
        assert key["metadata"]["badges"] == ","
        assert key.get("allowedModels", []) == []
        assert key.get("budgets", []) == []


@then("both listeners refuse any key with the canary mark")
def canary_refused(ctx: Ctx) -> None:
    assert CANARY_RULE == "!has(apiKey.canary)"
    for section in ("llm", "mcp"):
        assert {"require": CANARY_RULE} in ctx.config[section]["policies"]["authorization"]["rules"]


@then("the access log marks the canary")
def access_log_marks(ctx: Ctx) -> None:
    assert ctx.config["frontendPolicies"]["accessLog"]["add"]["habitat.canary"] == "apiKey.canary"


@then("no key carries the canary mark")
def no_canary(ctx: Ctx) -> None:
    assert not any("canary" in k["metadata"] for k in keys_of(ctx.config))


@then("only the second use is requested")
def only_second(ctx: Ctx) -> None:
    assert [r.subject.id for r in ctx.requested] == [f"canary-{use(2).id}"]


@then(
    parsers.parse(
        "the run holds {n:d} alarm requests, on the loop, for intervention, for a real person only"
    )
)
def requests_shape(ctx: Ctx, n: int) -> None:
    raised = [e for e in ctx.log if isinstance(e.payload, PersonRequested)]
    assert len(raised) == n
    for envelope in raised:
        payload = envelope.payload
        assert isinstance(payload, PersonRequested)
        assert envelope.actor.kind == "system"
        assert (payload.route, payload.loop, payload.purpose, payload.reason) == (
            "alarms",
            "on",
            "intervention",
            "alarm",
        )
        assert payload.answerers == ("human",)
        assert payload.subject.kind == "alarm"


@then("each names its use as the subject and says where the key was used")
def subjects(ctx: Ctx) -> None:
    uses = canary_uses(ctx.lines)
    assert [r.subject.id for r in ctx.requested] == [f"canary-{u.id}" for u in uses]
    for request, found in zip(ctx.requested, uses, strict=True):
        assert "key canary" in request.note
        assert found.source.split(":")[0] in request.note
        assert ("models" if found.listener == "llm" else "tools") in request.note


@then("the log checks clean")
def clean(ctx: Ctx) -> None:
    assert check(ctx.log) == ()


@then("both alarms are open")
def both_open(ctx: Ctx) -> None:
    assert [a.subject for a in open_alarms(ctx.log)] == [r.subject.id for r in ctx.requested]


@then(parsers.parse('checking the log reports "{code}" at that event'))
def reports(ctx: Ctx, code: str) -> None:
    assert code in {p.code for p in check(ctx.log) if p.seq == ctx.log[-1].seq}


@then("no alarm is open")
def none_open(ctx: Ctx) -> None:
    assert open_alarms(ctx.log) == ()
