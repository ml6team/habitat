# τ's records are untyped JSON and its package ships no stubs (as in principal.py).
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""One principal at the bank (design note 117, part 2, banking). Pure, over τ's JSON records.

The bank keeps people as flat records: a name and an address in one string each, a user id
that its account ids embed (`cc_890389b165_silver`), its own phone number and date of birth.
So the renaming keeps the user id, the phone and the date of birth, and renames the name, the
email and the address, wherever a value equals them exactly: in the database, in gold's
arguments (a discoverable tool's arguments are a JSON string, parsed before and written after),
and in the texts, where the first name alone is renamed too. Whatever still names the acting
user afterwards refuses the task, as in part 1; the τ-side commutation check is
`principal_replay`'s.
"""

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from habitat_pack_tau.principal import Principal, Refused, Transformed, spec_digest

Record = dict[str, Any]
DOMAIN: Final = "banking_knowledge"


@dataclass(frozen=True, slots=True)
class BankIdentity:
    user_id: str
    name: str
    email: str
    address: str

    @property
    def first_name(self) -> str:
        return self.name.split(" ", 1)[0]


def flat_address(principal: Principal) -> str:
    a = principal.address
    return f"{a['address1']}, {a['city']}, {a['state']} {a['zip']}"


def _gold(task: Record) -> list[Record]:
    return list(((task.get("evaluation_criteria") or {}).get("actions")) or [])


def _arguments(action: Record) -> list[Mapping[str, Any]]:
    """An action's arguments, and a discoverable tool's JSON-string arguments parsed."""
    args = action.get("arguments") or {}
    found: list[Mapping[str, Any]] = [args]
    inner = args.get("arguments")
    if isinstance(inner, str):
        try:
            parsed = json.loads(inner)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            found.append(parsed)
    return found


def users_of(db: Record) -> Mapping[str, Record]:
    """The bank's users: its tables hold their rows under `data`."""
    table = db["users"]
    return table["data"] if isinstance(table, dict) and "data" in table else table


def acting_user(db: Record, task: Record) -> str | None:
    """The bank user a task's gold acts for: a `user_id` among its (parsed) arguments; none
    when there is none or two."""
    users = users_of(db)
    found = {
        str(args["user_id"])
        for action in _gold(task)
        for args in _arguments(action)
        if isinstance(args.get("user_id"), str)
    }
    found &= set(users)
    return next(iter(found)) if len(found) == 1 else None


def identity_of(db: Record, user_id: str) -> BankIdentity:
    user = users_of(db)[user_id]
    return BankIdentity(user_id=user_id, name=user["name"], email=user["email"],
                        address=user["address"])  # fmt: skip


def collides(principal: Principal, users: Mapping[str, Record]) -> bool:
    return any(
        u.get("name") == principal.full_name or u.get("email") == principal.email
        for u in users.values()
    )


def _swap(value: Any, who: BankIdentity, principal: Principal) -> Any:
    """Every value equal to the acting user's name, email or address, renamed."""
    if isinstance(value, str):
        return {who.name: principal.full_name, who.email: principal.email,
                who.address: flat_address(principal)}.get(value, value)  # fmt: skip
    if isinstance(value, list):
        return [_swap(v, who, principal) for v in value]
    if isinstance(value, dict):
        return {k: _swap(v, who, principal) for k, v in value.items()}
    return value


def rename_db(db: Record, user_id: str, principal: Principal) -> tuple[Record, str]:
    """B117.3 at the bank: the acting user's name, email and address renamed wherever they
    appear exactly; the user id kept, since account ids embed it."""
    who = identity_of(db, user_id)
    return _swap(copy.deepcopy(db), who, principal), user_id


def _text(text: str, who: BankIdentity, principal: Principal) -> str:
    out = text.replace(who.name, principal.full_name).replace(who.email, principal.email)
    out = out.replace(who.address, flat_address(principal))
    return re.sub(rf"\b{re.escape(who.first_name)}\b", principal.first_name, out)


def _rename_action(action: Record, who: BankIdentity, principal: Principal) -> Record:
    out = copy.deepcopy(action)
    args = _swap(out.get("arguments") or {}, who, principal)
    inner = args.get("arguments")
    if isinstance(inner, str):
        try:
            parsed = json.loads(inner)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            args["arguments"] = json.dumps(_swap(parsed, who, principal))
    out["arguments"] = args
    return out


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


def leftovers(task: Record, who: BankIdentity) -> list[str]:
    """B117.2 at the bank: what still names the acting user (its name, email, first name)."""
    blob = json.dumps({"texts": [t for _, t in _texts(task)], "gold": _gold(task)},
                      ensure_ascii=False)  # fmt: skip
    found = [s for s in (who.email, who.name) if s in blob]
    if re.search(rf"\b{re.escape(who.first_name)}\b", blob):
        found.append(who.first_name)
    return found


def transform_task(
    db: Record, task: Record, principal: Principal, seed: int
) -> Transformed | Refused:
    """B117.2 to B117.4, B117.6 at the bank: the task and database for the principal, or why
    not."""
    task_id = str(task.get("id"))
    state = task.get("initial_state") or {}
    data = state.get("initialization_data") or {}
    if any(data.values()) or state.get("initialization_actions"):
        return Refused(task_id, ("initial state data is renamed in a later part",))
    user_id = acting_user(db, task)
    if user_id is None:
        return Refused(task_id, ("no single acting user in the gold",))
    users = {k: v for k, v in users_of(db).items() if k != user_id}
    if collides(principal, users):
        return Refused(task_id, ("the principal collides with another bank user",))
    who = identity_of(db, user_id)
    renamed_db, _ = rename_db(db, user_id, principal)
    out = copy.deepcopy(task)
    criteria = out.get("evaluation_criteria") or {}
    criteria["actions"] = [_rename_action(a, who, principal) for a in criteria.get("actions") or []]
    for path, text in _texts(out):
        _set(out, path, _text(text, who, principal))
    left = leftovers(out, who)
    if left:
        return Refused(task_id, tuple(f"still names {item!r}" for item in left))
    out["id"] = f"{task_id}~p{spec_digest(DOMAIN, task_id, principal, seed)[:8]}"
    return Transformed(db=renamed_db, task=out, user_id=user_id)
