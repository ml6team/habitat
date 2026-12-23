"""Model role names and route patterns (design note 003, ADR model-roles).

A role names what a model is for, never which provider serves it. A route
pattern is a role, a prefix ending in `.*`, or `*`. The most specific matching
pattern wins: an exact role, then the longest prefix, then `*`. Simulated people
answer through `person.<name>` roles (design notes 060 and 070). The second model of the
harness's agents reads through `read.<agent>` roles (design note 164).
"""

import re

_SEGMENT = r"[a-z][a-z0-9_]*"
ROLE = re.compile(
    rf"^(?:agent\.{_SEGMENT}\.{_SEGMENT}"
    rf"|(?:customer|judge|reflect|design|embed|plan|person|read)\.{_SEGMENT})$"
)
PATTERN = re.compile(rf"^(?:\*|(?:{_SEGMENT}\.)+\*|{ROLE.pattern[1:-1]})$")


def is_role(name: str) -> bool:
    return ROLE.fullmatch(name) is not None


def is_pattern(pattern: str) -> bool:
    return PATTERN.fullmatch(pattern) is not None


def matches(pattern: str, role: str) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        return role.startswith(pattern[:-1])
    return pattern == role


def specificity(pattern: str) -> tuple[int, int]:
    """Exact roles rank above every prefix; longer prefixes rank above shorter ones."""
    if pattern == "*":
        return (0, 0)
    if pattern.endswith(".*"):
        return (1, pattern.count("."))
    return (2, pattern.count("."))


def resolve(role: str, patterns: tuple[str, ...]) -> str | None:
    candidates = [p for p in patterns if matches(p, role)]
    return max(candidates, key=specificity) if candidates else None
