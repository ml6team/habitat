"""Pools: tasks a pack serves beyond a department's catalogue (design note 104). Pure.

A pool's listing names each task outside the catalogue with its case type and nothing else:
never a task's content, which only a session on it may reveal. A pack offers task sets
through the optional `TaskSets` capability; a pack without it has its catalogue only.
"""

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from habitat_core.domain import Value


@runtime_checkable
class TaskSets(Protocol):
    """Optional on an `EnvironmentPack`: the domain's task sets beyond its catalogue (design
    note 104). `pool` lists a set's tasks outside the catalogue as (id, case type) pairs and
    raises `ValueError` for a set the domain does not have; `serves` says whether a task of
    that id is in any of the sets, so a session opens on it by its id alone."""

    def task_sets(self) -> tuple[str, ...]: ...
    def pool(self, task_set: str) -> tuple[tuple[str, str], ...]: ...
    def serves(self, task_id: str) -> bool: ...


class PoolTask(Value):
    """One task of a pool: its id and case type, never its content."""

    id: str
    case_type: str


class PoolListing(Value):
    department: str
    task_set: str
    tasks: tuple[PoolTask, ...]


def listing(department: str, task_set: str, pairs: Iterable[tuple[str, str]]) -> PoolListing:
    """The listing of a task set's (id, case type) pairs, in the pack's order."""
    return PoolListing(
        department=department,
        task_set=task_set,
        tasks=tuple(PoolTask(id=task_id, case_type=case) for task_id, case in pairs),
    )
