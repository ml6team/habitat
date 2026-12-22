"""Step definitions for features/abilities.feature (design note 143, B143.3 to B143.6).

Offline on a short policy shaped like τ's retail policy (its preamble's capability list and
confirmation rule, its shared sections and its process sections) and τ's retail tools by name
and kind; the last scenario on τ's data."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from habitat_core.domain import ToolSpec
from pytest_bdd import given, scenarios, then, when

from habitat_pack_tau.customer import COLLEAGUES, simulator_instructions
from habitat_pack_tau.processes import (
    ABILITIES_HEADING,
    CATALOGUES,
    DEFINING,
    abilities,
    role_policy,
    role_tools,
    store_policy,
)

scenarios("abilities.feature")

POLICY = """# Retail agent policy

As a retail agent, you can help users:

- **cancel or modify pending orders**
- **return or exchange delivered orders**
- **modify their default user address**
- **provide information about their own profile, orders, and related products**

At the beginning of the conversation, you have to authenticate the user identity.

Before taking any action that updates the database (cancel, modify, return, exchange), you must
list the action details and obtain explicit user confirmation (yes) to proceed.

You should transfer the user to a human agent if and only if the request cannot be handled
within the scope of your actions.

## Domain basic

Users, products and orders.

## Generic action rules

Generally, you can only take action on pending or delivered orders.

Exchange or modify order tools can only be called once per order. Be sure that all items to be
changed are collected into a list before making the tool call!!!

## Cancel pending order

An order can only be cancelled if its status is 'pending'.

## Modify pending order

An order can only be modified if its status is 'pending'.

## Return delivered order

An order can only be returned if its status is 'delivered'.

## Exchange delivered order

An order can only be exchanged if its status is 'delivered'.
"""

READS = (
    "find_user_id_by_email",
    "find_user_id_by_name_zip",
    "get_order_details",
    "get_product_details",
    "get_user_details",
    "list_all_product_types",
    "calculate",
    "transfer_to_human_agents",
)
WRITES = (
    "cancel_pending_order",
    "modify_pending_order_items",
    "modify_pending_order_address",
    "modify_pending_order_payment",
    "modify_user_address",
    "return_delivered_order_items",
    "exchange_delivered_order_items",
)


def spec(name: str, kind: str) -> ToolSpec:
    return ToolSpec.model_validate(
        {"name": name, "description": name, "parameters": {"type": "object"}, "kind": kind}
    )


TOOLS = (*(spec(n, "read") for n in READS), *(spec(n, "write") for n in WRITES))
TEAM: Mapping[str, tuple[str, ...]] = {
    "gus": ("inform", "cancel_order"),
    "jun": (
        "modify_order_items",
        "modify_order_address",
        "modify_order_payment",
        "modify_user_address",
    ),
    "lena": ("return_items", "exchange_items"),
}


class Ctx:
    def __init__(self) -> None:
        self.tools: dict[str, tuple[str, ...]] = {}
        self.lists: dict[str, tuple[str, str, str]] = {}
        self.policy = ""
        self.instructions = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def colleagues(agent: str) -> dict[str, tuple[str, ...]]:
    return {other: owned for other, owned in TEAM.items() if other != agent}


def seat_tools(agent: str) -> tuple[str, ...]:
    return (*role_tools("retail", TOOLS, TEAM[agent]), "hand_over")


def parts(text: str) -> tuple[str, str, str]:
    """The section's "You can" line, its "You cannot" line and what follows them."""
    can = next(line for line in text.splitlines() if line.startswith("You can: "))
    cannot = next(line for line in text.splitlines() if line.startswith("You cannot: "))
    rest = text.split(cannot, 1)[1]
    return can.removeprefix("You can: "), cannot.removeprefix("You cannot: "), rest


@given("the Shop's team of three on the retail tools")
def team(ctx: Ctx) -> None:
    ctx.tools = {agent: seat_tools(agent) for agent in TEAM}


@given("the retail policy and every retail tool")
def every_tool(ctx: Ctx) -> None:
    ctx.tools = {"alone": tuple(t.name for t in TOOLS)}


@given("the retail policy and the Shop's team of three")
def policy_and_team(ctx: Ctx) -> None:
    team(ctx)


@when("each seat's lists are generated")
def generated(ctx: Ctx) -> None:
    for agent, tools in ctx.tools.items():
        ctx.lists[agent] = parts(abilities("retail", tools, TEAM[agent], colleagues(agent)))


@when("each seat's tools are scoped")
def scoped(ctx: Ctx) -> None:
    assert ctx.tools


@when("the policy for a store's single agent is built")
def single(ctx: Ctx) -> None:
    ctx.policy = store_policy("retail", POLICY, ctx.tools["alone"])
    ctx.lists["alone"] = parts(ctx.policy)


def sliced(ctx: Ctx, agent: str) -> None:
    ctx.policy = role_policy("retail", POLICY, TEAM[agent], ctx.tools[agent], colleagues(agent))


@when("Gus's policy is sliced")
def gus_sliced(ctx: Ctx) -> None:
    sliced(ctx, "gus")


@when("Jun's policy is sliced")
def jun_sliced(ctx: Ctx) -> None:
    sliced(ctx, "jun")


@when("a customer's instructions are written for a visit")
def instructions(ctx: Ctx) -> None:
    ctx.instructions = simulator_instructions("You want to cancel an order.", None, "")


@then("Gus can cancel a pending order and cannot change an order or return items")
def gus_can(ctx: Ctx) -> None:
    can, cannot, _ = ctx.lists["gus"]
    assert "cancel a pending order" in can
    assert "change the items of a pending order" not in can
    assert "return items of a delivered order" not in can
    assert "change the items of a pending order" in cannot
    assert "return items of a delivered order" in cannot


@then("Jun can change a pending order's items, address and payment and the account's address")
def jun_can(ctx: Ctx) -> None:
    can, _, _ = ctx.lists["jun"]
    for words in (
        "change the items of a pending order",
        "change a pending order's address",
        "change a pending order's payment",
        "change the address on the account",
    ):
        assert words in can, can
    assert "cancel a pending order" not in can


@then("Lena can return and exchange a delivered order's items")
def lena_can(ctx: Ctx) -> None:
    can, _, _ = ctx.lists["lena"]
    assert "return items of a delivered order" in can
    assert "exchange items of a delivered order" in can
    assert "change the items of a pending order" not in can


def described(process: str) -> str:
    found = next(p for p in CATALOGUES["retail"] if p.label == process)
    return found.description[0].lower() + found.description[1:]


@then('every process a seat\'s "You can" names is one whose tool the seat holds')
def can_has_tools(ctx: Ctx) -> None:
    for agent, (can, _, _) in ctx.lists.items():
        held = set(ctx.tools[agent])
        for tool, process in DEFINING["retail"].items():
            if described(process) in can:
                assert any(t in held for t, p in DEFINING["retail"].items() if p == process), (
                    agent,
                    tool,
                )


def owner_of(cannot: str, words: str) -> str:
    segment = next(s for s in cannot.split("; ") if words in s)
    return segment.rsplit("(", 1)[1].removesuffix(")").removesuffix(".")


@then('Gus\'s "You cannot" names Jun for changing an order and Lena for returns')
def gus_cannot(ctx: Ctx) -> None:
    _, cannot, _ = ctx.lists["gus"]
    assert owner_of(cannot, "change the items of a pending order") == "Jun does"
    assert owner_of(cannot, "return items of a delivered order") == "Lena does"


@then('Jun\'s "You cannot" names Gus for cancelling and Lena for returns')
def jun_cannot(ctx: Ctx) -> None:
    _, cannot, _ = ctx.lists["jun"]
    assert owner_of(cannot, "cancel a pending order") == "Gus does"
    assert owner_of(cannot, "return items of a delivered order") == "Lena does"


@then('Lena\'s "You cannot" names Gus for cancelling and Jun for changing an order')
def lena_cannot(ctx: Ctx) -> None:
    _, cannot, _ = ctx.lists["lena"]
    assert owner_of(cannot, "cancel a pending order") == "Gus does"
    assert owner_of(cannot, "change a pending order's address") == "Jun does"


@then("every seat is told to hand over without collecting the change's details")
def hand_over_told(ctx: Ctx) -> None:
    for agent in TEAM:
        _, _, rest = ctx.lists[agent]
        assert "hand over" in rest
        assert "do not collect the change's details" in rest


@then(
    'the section "What you can and cannot do" follows the preamble and comes before "Domain basic"'
)
def placed(ctx: Ctx) -> None:
    heading = ctx.policy.index(ABILITIES_HEADING)
    assert ctx.policy.index("You should transfer the user to a human agent") < heading
    assert heading < ctx.policy.index("## Domain basic")


@then(
    'its "You can" names cancelling, changing, returning and exchanging orders and changing '
    "the account's address"
)
def single_can(ctx: Ctx) -> None:
    can, _, _ = ctx.lists["alone"]
    for process in DEFINING["retail"].values():
        assert described(process) in can, process


@then('its "You cannot" names no colleague')
def no_colleague(ctx: Ctx) -> None:
    _, cannot, rest = ctx.lists["alone"]
    assert " does)" not in cannot
    assert "hand over" not in rest


@then("the policy still holds every section of τ's retail policy")
def every_section(ctx: Ctx) -> None:
    for line in POLICY.splitlines():
        if line.startswith("## "):
            assert line in ctx.policy
    assert "As a retail agent, you can help users:" in ctx.policy


@then('it holds the section "Cancel pending order"')
def holds_cancel(ctx: Ctx) -> None:
    assert "## Cancel pending order" in ctx.policy


@then(
    'it holds none of "Modify pending order", "Return delivered order" and "Exchange delivered '
    'order"'
)
def none_of_modify(ctx: Ctx) -> None:
    for title in ("Modify pending order", "Return delivered order", "Exchange delivered order"):
        assert f"## {title}" not in ctx.policy


@then("its preamble lists none of the store's capabilities")
def no_capabilities(ctx: Ctx) -> None:
    assert "you can help users" not in ctx.policy
    assert "**return or exchange delivered orders**" not in ctx.policy
    assert "(cancel, modify, return, exchange)" not in ctx.policy
    assert "obtain explicit user confirmation (yes)" in ctx.policy


@then("it holds no rule on exchange or modify tools")
def no_exchange_rule(ctx: Ctx) -> None:
    assert "Exchange or modify order tools" not in ctx.policy
    assert "Generally, you can only take action on pending or delivered orders." in ctx.policy


@then('it holds the section "Modify the account\'s default address"')
def account_section(ctx: Ctx) -> None:
    assert "## Modify the account's default address" in ctx.policy


@then("it says the account's default address can be changed at any time")
def any_time(ctx: Ctx) -> None:
    assert "can be changed at any time" in ctx.policy
    assert "does not change any order's address" in ctx.policy


@then("it says a pending order's address is changed on its own when the customer wants that too")
def order_address_too(ctx: Ctx) -> None:
    assert "change that order on its own with modify_pending_order_address" in ctx.policy


@then(
    "its generic rule on pending or delivered orders says it does not limit the account's address"
)
def qualified(ctx: Ctx) -> None:
    rule = "Generally, you can only take action on pending or delivered orders."
    after = ctx.policy.split(rule, 1)[1]
    assert after.lstrip().startswith("This does not limit the account's default address")


@then(
    'it holds none of "Cancel pending order", "Return delivered order" and "Exchange '
    'delivered order"'
)
def none_of_cancel(ctx: Ctx) -> None:
    for title in ("Cancel pending order", "Return delivered order", "Exchange delivered order"):
        assert f"## {title}" not in ctx.policy


@then('every seat holds "transfer_to_human_agents"')
def every_transfer(ctx: Ctx) -> None:
    assert all("transfer_to_human_agents" in tools for tools in ctx.tools.values())


@then('only Jun holds "modify_user_address"')
def only_jun(ctx: Ctx) -> None:
    assert [a for a, t in ctx.tools.items() if "modify_user_address" in t] == ["jun"]


@then('only Gus holds "cancel_pending_order"')
def only_gus(ctx: Ctx) -> None:
    assert [a for a, t in ctx.tools.items() if "cancel_pending_order" in t] == ["gus"]


@then(
    "they say the company may pass the chat between colleagues and that this is not a transfer "
    "to a human"
)
def colleague_line(ctx: Ctx) -> None:
    assert COLLEAGUES in ctx.instructions
    assert "not a transfer to a human" in COLLEAGUES
    assert COLLEAGUES in simulator_instructions("You want to cancel an order.", None, None)


# --- On τ's data ------------------------------------------------------------------------------


@given("τ's data at the pinned tag")
def tau_data(tau_data_dir: Path) -> None:
    del tau_data_dir


@when(
    "the prompt of each store's single agent and of each seat of the Shop is built",
    target_fixture="prompts",
)
def prompts() -> dict[str, tuple[str, frozenset[str]]]:
    from habitat_pack_tau import environment

    found: dict[str, tuple[str, frozenset[str]]] = {}
    for domain in ("retail", "airline", "telecom", "banking_knowledge"):
        pack: Any = environment(domain, {})
        task = pack.catalogue()[0].id
        held = frozenset(t.name for t in pack.tools(task) if t.side == "agent")
        found[domain] = (pack.policy(), held)
    retail: Any = environment("retail", {})
    task = retail.catalogue()[0].id
    for agent, owned in TEAM.items():
        held = frozenset((*retail.role_tools(task, owned), "hand_over"))
        found[f"retail/{agent}"] = (retail.role_policy(owned, colleagues(agent)), held)
    return found


@then('each holds a "You can" and a "You cannot" list after its preamble')
def both_lists(prompts: dict[str, tuple[str, frozenset[str]]]) -> None:
    for name, (policy, _) in prompts.items():
        heading = policy.index(ABILITIES_HEADING)
        first = policy.index("\n## ")
        assert heading <= first + 1, name
        assert "You can: " in policy, name
        assert "You cannot: " in policy, name


@then('each "You can" names only processes whose tools the agent holds')
def can_only_held(prompts: dict[str, tuple[str, frozenset[str]]]) -> None:
    for name, (policy, held) in prompts.items():
        domain = name.split("/")[0]
        can, _, _ = parts(policy)
        for process in CATALOGUES[domain]:
            words = process.description[0].lower() + process.description[1:]
            tools = [t for t, p in DEFINING.get(domain, {}).items() if p == process.label]
            if tools and words in can:
                assert any(t in held for t in tools) or (
                    domain == "banking_knowledge" and "call_discoverable_agent_tool" in held
                ), (name, process.label)
