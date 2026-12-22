"""Step definitions for features/broker.feature (design note 108 §3). Pure."""

import pytest
from hypothesis import given as given_
from hypothesis import settings
from hypothesis import strategies as st
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.broker import (
    AUDIT_START,
    PER_EPISODE,
    PER_HOOK_CALL,
    Allowed,
    AuditEntry,
    BrokerRequest,
    BrokerUse,
    Decision,
    Refused,
    audit_entry,
    audit_problems,
    broker_check,
)
from habitat_core.domain import ToolSpec
from habitat_core.plugin_kinds import Manifest

scenarios("broker.feature")

PLUGIN = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def tool(name: str, properties: dict[str, JsonValue], kind: str = "read") -> ToolSpec:
    return ToolSpec.model_validate(
        {
            "name": name,
            "description": name,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
            },
            "kind": kind,
        }
    )


TOOLS = {
    t.name: t
    for t in (
        tool("find_user_id_by_email", {"email": {"type": "string"}}),
        tool("get_order_details", {"order_id": {"type": "string"}}),
        tool(
            "cancel_pending_order",
            {"order_id": {"type": "string"}, "reason": {"type": "string"}},
            "write",
        ),
        tool("update_user_address", {"user_id": {"type": "string"}}, "write"),
        tool("transfer_to_human_agents", {"summary": {"type": "string"}}),
    )
}
WRITE_TOOL = {
    "name": "find_order",
    "description": "Find.",
    "parameters": {"type": "object"},
    "effect": "write",
}


class Ctx:
    def __init__(self) -> None:
        self.manifest = Manifest(kind="composite_tool")
        self.offered: dict[str, ToolSpec] = {}
        self.decisions: list[Decision] = []
        self.audit: list[AuditEntry] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def ask(
    ctx: Ctx,
    tool_name: str,
    arguments: dict[str, JsonValue],
    *,
    plugin: str = PLUGIN,
    use: BrokerUse | None = None,
) -> Decision:
    request = BrokerRequest(plugin=plugin, tool=tool_name, arguments=arguments)
    decision = broker_check(
        request,
        session_plugins=frozenset({PLUGIN}),
        manifest=ctx.manifest,
        offered=ctx.offered,
        use=use or BrokerUse(),
    )
    previous = ctx.audit[-1].digest if ctx.audit else AUDIT_START
    ctx.audit.append(
        audit_entry(previous, request, decision, "ok" if isinstance(decision, Allowed) else None)
    )
    ctx.decisions.append(decision)
    return decision


@given(parsers.parse('a composite tool that may call "{a}", "{b}" and "{c}" with one write'))
def composite(ctx: Ctx, a: str, b: str, c: str) -> None:
    ctx.manifest = Manifest.model_validate(
        {"kind": "composite_tool", "tools": [a, b, c], "writes": 1, "provides": [WRITE_TOOL]}
    )


@given("the episode offers those tools")
def offered(ctx: Ctx) -> None:
    ctx.offered = dict(TOOLS)


@when("the broker checks a call from a plugin artefact other than the session's")
def other_plugin(ctx: Ctx) -> None:
    ask(ctx, "find_user_id_by_email", {"email": "a@b.c"}, plugin=OTHER)


@when(parsers.parse('the broker checks a call to "{name}"'))
def call_to(ctx: Ctx, name: str) -> None:
    properties = TOOLS[name].parameters.get("properties")
    assert isinstance(properties, dict)
    ask(ctx, name, dict.fromkeys(properties, "x"))


@when(parsers.parse('the broker checks a call to "{name}" with an argument "{extra}"'))
def extra_argument(ctx: Ctx, name: str, extra: str) -> None:
    ask(ctx, name, {"order_id": "#W1", extra: True})


@when(parsers.parse('the broker checks a call to "{name}" whose order_id is a number'))
def wrong_type(ctx: Ctx, name: str) -> None:
    ask(ctx, name, {"order_id": 12})


@given(parsers.parse('a composite tool whose manifest also names "{name}"'))
def names_handoff(ctx: Ctx, name: str) -> None:
    ctx.manifest = ctx.manifest.model_copy(update={"tools": (*ctx.manifest.tools, name)})


@when(parsers.parse('the broker checks a call to "{name}" before any read'))
def write_first(ctx: Ctx, name: str) -> None:
    ask(ctx, name, {"order_id": "#W1", "reason": "no longer needed"})


@when("the broker checks a ninth call within one hook call")
def ninth(ctx: Ctx) -> None:
    ask(ctx, "get_order_details", {"order_id": "#W1"}, use=BrokerUse(in_hook=PER_HOOK_CALL))


@when("it checks a forty-first call in the episode")
def forty_first(ctx: Ctx) -> None:
    ask(ctx, "get_order_details", {"order_id": "#W1"}, use=BrokerUse(in_episode=PER_EPISODE))


@when("it checks a second write")
def second_write(ctx: Ctx) -> None:
    ask(
        ctx,
        "cancel_pending_order",
        {"order_id": "#W1", "reason": "no longer needed"},
        use=BrokerUse(in_episode=2, writes=1, read_succeeded=True),
    )


@when(parsers.parse('the broker checks a call to "{name}" with its email'))
def allowed_call(ctx: Ctx, name: str) -> None:
    ask(ctx, name, {"email": "sara.doe@example.com"})


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    (decision,) = ctx.decisions
    assert isinstance(decision, Refused), decision
    assert name in f"{decision.check}: {decision.reason}", decision
    assert ctx.audit[-1].outcome == "refused"


@then("each is refused naming its budget")
def budgets(ctx: Ctx) -> None:
    assert len(ctx.decisions) == 3
    for decision in ctx.decisions:
        assert isinstance(decision, Refused), decision
        assert decision.check == "budget"


@then("it is allowed")
def allowed(ctx: Ctx) -> None:
    (decision,) = ctx.decisions
    assert isinstance(decision, Allowed)


@then("the audit holds one entry chained to the start")
def chained(ctx: Ctx) -> None:
    (entry,) = ctx.audit
    assert entry.previous == AUDIT_START
    assert audit_problems(ctx.audit) == ()


# --- Properties: no refused request reaches the tools; the chain verifies --------------------

names = st.sampled_from(sorted(TOOLS))
values = st.one_of(st.text(max_size=5), st.integers(), st.booleans(), st.none())
argument_maps = st.dictionaries(
    st.sampled_from(("email", "order_id", "reason", "user_id", "summary", "admin")),
    values,
    max_size=3,
)
uses = st.builds(
    BrokerUse,
    in_hook=st.integers(0, PER_HOOK_CALL + 1),
    in_episode=st.integers(0, PER_EPISODE + 1),
    writes=st.integers(0, 2),
    read_succeeded=st.booleans(),
)


@settings(max_examples=300, deadline=None)
@given_(st.lists(st.tuples(names, argument_maps, uses, st.booleans()), min_size=1, max_size=12))
def test_only_allowed_requests_reach_the_tools_and_the_chain_verifies(cases) -> None:
    manifest = Manifest.model_validate(
        {
            "kind": "composite_tool",
            "tools": ["find_user_id_by_email", "get_order_details", "cancel_pending_order"],
            "writes": 1,
            "provides": [WRITE_TOOL],
        }
    )
    audit: list[AuditEntry] = []
    for name, arguments, use, ours in cases:
        request = BrokerRequest(plugin=PLUGIN if ours else OTHER, tool=name, arguments=arguments)
        decision = broker_check(
            request, session_plugins=frozenset({PLUGIN}), manifest=manifest, offered=TOOLS, use=use
        )
        if isinstance(decision, Allowed):
            assert ours
            assert name in manifest.tools
            assert set(arguments) <= {"email", "order_id", "reason"}
            assert use.in_hook < PER_HOOK_CALL and use.in_episode < PER_EPISODE  # noqa: PT018
            if decision.write:
                assert use.read_succeeded and use.writes < 1  # noqa: PT018
        previous = audit[-1].digest if audit else AUDIT_START
        audit.append(audit_entry(previous, request, decision, None))
    assert audit_problems(audit) == ()
    forged = [audit[0].model_copy(update={"tool": audit[0].tool + "_forged"}), *audit[1:]]
    assert audit_problems(forged) != ()
