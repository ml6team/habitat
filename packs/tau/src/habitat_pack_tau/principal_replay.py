# τ's records are untyped JSON and its package ships no stubs (as in pack.py).
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""The τ-side check of a principal's renaming (design note 117 §2): gold replays without an
error on the renamed database, and replay commutes with the renaming, replay(T(db), T(gold))
and T(replay(db, gold)) having equal digests."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any, Final

from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment

from habitat_pack_tau import load, principal_bank, principal_telecom
from habitat_pack_tau.principal import (
    Principal,
    Refused,
    Transformed,
    acting_user,
    rename_db,
    transform_task,
)

# Part 1 renames retail's and airline's users (note 117 §1); part 2 the bank's.
MODELS: Final = {
    "retail": ("tau2.domains.retail.data_model", "RetailDB", "tau2.domains.retail.environment"),
    "airline": ("tau2.domains.airline.data_model", "FlightDB", "tau2.domains.airline.environment"),
    "banking_knowledge": (
        "tau2.domains.banking_knowledge.data_model",
        "TransactionalDB",
        "tau2.domains.banking_knowledge.environment",
    ),
    "telecom": ("tau2.domains.telecom.data_model", "TelecomDB", "tau2.domains.telecom.environment"),
}


DB_PATHS: Final = {
    "retail": ("tau2.domains.retail.utils", "RETAIL_DB_PATH"),
    "airline": ("tau2.domains.airline.utils", "AIRLINE_DB_PATH"),
    "banking_knowledge": ("tau2.domains.banking_knowledge.utils", "KNOWLEDGE_DB_PATH"),
    "telecom": ("tau2.domains.telecom.utils", "TELECOM_DB_PATH"),
}


def raw_db(domain: str) -> dict[str, Any]:
    """The domain's database as τ ships it (its data directory, `TAU2_DATA_DIR`)."""
    module, name = DB_PATHS[domain]
    path = Path(getattr(import_module(module), name))
    if path.suffix == ".toml":
        # The telco's database is TOML: read through τ's own model, as its loader reads it.
        model_module, model_name, _ = MODELS[domain]
        model = getattr(import_module(model_module), model_name).load(str(path))
        loaded: dict[str, Any] = model.model_dump(mode="json")
        return loaded
    found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return found


def environment_on(domain: str, db: dict[str, Any], task: Task | None = None) -> Environment:
    """A τ environment of `domain` on the database `db` (a renamed one, note 117), built with
    the task's options as τ's loader builds it (the bank's retrieval and read-log allowlist)."""
    module, name, environment = MODELS[domain]
    model = getattr(import_module(module), name).model_validate(db)
    options = load.env_kwargs(domain, task) if task is not None else {}
    found: Environment = import_module(environment).get_environment(db=model, **options)
    return found


def transform(domain: str, db: dict[str, Any], task: dict[str, Any], principal: Principal,
              seed: int) -> Transformed | Refused:  # fmt: skip
    """The domain's renaming: part 1's for retail and airline, part 2's for the bank."""
    if domain == principal_bank.DOMAIN:
        return principal_bank.transform_task(db, task, principal, seed)
    if domain == principal_telecom.DOMAIN:
        return principal_telecom.transform_task(db, task, principal, seed)
    return transform_task(domain, db, task, principal, seed)


def _acting(domain: str, db: dict[str, Any], task: dict[str, Any]) -> str | None:
    if domain == principal_bank.DOMAIN:
        return principal_bank.acting_user(db, task)
    if domain == principal_telecom.DOMAIN:
        return principal_telecom.acting_user(db, task)
    return acting_user(db, task)


def _rename(domain: str, db: dict[str, Any], user_id: str, principal: Principal) -> dict[str, Any]:
    if domain == principal_bank.DOMAIN:
        return principal_bank.rename_db(db, user_id, principal)[0]
    if domain == principal_telecom.DOMAIN:
        return principal_telecom.rename_db(db, user_id, principal)[0]
    return rename_db(db, user_id, principal)[0]


def _replay(domain: str, db: dict[str, Any], task: Task) -> tuple[Environment, list[str]]:
    env = load.initialise(environment_on(domain, db, task), task, load.initial_history(task))
    messages = load.execute_live(env, load.gold_calls(task))
    errors = [str(getattr(m, "content", ""))[:120] for m in messages if getattr(m, "error", False)]
    return env, errors


def principal_set_principal() -> Principal:
    """The principal set's own principal (the bank's records do not hold its structured name)."""
    from habitat_pack_tau.principal_set import shared_principal

    return shared_principal()


@dataclass(frozen=True, slots=True)
class Checked:
    task_id: str
    errors: tuple[str, ...]
    commutes: bool


def check(domain: str, db: dict[str, Any], task: Task, transformed: Transformed) -> Checked:
    """B117.5: gold replays without an error after the renaming, and commutes with it."""
    renamed = Task.model_validate(transformed.task)
    after, errors_after = _replay(domain, transformed.db, renamed)
    before, errors_before = _replay(domain, db, task)
    # Only the errors the renaming brings: some τ gold already errs (an id that is no product).
    errors = [e for e in errors_after if e not in errors_before]
    original = _acting(domain, db, task.model_dump(mode="json"))
    assert original is not None
    final: dict[str, Any] = before.tools.db.model_dump(mode="json")  # type: ignore[union-attr]
    principal_side = _rename(domain, final, original, _principal_of(domain, transformed))
    expected = environment_on(domain, principal_side, task).get_db_hash()
    return Checked(
        task_id=renamed.id, errors=tuple(errors), commutes=after.get_db_hash() == expected
    )


def _principal_of(domain: str, transformed: Transformed) -> Principal:
    if domain in (principal_bank.DOMAIN, principal_telecom.DOMAIN):
        return principal_set_principal()
    user = transformed.db["users"][transformed.user_id]
    return Principal(
        first_name=user["name"]["first_name"], last_name=user["name"]["last_name"],
        email=user["email"], address=dict(user["address"]),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class DomainReport:
    """The tasks that pass (`checked`, each replaying cleanly and commuting) and the refused
    ones with their reasons, the check's failures among them (note 117 §2)."""

    domain: str
    tasks: int
    transformable: int
    checked: tuple[Checked, ...]
    refused: tuple[Refused, ...]


def check_domain(
    domain: str, principal: Principal, seed: int, limit: int | None = None
) -> DomainReport:
    db = raw_db(domain)
    tasks: Sequence[Task] = load.load_tasks(domain)[:limit] if limit else load.load_tasks(domain)
    checked: list[Checked] = []
    refused: list[Refused] = []
    for task in tasks:
        found = transform(domain, db, task.model_dump(mode="json"), principal, seed)
        if isinstance(found, Refused):
            refused.append(found)
            continue
        result = check(domain, db, task, found)
        if result.errors or not result.commutes:
            why = (
                "the renaming does not commute with replay"
                if not result.commutes
                else ("gold errs after the renaming: " + "; ".join(result.errors))
            )
            refused.append(Refused(task.id, (why,)))
            continue
        checked.append(result)
    return DomainReport(
        domain=domain, tasks=len(tasks), transformable=len(checked), checked=tuple(checked),
        refused=tuple(refused),
    )  # fmt: skip
