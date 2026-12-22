"""Step definitions for features/roles.feature (design notes 003 and 070)."""

from pytest_bdd import parsers, scenarios, then

from habitat_core.roles import is_pattern, is_role

scenarios("roles.feature")


@then(parsers.parse('"{name}" is not a role'))
def not_a_role(name: str) -> None:
    assert not is_role(name)


@then(parsers.parse('"{name}" is a role'))
def a_role(name: str) -> None:
    assert is_role(name)
    assert is_pattern(name)
