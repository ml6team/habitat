"""Design note 133 (B133.1): what one role of the Shop's team sees."""

from pathlib import Path
from typing import Any

import pytest

from habitat_pack_tau.processes import role_policy

POLICY = """# Retail agent policy

Authenticate first. Transfer if and only if out of scope.

## Domain basic

Users, products, orders.

## Generic action rules

One tool call at a time.

## Cancel pending order

Cancel rules.

## Modify pending order

Modify rules.

## Return delivered order

Return rules.

## Exchange delivered order

Exchange rules.
"""


def test_a_role_reads_the_shared_part_and_its_own_sections() -> None:
    found = role_policy("retail", POLICY, ("return_items", "exchange_items"))
    assert "Authenticate first." in found
    assert "## Domain basic" in found
    assert "## Generic action rules" in found
    assert "## Return delivered order" in found
    assert "## Exchange delivered order" in found
    assert "## Cancel pending order" not in found
    assert "## Modify pending order" not in found


def test_the_front_desk_reads_cancellations_only() -> None:
    found = role_policy("retail", POLICY, ("inform", "cancel_order"))
    assert "## Cancel pending order" in found
    assert "## Return delivered order" not in found


def test_a_domain_without_a_mapping_reads_it_all() -> None:
    assert role_policy("telecom", POLICY, ("inform",)) == POLICY


@pytest.mark.tau
def test_retail_roles_hold_their_tools(tau_data_dir: Path) -> None:
    from habitat_pack_tau import environment

    pack: Any = environment("retail", {})
    task = next(iter(t.id for t in pack.catalogue()))
    front = set(pack.role_tools(task, ("inform", "cancel_order")))
    changes = set(
        pack.role_tools(
            task,
            (
                "modify_order_items",
                "modify_order_address",
                "modify_order_payment",
                "modify_user_address",
            ),
        )
    )
    reads = {"find_user_id_by_email", "get_order_details", "calculate"}
    assert reads <= front & changes
    assert "cancel_pending_order" in front
    assert "cancel_pending_order" not in changes
    assert "modify_user_address" in changes
    # Design note 143 (decision 14): every seat holds the transfer to a person.
    assert "transfer_to_human_agents" in front & changes
    assert "return_delivered_order_items" not in front | changes
    policy = pack.role_policy(("return_items", "exchange_items"), {"gus": ("cancel_order",)})
    assert "## Return delivered order" in policy
    assert "## Cancel pending order" not in policy
    assert "cancel a pending order (Gus does)" in policy
