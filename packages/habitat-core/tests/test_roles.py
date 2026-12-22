"""Role grammar and most-specific-wins resolution (design notes 002 and 003)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from habitat_core.roles import is_role, matches, resolve, specificity

segment = st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True)


@pytest.mark.parametrize(
    "role",
    [
        "agent.ava.triage",
        "customer.retail",
        "judge.tone",
        "reflect.gepa",
        "design.envharness",
        "embed.banking",
        "plan.ava",
    ],
)
def test_valid_roles(role: str) -> None:
    assert is_role(role)


@pytest.mark.parametrize(
    "role", ["Agent-Ava", "agent.ava", "agent.ava.triage.extra", "chef.ava", "judge.", ""]
)
def test_invalid_roles(role: str) -> None:
    assert not is_role(role)


def test_patterns_match_by_prefix() -> None:
    assert matches("agent.*", "agent.ava.triage")
    assert matches("agent.ava.*", "agent.ava.triage")
    assert matches("*", "judge.tone")
    assert matches("agent.ava.triage", "agent.ava.triage")
    assert not matches("agent.ava.*", "agent.bob.triage")
    assert not matches("agent.ava.triage", "agent.ava.resolve")


@given(segment, segment)
def test_exact_beats_prefix_beats_star(agent: str, module: str) -> None:
    role = f"agent.{agent}.{module}"
    patterns = ("*", "agent.*", f"agent.{agent}.*", role)
    assert resolve(role, patterns) == role
    assert resolve(role, patterns[:3]) == f"agent.{agent}.*"
    assert resolve(role, patterns[:2]) == "agent.*"
    assert resolve(role, patterns[:1]) == "*"
    assert resolve(role, ("judge.*",)) is None
    assert specificity(role) > specificity(f"agent.{agent}.*") > specificity("agent.*")
