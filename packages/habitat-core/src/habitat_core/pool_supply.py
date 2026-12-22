"""Design note 176, part 1b: how many fresh groups a pool holds where a class applies. Pure.

A pool group is a τ task id without its persona. A telecom id names its faults,
`[mms_issue]airplane_mode_on|data_mode_off[PERSONA:Easy]`; a fault's kind is read from the fix
τ requires of it in the tasks that hold it alone. The supply counts the groups outside the
catalogue by fault cap, and by kind under each cap. What a class may select is a description
of the work known before any outcome, so the counts read no play.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, Literal

from pydantic import Field

from .domain import Value

Kind = Literal["toggle", "customer action", "line fix", "transfer"]
KINDS: Final[tuple[Kind, ...]] = ("toggle", "customer action", "line fix", "transfer")
_PERSONA: Final = re.compile(r"\[PERSONA:[^\]]*\]")
_FAULTS: Final = re.compile(r"^\[[^\]]*\](?P<faults>[^\[]*)")
# A customer's action that is a toggle (τ's telecom user tools `toggle_*`); the hand-over tool.
_TOGGLE: Final = "toggle_"
_TRANSFER: Final = "transfer_to_human_agents"


class PoolTask(Value):
    """A τ task: its id and the fixes its evaluation requires, each (requestor, action)."""

    id: str
    fixes: tuple[tuple[str, str], ...] = ()


class Supply(Value):
    cap: int = Field(ge=1)
    groups: int = Field(ge=0)
    by_kind: dict[str, int]
    members: frozenset[str]


def group_of(task_id: str) -> str:
    """B176.7: the group, the task id without its persona."""
    return _PERSONA.sub("", task_id)


def faults_of(task_id: str) -> tuple[str, ...]:
    """B176.8: the faults the id names, in its order; none when it names none."""
    found = _FAULTS.match(task_id)
    if found is None:
        return ()
    return tuple(f for f in found.group("faults").split("|") if f)


def _kind(requestor: str, action: str) -> Kind:
    if action == _TRANSFER:
        return "transfer"
    if requestor == "user":
        return "toggle" if action.startswith(_TOGGLE) else "customer action"
    return "line fix"


def fault_kinds(tasks: Iterable[PoolTask]) -> Mapping[str, frozenset[str]]:
    """B176.8: each fault's kinds, from the fixes required of the tasks that hold it alone; a
    fault that never stands alone has none."""
    kinds: dict[str, set[str]] = defaultdict(set)
    for task in tasks:
        faults = faults_of(task.id)
        if len(faults) == 1:
            kinds[faults[0]].update(_kind(r, a) for r, a in task.fixes)
    return {fault: frozenset(found) for fault, found in kinds.items()}


def supply(
    tasks: Sequence[PoolTask], catalogue: Iterable[str], caps: Sequence[int]
) -> tuple[Supply, ...]:
    """B176.7, B176.8: the pool's groups outside the catalogue's groups with at most `cap`
    faults, for each cap, and how many of them hold each kind."""
    kinds = fault_kinds(tasks)
    # A group the catalogue holds under any persona is the catalogue's, never the pool's.
    kept = frozenset(group_of(task) for task in catalogue)
    groups: dict[str, tuple[str, ...]] = {}
    for task in tasks:
        if group_of(task.id) not in kept:
            groups.setdefault(group_of(task.id), faults_of(task.id))
    found: list[Supply] = []
    for cap in caps:
        members = {g: f for g, f in groups.items() if len(f) <= cap}
        by_kind = {
            kind: sum(any(kind in kinds.get(fault, ()) for fault in f) for f in members.values())
            for kind in KINDS
        }
        found.append(
            Supply(cap=cap, groups=len(members), by_kind=by_kind, members=frozenset(members))
        )
    return tuple(found)


def supply_lines(found: Sequence[Supply]) -> tuple[str, ...]:
    """The supply as a Markdown table, one line a cap."""
    lines = [
        "| At most faults | Groups | " + " | ".join(k.capitalize() for k in KINDS) + " |",
        "|---|---|" + "---|" * len(KINDS),
    ]
    for s in found:
        cells = " | ".join(str(s.by_kind.get(k, 0)) for k in KINDS)
        lines.append(f"| {s.cap} | {s.groups} | {cells} |")
    return tuple(lines)
