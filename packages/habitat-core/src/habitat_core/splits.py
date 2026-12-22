"""Train, validation and sealed test splits, drawn once and locked (design note 011), and the
held-out evaluation split a department may carve from its train pool (design note 104).

`draw` is a pure function of the split policy and each department's catalogue. Sealed
task ids are kept only as digests. `check_lock` redraws and names every department
whose catalogue, policy or committed split no longer agrees. Documents call the
validation split "selection"; the lock and the log keep its recorded name (note 104).
"""

import random
from collections.abc import Mapping
from typing import Literal

from pydantic import Field

from .canonical import canonical_json, sha256_hex
from .domain import Split, TaskInfo, Value
from .problems import Problem, Problems

SPLIT_FILE = "splits.yaml"
LOCK_FILE = "splits.lock.json"


def _empty(value: object) -> bool:
    """Fields added by design note 104 are omitted when empty, so a policy or a lock from
    before it dumps and digests as it did (B104.5)."""
    return not value


class SplitPolicy(Value):
    version: Literal[0]
    seed: int
    validation_fraction: float = Field(gt=0, lt=1)
    test_counts: dict[str, int] = Field(default_factory=dict)
    evaluation_counts: dict[str, int] = Field(default_factory=dict, exclude_if=_empty)


class DepartmentSplit(Value):
    catalogue: str
    train: tuple[str, ...]
    validation: tuple[str, ...]
    test: tuple[str, ...]
    evaluation: tuple[str, ...] = Field(default=(), exclude_if=_empty)


class SplitLock(Value):
    version: Literal[0]
    policy: str
    departments: dict[str, DepartmentSplit]


def lock_digest(lock: SplitLock) -> str:
    """The digest a result names (design note 104, B104.8)."""
    return "sha256:" + sha256_hex(canonical_json(lock.model_dump(mode="json")))


def sealed_digest(department: str, task_id: str) -> str:
    return "sha256:" + sha256_hex(f"{department}:{task_id}")


def catalogue_digest(tasks: tuple[TaskInfo, ...]) -> str:
    return "sha256:" + sha256_hex(canonical_json([t.model_dump(mode="json") for t in tasks]))


def policy_digest(policy: SplitPolicy) -> str:
    return "sha256:" + sha256_hex(canonical_json(policy.model_dump(mode="json")))


def _problem(code: str, department: str, message: str) -> Problem:
    return Problem(code=code, message=f"{department}: {message}", path=f"departments.{department}")


def _draw_department(
    department: str, tasks: tuple[TaskInfo, ...], policy: SplitPolicy
) -> DepartmentSplit | Problem:
    ids = [t.id for t in tasks]
    natives = {t.native_split for t in tasks}
    count = policy.test_counts.get(department)
    if natives == {None}:
        if count is None:
            return _problem("no_split", department, "no native split and no declared test count")
        if not 0 < count < len(ids):
            return _problem("bad_test_count", department, f"test count {count} of {len(ids)}")
        sealed = set(random.Random(f"{policy.seed}:{department}:test").sample(ids, count))
        pool = [i for i in ids if i not in sealed]
    elif None in natives:
        return _problem("mixed_split", department, "some tasks have a native split, some not")
    else:
        if count is not None:
            return _problem("test_count_with_native", department, "has a native split")
        sealed = {t.id for t in tasks if t.native_split == "test"}
        pool = [t.id for t in tasks if t.native_split == "train"]
    size = round(len(pool) * policy.validation_fraction)
    held = set(random.Random(f"{policy.seed}:{department}:validation").sample(pool, size))
    rest = [i for i in pool if i not in held]
    evaluated = _draw_evaluation(department, rest, policy)
    if isinstance(evaluated, Problem):
        return evaluated
    return DepartmentSplit(
        catalogue=catalogue_digest(tasks),
        train=tuple(i for i in rest if i not in evaluated),
        validation=tuple(i for i in pool if i in held),
        test=tuple(sealed_digest(department, i) for i in ids if i in sealed),
        evaluation=tuple(i for i in rest if i in evaluated),
    )


def _draw_evaluation(department: str, train: list[str], policy: SplitPolicy) -> set[str] | Problem:
    """Held-out evaluation tasks from what the validation draw left of the train pool, with a
    seed of their own, so validation is the same with or without a count (design note 104)."""
    count = policy.evaluation_counts.get(department)
    if count is None:
        return set()
    if not 0 < count < len(train):
        return _problem(
            "bad_evaluation_count", department, f"evaluation count {count} of {len(train)} train"
        )
    return set(random.Random(f"{policy.seed}:{department}:evaluation").sample(train, count))


def draw(
    policy: SplitPolicy, catalogues: Mapping[str, tuple[TaskInfo, ...]]
) -> SplitLock | Problems:
    # An evaluation count for a department with no catalogue draws nothing (B104.4: the
    # policy may hold counts for departments a draw leaves out).
    problems = [
        _problem("unknown_department", d, "test count for a department with no catalogue")
        for d in sorted(policy.test_counts)
        if d not in catalogues
    ]
    departments: dict[str, DepartmentSplit] = {}
    for department in sorted(catalogues):
        drawn = _draw_department(department, catalogues[department], policy)
        if isinstance(drawn, Problem):
            problems.append(drawn)
        else:
            departments[department] = drawn
    if problems:
        return tuple(problems)
    return SplitLock(version=0, policy=policy_digest(policy), departments=departments)


def check_lock(
    lock: SplitLock, policy: SplitPolicy, catalogues: Mapping[str, tuple[TaskInfo, ...]]
) -> Problems:
    redrawn = draw(policy, catalogues)
    if isinstance(redrawn, tuple):
        return redrawn
    problems: list[Problem] = []
    if lock.policy != redrawn.policy:
        problems.append(
            Problem(code="policy_changed", message="the split policy changed since the lock")
        )
    for department in sorted(lock.departments.keys() | redrawn.departments.keys()):
        locked = lock.departments.get(department)
        fresh = redrawn.departments.get(department)
        if locked is None or fresh is None:
            problems.append(
                _problem("department_set", department, "not in both lock and workspace")
            )
        elif locked.catalogue != fresh.catalogue:
            problems.append(_problem("catalogue_changed", department, "catalogue changed"))
        elif locked != fresh:
            problems.append(_problem("lock_edited", department, "lock differs from the draw"))
    return tuple(problems)


def split_of(lock: SplitLock, department: str, task_id: str) -> Split | None:
    entry = lock.departments.get(department)
    if entry is None:
        return None
    if task_id in entry.train:
        return "train"
    if task_id in entry.validation:
        return "validation"
    if task_id in entry.evaluation:
        return "evaluation"
    if sealed_digest(department, task_id) in entry.test:
        return "test"
    return None


def open_tasks(
    lock: SplitLock, department: str, split: Literal["train", "validation"]
) -> tuple[str, ...]:
    entry = lock.departments.get(department)
    if entry is None:
        return ()
    return entry.train if split == "train" else entry.validation
