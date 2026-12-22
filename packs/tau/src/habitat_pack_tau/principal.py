# τ's records are untyped JSON and its package ships no stubs (as in pack.py).
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""One principal across companies (design note 117, part 1). Pure, over τ's JSON records.

A synthetic principal takes the place of a task's acting user: in the domain's database (the
user's record and key, every record naming the user id, copies of the user's address,
passengers who are the user), in the gold's arguments and in the texts, by recognised
patterns only. Whatever still names the acting user afterwards refuses the task: precision
over coverage. The τ-side check that the renaming commutes with replay lives in
`principal_replay`.
"""

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Final

FIRST: Final = (
    "Avery",
    "Noor",
    "Tobias",
    "Ilse",
    "Mateo",
    "Saanvi",
    "Jonah",
    "Freya",
    "Kofi",
    "Liesel",
)
LAST: Final = ("Verbeek", "Okafor", "Lindqvist", "Moreau", "Haddad", "Novak", "Castell", "Brandt")
STREETS: Final = ("Elm Court", "Harbour Lane", "Kestrel Way", "Mill Road", "Juniper Street")
CITIES: Final = (
    ("Portland", "OR", "97205"), ("Madison", "WI", "53703"), ("Raleigh", "NC", "27601"),
    ("Tucson", "AZ", "85701"), ("Boise", "ID", "83702"),
)  # fmt: skip
TEXT_FIELDS: Final = ("task_instructions", "reason_for_call", "known_info", "unknown_info")
ADDRESS_FIELDS: Final = ("address1", "address2", "city", "state", "country", "zip")

Record = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Principal:
    first_name: str
    last_name: str
    email: str
    address: Mapping[str, str]

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


def _pick(seed: int, index: int, what: str, size: int) -> int:
    digest = sha256(f"{seed}/{index}/{what}".encode()).hexdigest()
    return int(digest[:12], 16) % size


def principal_at(seed: int, index: int) -> Principal:
    first = FIRST[_pick(seed, index, "first", len(FIRST))]
    last = LAST[_pick(seed, index, "last", len(LAST))]
    street = STREETS[_pick(seed, index, "street", len(STREETS))]
    city, state, zip_code = CITIES[_pick(seed, index, "city", len(CITIES))]
    number = 100 + _pick(seed, index, "number", 900)
    return Principal(
        first_name=first,
        last_name=last,
        email=f"{first.lower()}.{last.lower()}{number}@example.com",
        address={
            "address1": f"{number} {street}",
            "address2": "",
            "city": city,
            "country": "USA",
            "state": state,
            "zip": zip_code,
        },
    )


def collides(principal: Principal, users: Mapping[str, Record]) -> bool:
    """Whether a user already has the principal's name with zip, or its email (B117.1)."""
    for user in users.values():
        name = user.get("name") or {}
        same_name = (name.get("first_name"), name.get("last_name")) == (
            principal.first_name,
            principal.last_name,
        )
        zip_code = (user.get("address") or {}).get("zip")
        if same_name and zip_code == principal.address["zip"]:
            return True
        if user.get("email") == principal.email:
            return True
    return False


def draw_principal(
    seed: int, users: Mapping[str, Record], *, first: Principal | None = None
) -> tuple[Principal, int]:
    """The first draw (index 0, 1, ...) that collides with no user; `first` replaces draw 0
    (a forced first draw, for the deny case). Returns the principal and the draws refused."""
    for index in range(1000):
        candidate = first if index == 0 and first is not None else principal_at(seed, index)
        if not collides(candidate, users):
            return candidate, index
    raise ValueError("no principal draw avoids every user")


# --- The acting user --------------------------------------------------------------------------


def _gold(task: Record) -> list[Record]:
    criteria = task.get("evaluation_criteria") or {}
    return list(criteria.get("actions") or [])


def acting_user(db: Record, task: Record) -> str | None:
    """The user a task's gold acts for: a `user_id` argument, a name-and-zip or email lookup,
    or the owner of an order or reservation it acts on; else a user id its instructions
    state. None when none is found or two are."""
    users: dict[str, Record] = db["users"]
    found: set[str] = set()
    for action in _gold(task):
        args = action.get("arguments") or {}
        if isinstance(args.get("user_id"), str):
            found.add(args["user_id"])
        if action.get("name") == "find_user_id_by_name_zip":
            for uid, user in users.items():
                name = user.get("name") or {}
                if (
                    name.get("first_name") == args.get("first_name")
                    and name.get("last_name") == args.get("last_name")
                    and (user.get("address") or {}).get("zip") == args.get("zip")
                ):
                    found.add(uid)
        if action.get("name") == "find_user_id_by_email":
            found.update(uid for uid, u in users.items() if u.get("email") == args.get("email"))
        # A write on an order or a reservation acts for its owner.
        for key, table in (("order_id", "orders"), ("reservation_id", "reservations")):
            record = (
                (db.get(table) or {}).get(args.get(key)) if isinstance(args.get(key), str) else None
            )
            if isinstance(record, dict) and isinstance(record.get("user_id"), str):
                found.add(record["user_id"])
    if not found:
        # Airline's gold often acts on a reservation only; its instructions state the user id.
        texts = " ".join(t for _, t in _texts(task))
        found = {uid for uid in re.findall(r"\b[a-z]+_[a-z]+_\d+\b", texts) if uid in users}
    found &= set(users)
    return next(iter(found)) if len(found) == 1 else None


# --- The renaming ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Identity:
    user_id: str
    first_name: str
    last_name: str
    email: str
    address: Mapping[str, Any]
    dob: str | None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


def identity_of(db: Record, user_id: str) -> Identity:
    user = db["users"][user_id]
    return Identity(
        user_id=user_id, first_name=user["name"]["first_name"],
        last_name=user["name"]["last_name"], email=user["email"],
        address=dict(user["address"]), dob=user.get("dob"),
    )  # fmt: skip


def principal_id(principal: Principal, old: str) -> str:
    digits = old.rsplit("_", 1)[-1]
    return f"{principal.first_name.lower()}_{principal.last_name.lower()}_{digits}"


def _is_person(value: Any, who: Identity) -> bool:
    return (
        isinstance(value, dict)
        and value.get("first_name") == who.first_name
        and value.get("last_name") == who.last_name
        and (who.dob is None or value.get("dob") in (None, who.dob))
    )


def _swap(value: Any, who: Identity, principal: Principal, new_id: str) -> Any:
    """Every value naming the acting user, renamed; everything else as it was."""
    if isinstance(value, str):
        if value == who.user_id:
            return new_id
        if value == who.email:
            return principal.email
        return value
    if isinstance(value, list):
        return [_swap(v, who, principal, new_id) for v in value]
    if not isinstance(value, dict):
        return value
    if dict(value) == dict(who.address):
        return {**principal.address}
    out = {k: _swap(v, who, principal, new_id) for k, v in value.items()}
    # An address passed as separate fields (`modify_user_address`): renamed as a group.
    fields = [k for k in ADDRESS_FIELDS if k in value]
    if len(fields) >= 4 and all(value[k] == who.address.get(k) for k in fields):
        out.update({k: principal.address[k] for k in fields})
    if _is_person(value, who):
        out["first_name"], out["last_name"] = principal.first_name, principal.last_name
        if "zip" in value and value["zip"] == who.address.get("zip"):
            out["zip"] = principal.address["zip"]
    return out


def rename_db(db: Record, user_id: str, principal: Principal) -> tuple[Record, str]:
    """B117.3: the database with the acting user renamed to the principal, and the new id."""
    who = identity_of(db, user_id)
    new_id = principal_id(principal, user_id)
    out = copy.deepcopy(db)
    users = out["users"]
    # Only what still is the acting user's: an episode may have changed the address.
    user = _swap(users.pop(user_id), who, principal, new_id)
    user["user_id"] = new_id
    users[new_id] = user
    for table, records in out.items():
        if table == "users" or not isinstance(records, dict):
            continue
        out[table] = {k: _swap(v, who, principal, new_id) for k, v in records.items()}
    return out, new_id


def _where(text: str, who: Identity, principal: Principal) -> str:
    """B117.7: the acting user's city (and state) where they lead up to its zip, in any of
    τ's phrasings ("you live in Denver, 80280", "living in Seattle, WA, 98101"), then the
    zip wherever it stands as a word: the principal's. A city named elsewhere, a flight's
    destination, is left alone."""
    zip_code = str(who.address.get("zip") or "")
    if not zip_code or not re.search(rf"\b{re.escape(zip_code)}\b", text):
        return text
    city, state = str(who.address.get("city") or ""), str(who.address.get("state") or "")
    if city:
        lead = re.compile(
            rf"\b{re.escape(city)}\b(?P<mid>[^.\n]{{0,30}}?)\b{re.escape(zip_code)}\b"
        )

        def moved(found: re.Match[str]) -> str:
            mid = found.group("mid")
            if state:
                mid = re.sub(rf"\b{re.escape(state)}\b", principal.address["state"], mid)
            return f"{principal.address['city']}{mid}{principal.address['zip']}"

        text = lead.sub(moved, text)
    return re.sub(rf"\b{re.escape(zip_code)}\b", principal.address["zip"], text)


def _text(text: str, who: Identity, principal: Principal, new_id: str) -> str:
    replaced = text.replace(who.user_id, new_id).replace(who.email, principal.email)
    replaced = replaced.replace(who.full_name, principal.full_name)
    replaced = _where(replaced, who, principal)
    address1 = who.address.get("address1")
    if address1:
        replaced = replaced.replace(str(address1), principal.address["address1"])
    return replaced


def _texts(task: Record) -> list[tuple[tuple[Any, ...], str]]:
    """Every free text of a task: instruction fields, assertions, communicated info."""
    found: list[tuple[tuple[Any, ...], str]] = []
    instructions = (task.get("user_scenario") or {}).get("instructions")
    if isinstance(instructions, str):
        found.append((("user_scenario", "instructions"), instructions))
    elif isinstance(instructions, dict):
        for name in TEXT_FIELDS:
            if isinstance(instructions.get(name), str):
                found.append((("user_scenario", "instructions", name), instructions[name]))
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


def leftovers(task: Record, who: Identity) -> list[str]:
    """B117.2: what still names the acting user: its id, email, full name or first name."""
    blob = json.dumps(
        {"texts": [t for _, t in _texts(task)], "gold": _gold(task)}, ensure_ascii=False
    )
    found = [s for s in (who.user_id, who.email, who.full_name) if s in blob]
    if re.search(rf"\b{re.escape(who.first_name)}\b", blob):
        found.append(who.first_name)
    return found


@dataclass(frozen=True, slots=True)
class Transformed:
    db: Record
    task: Record
    user_id: str


@dataclass(frozen=True, slots=True)
class Refused:
    task_id: str
    reasons: tuple[str, ...]


def spec_digest(domain: str, task_id: str, principal: Principal, seed: int) -> str:
    body = json.dumps(
        {"domain": domain, "task": task_id, "seed": seed,
         "principal": [principal.first_name, principal.last_name, principal.email,
                       dict(principal.address)]},
        sort_keys=True,
    )  # fmt: skip
    return sha256(body.encode()).hexdigest()


def transform_task(
    domain: str, db: Record, task: Record, principal: Principal, seed: int
) -> Transformed | Refused:
    """B117.2 to B117.4, B117.6: the task and the database for the principal, or why not."""
    task_id = str(task.get("id"))
    state = task.get("initial_state") or {}
    if state.get("initialization_data") or state.get("initialization_actions"):
        return Refused(task_id, ("initial state data is renamed in part 2",))
    user_id = acting_user(db, task)
    if user_id is None:
        return Refused(task_id, ("no single acting user in the gold",))
    who = identity_of(db, user_id)
    renamed_db, new_id = rename_db(db, user_id, principal)
    out = copy.deepcopy(task)
    criteria = out.get("evaluation_criteria") or {}
    for action in criteria.get("actions") or []:
        action["arguments"] = _swap(action.get("arguments") or {}, who, principal, new_id)
    for path, text in _texts(out):
        _set(out, path, _text(text, who, principal, new_id))
    left = leftovers(out, who)
    if left:
        return Refused(task_id, tuple(f"still names {item!r}" for item in left))
    out["id"] = f"{task_id}~p{spec_digest(domain, task_id, principal, seed)[:8]}"
    return Transformed(db=renamed_db, task=out, user_id=new_id)
