# τ's records are untyped JSON and its package ships no stubs (as in pack.py).
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""Note 117's `principal` task set, served (design note 111 §5).

One principal for the whole set, drawn against retail's and airline's users together, so the
same person can be the customer of both companies in one journey. A transformed task is served
only when note 117's check passes (gold replays cleanly and commutes with the renaming); each
is built on its own renamed database, made again when needed and kept for a few tasks only,
since one renamed retail database is about 7 MB of JSON.
"""

import functools
import threading
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any, Final

from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment

from habitat_pack_tau import load
from habitat_pack_tau.principal import Principal, Refused, draw_principal
from habitat_pack_tau.principal_replay import MODELS, check, environment_on, raw_db, transform

SET: Final = "principal"
SEED: Final = 1
DOMAINS: Final = tuple(MODELS)
MARK: Final = "~p"
KEPT_DATABASES: Final = 4


@functools.cache
def shared_principal(seed: int = SEED) -> Principal:
    """The set's principal: the first draw that collides with no retail or airline user (the
    bank's flat records are checked when its tasks are renamed, note 117 part 2)."""
    users: dict[str, Any] = {}
    for domain in ("retail", "airline"):
        users.update({f"{domain}:{k}": v for k, v in raw_db(domain)["users"].items()})
    found, _ = draw_principal(seed, users)
    return found


def base_id(task_id: str) -> str:
    """The base task a principal task was transformed from."""
    return task_id.split(MARK, 1)[0]


def is_principal(task_id: str) -> bool:
    return MARK in task_id


class PrincipalSet:
    """One domain's `principal` set. Transformations are pure; this keeps their results."""

    def __init__(self, domain: str, base: Mapping[str, Task]) -> None:
        if domain not in DOMAINS:
            raise ValueError(f"{domain} has no principal set (note 117: retail and airline)")
        self.domain = domain
        self._base = base
        self._lock = threading.RLock()
        self._db: dict[str, Any] | None = None
        self._tasks: dict[str, Task | Refused] = {}
        self._dbs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._listed = False

    def _raw(self) -> dict[str, Any]:
        with self._lock:
            if self._db is None:
                self._db = raw_db(self.domain)
            return self._db

    def _transform(self, base: Task) -> tuple[Task | Refused, dict[str, Any] | None]:
        db = self._raw()
        found = transform(self.domain, db, base.model_dump(mode="json"), shared_principal(), SEED)
        if isinstance(found, Refused):
            return found, None
        checked = check(self.domain, db, base, found)
        if checked.errors or not checked.commutes:
            reason = (
                "the renaming does not commute with replay"
                if not checked.commutes
                else ("gold errs after the renaming")
            )
            return Refused(base.id, (reason,)), None
        return Task.model_validate(found.task), found.db

    def _of_base(self, base: Task) -> Task | Refused:
        with self._lock:
            known = next((t for k, t in self._tasks.items() if base_id(k) == base.id), None)
        if known is not None:
            return known
        task, db = self._transform(base)
        key = task.id if isinstance(task, Task) else f"{base.id}{MARK}refused"
        with self._lock:
            self._tasks[key] = task
            if db is not None:
                self._keep(key, db)
        return task

    def _keep(self, task_id: str, db: dict[str, Any]) -> None:
        self._dbs[task_id] = db
        self._dbs.move_to_end(task_id)
        while len(self._dbs) > KEPT_DATABASES:
            self._dbs.popitem(last=False)

    def of_base(self, base: str) -> Task | None:
        """The served task transformed from the base task `base`, or none when refused."""
        found = self._of_base(self._base[base])
        return found if isinstance(found, Task) else None

    def task(self, task_id: str) -> Task | None:
        """A served principal task by its id, or none (refused, or no such base task)."""
        base = self._base.get(base_id(task_id))
        if base is None:
            return None
        found = self._of_base(base)
        return found if isinstance(found, Task) and found.id == task_id else None

    def tasks(self) -> dict[str, Task]:
        """Every served task of the set, transforming and checking each base task once."""
        for base in self._base.values():
            self._of_base(base)
        with self._lock:
            return {k: t for k, t in self._tasks.items() if isinstance(t, Task)}

    def refused(self) -> tuple[Refused, ...]:
        self.tasks()
        with self._lock:
            return tuple(t for t in self._tasks.values() if isinstance(t, Refused))

    def database(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            found = self._dbs.get(task_id)
            if found is not None:
                self._dbs.move_to_end(task_id)
                return found
        base = self._base[base_id(task_id)]
        task, db = self._transform(base)
        if db is None or not isinstance(task, Task) or task.id != task_id:
            raise KeyError(f"{self.domain} serves no principal task {task_id!r}")
        with self._lock:
            self._keep(task_id, db)
        return db

    def environment(self, task: Task) -> Environment:
        """A new τ environment on the task's renamed database (load.new_environment's twin)."""
        return environment_on(self.domain, self.database(task.id), task)


def fresh(env: Environment, task: Task) -> Environment:
    """As `load.fresh_environment`: the task's initial data and history applied."""
    return load.initialise(env, task, load.initial_history(task))
