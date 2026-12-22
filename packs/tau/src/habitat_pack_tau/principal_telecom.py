# τ's records are untyped JSON and its package ships no stubs (as in principal.py).
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""One principal at the telco (design note 117, part 2, telecom). Pure, over τ's JSON records.

Every telecom task is the same customer, set on the phone by an initialisation action
(`set_user_info` with a name and a phone number) and kept as a customer record (full name,
email, phone number, date of birth, customer id). The renaming changes the name and the email
wherever a value equals them exactly (the record, the initialisation action, gold), and the
name in the texts; it keeps the phone number, the date of birth and every id, which the
telco's other records and the phone's state key on. Whatever still names the customer
afterwards refuses the task; the commutation check is `principal_replay`'s.
"""

import copy
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from habitat_pack_tau.principal import Principal, Refused, Transformed, spec_digest

Record = dict[str, Any]
DOMAIN: Final = "telecom"


@dataclass(frozen=True, slots=True)
class Customer:
    customer_id: str
    name: str
    email: str

    @property
    def first_name(self) -> str:
        return self.name.split(" ", 1)[0]


def customers_of(db: Record) -> Sequence[Record]:
    found = db.get("customers") or []
    return list(found.values()) if isinstance(found, Mapping) else list(found)


def _set_user_name(task: Record) -> str | None:
    state = task.get("initial_state") or {}
    for action in state.get("initialization_actions") or []:
        if action.get("func_name") == "set_user_info":
            name = (action.get("arguments") or {}).get("name")
            return name if isinstance(name, str) else None
    return None


def acting_user(db: Record, task: Record) -> str | None:
    """The customer a task is about: the one whose full name the phone is set up with."""
    name = _set_user_name(task)
    found = [c for c in customers_of(db) if name is not None and c.get("full_name") == name]
    return str(found[0]["customer_id"]) if len(found) == 1 else None


def identity_of(db: Record, customer_id: str) -> Customer:
    record = next(c for c in customers_of(db) if c.get("customer_id") == customer_id)
    return Customer(customer_id=customer_id, name=record["full_name"], email=record["email"])


def _swap(value: Any, who: Customer, principal: Principal) -> Any:
    if isinstance(value, str):
        return {who.name: principal.full_name, who.email: principal.email}.get(value, value)
    if isinstance(value, list):
        return [_swap(v, who, principal) for v in value]
    if isinstance(value, dict):
        return {k: _swap(v, who, principal) for k, v in value.items()}
    return value


def rename_db(db: Record, customer_id: str, principal: Principal) -> tuple[Record, str]:
    """B117.3 at the telco: the customer's name and email renamed wherever they appear exactly;
    ids, the phone number and the date of birth kept."""
    return _swap(copy.deepcopy(db), identity_of(db, customer_id), principal), customer_id


def _text(text: str, who: Customer, principal: Principal) -> str:
    out = text.replace(who.name, principal.full_name).replace(who.email, principal.email)
    return re.sub(rf"\b{re.escape(who.first_name)}\b", principal.first_name, out)


def _texts(task: Record) -> list[tuple[tuple[Any, ...], str]]:
    found: list[tuple[tuple[Any, ...], str]] = []
    instructions = (task.get("user_scenario") or {}).get("instructions")
    if isinstance(instructions, str):
        found.append((("user_scenario", "instructions"), instructions))
    elif isinstance(instructions, dict):
        for name, value in instructions.items():
            if isinstance(value, str):
                found.append((("user_scenario", "instructions", name), value))
    criteria = task.get("evaluation_criteria") or {}
    for field in ("nl_assertions", "communicate_info"):
        for index, item in enumerate(criteria.get(field) or []):
            if isinstance(item, str):
                found.append((("evaluation_criteria", field, index), item))
    return found


def _set(task: Record, path: tuple[Any, ...], value: str) -> None:
    node: Any = task
    for part in path[:-1]:
        node = node[part]
    node[path[-1]] = value


def leftovers(task: Record, who: Customer) -> list[str]:
    blob = json.dumps(
        {"texts": [t for _, t in _texts(task)],
         "gold": (task.get("evaluation_criteria") or {}).get("actions"),
         "init": (task.get("initial_state") or {}).get("initialization_actions")},
        ensure_ascii=False,
    )  # fmt: skip
    found = [s for s in (who.email, who.name) if s in blob]
    if re.search(rf"\b{re.escape(who.first_name)}\b", blob):
        found.append(who.first_name)
    return found


def transform_task(
    db: Record, task: Record, principal: Principal, seed: int
) -> Transformed | Refused:
    """B117.2 to B117.4, B117.6 at the telco."""
    task_id = str(task.get("id"))
    customer_id = acting_user(db, task)
    if customer_id is None:
        return Refused(task_id, ("no single customer the phone is set up for",))
    if any(c.get("full_name") == principal.full_name or c.get("email") == principal.email
           for c in customers_of(db) if c.get("customer_id") != customer_id):  # fmt: skip
        return Refused(task_id, ("the principal collides with another telco customer",))
    who = identity_of(db, customer_id)
    renamed_db, _ = rename_db(db, customer_id, principal)
    out = copy.deepcopy(task)
    state = out.get("initial_state") or {}
    if state.get("initialization_actions"):
        state["initialization_actions"] = _swap(state["initialization_actions"], who, principal)
    criteria = out.get("evaluation_criteria") or {}
    if criteria.get("actions"):
        criteria["actions"] = _swap(criteria["actions"], who, principal)
    for path, text in _texts(out):
        _set(out, path, _text(text, who, principal))
    left = leftovers(out, who)
    if left:
        return Refused(task_id, tuple(f"still names {item!r}" for item in left))
    out["id"] = f"{task_id}~p{spec_digest(DOMAIN, task_id, principal, seed)[:8]}"
    return Transformed(db=renamed_db, task=out, user_id=customer_id)
