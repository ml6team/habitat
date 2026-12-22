"""Design note 133 (B133.2): a team the workspace refuses names each problem."""

from typing import Any

# pyright: reportPrivateUsage=false
from habitat_core.workspace import AgentManifest, OrgManifest, _team_problems


def agent(id_: str, badges: tuple[str, ...]) -> AgentManifest:
    return AgentManifest(
        version=0, id=id_, name=id_.title(), role_card="Customer service.", badges=badges,
        harness="tau-tools", modules=("resolve",),
    )  # fmt: skip


AGENTS = (
    agent("gus", ("retail",)),
    agent("jun", ("retail", "telecom")),
    agent("lena", ("airline", "retail")),
    agent("dev", ("airline",)),
)


def org(team: dict[str, Any]) -> OrgManifest:
    return OrgManifest.model_validate(
        {
            "version": 0,
            "departments": [
                {"id": "retail", "name": "Shop", "pack": "tau", "domain": "retail"},
                {"id": "airline", "name": "Airline", "pack": "tau", "domain": "airline"},
            ],
            "teams": {"retail": team},
        }
    )


GOOD = {
    "front": "gus",
    "roles": [
        {"agent": "gus", "title": "Front desk", "processes": ["inform", "cancel_order"]},
        {"agent": "jun", "title": "Order changes", "processes": ["modify_order_items"]},
        {"agent": "lena", "title": "Returns", "processes": ["return_items", "transfer"]},
    ],
}


def messages(team: dict[str, Any]) -> str:
    return " | ".join(p.message for p in _team_problems(org(team), AGENTS))


def test_a_good_team_has_no_problem() -> None:
    assert messages(GOOD) == ""


def test_a_front_desk_outside_the_roles_is_named() -> None:
    assert "front desk 'ava'" in messages({**GOOD, "front": "ava"})


def test_a_role_without_the_badge_is_named() -> None:
    roles = [*GOOD["roles"], {"agent": "dev", "title": "Lead", "processes": ["exchange_items"]}]
    assert "'dev' holds no badge for 'retail'" in messages({**GOOD, "roles": roles})


def test_a_process_owned_twice_is_named() -> None:
    roles = [*GOOD["roles"][:2], {"agent": "lena", "title": "Returns", "processes": ["inform"]}]
    assert "'inform' is owned by two roles" in messages({**GOOD, "roles": roles})


def test_an_agent_in_two_roles_is_named() -> None:
    roles = [*GOOD["roles"], {"agent": "gus", "title": "Lead", "processes": ["exchange_items"]}]
    assert "'gus' plays two roles" in messages({**GOOD, "roles": roles})


def test_an_org_without_teams_keeps_its_digest() -> None:
    plain = OrgManifest.model_validate(
        {
            "version": 0,
            "departments": [{"id": "retail", "name": "Shop", "pack": "tau", "domain": "retail"}],
        }
    )
    assert "teams" not in plain.model_dump(mode="json")
