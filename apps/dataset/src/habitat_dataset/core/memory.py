"""The `memory` server's tools and requests, as values (design note 159 §3 and §4, B159.57,
B159.71, B159.86): the memory banks of one environment, read at one address and written at
another.

- The **reading address** offers `read` alone; the **writing address** offers all five tools
  and is given to the tracker only.
- The `lab_agent` bank is the lab agent's: the reading address does not serve it. The **lab
  agent's address** offers `read` alone, for every bank, and is given to the lab agent only.
- An entry is never changed: `remember` adds version 1 and `edit` a new version.
- No tool takes a workspace or an environment, and none runs a query of the caller's: a
  request is checked here, against the tool's own arguments, before the database is reached.
- The sizes are those of `habitat_core.harness_records.MemoryEntry`, which this project may
  not import (it runs against an export alone): an entry's name 120 characters, its content
  4000.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from habitat_dataset.core.filters import Where, where_of
from habitat_dataset.core.measure import LEAST, NAMES
from habitat_dataset.core.query import Refused
from habitat_dataset.core.tools import Schema, Tool

BANKS = ("agent", "precedents", "lab_agent")
# The lab agent's own bank (§3), and the banks every agent reads.
LAB_BANK = "lab_agent"
SHARED_BANKS = tuple(bank for bank in BANKS if bank != LAB_BANK)
ENTRY_MAX = 120
CONTENT_MAX = 4000
# `about` as JSON text; without a cap it would carry what the content's cap keeps out.
ABOUT_MAX = 2000
READ_DEFAULT = 20
READ_MAX = 100
# What a report's scope may name: a place, never a case, a run or an environment.
SCOPE = ("experiment", "experiment_run", "loop", "department", "agent")
PARTITIONS = ("learning", "held_out")
# Who the writing address is given to, and so who its entries are written by.
WRITER = "tracker"
# Who the third address is given to: the lab agent, which reads its own bank there.
LAB = "lab"

_BANK: Schema = {"type": "string", "enum": list(BANKS)}
_SHARED_BANK: Schema = {"type": "string", "enum": list(SHARED_BANKS)}
_ABOUT: Schema = {
    "type": "object",
    "description": "What the entry concerns, as keys and values: the agent, the class, the "
    "strategy.",
}


def _arguments(properties: Mapping[str, Schema], *required: str) -> Schema:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


def _read(bank: Schema) -> Tool:
    return Tool(
        "read",
        "The current entries of a memory bank, newest first: those holding every word of "
        "`search` (all when empty) and, when `about` is given, whose `about` holds its keys and "
        "values. Each comes with its bank, entry, version, about, content, who wrote it, when, "
        "and the record it came from.",
        _arguments(
            {
                "bank": bank,
                "search": {"type": "string", "default": "", "description": "Words to find."},
                "about": _ABOUT,
                "limit": {"type": "integer", "default": READ_DEFAULT, "minimum": 1},
            },
            "bank",
        ),
    )


READ = _read(_BANK)
# `read` as the reading address offers it: the banks every agent reads (B159.86).
READ_SHARED = _read(_SHARED_BANK)
REMEMBER = Tool(
    "remember",
    "Adds an entry to a bank, at version 1. An entry that exists is refused: use edit.",
    _arguments(
        {
            "bank": _BANK,
            "entry": {"type": "string", "description": "The entry's name.", "maxLength": ENTRY_MAX},
            "content": {"type": "string", "maxLength": CONTENT_MAX},
            "about": _ABOUT,
            "from_record": {
                "type": "string",
                "description": "The id of the diagnosis, plan, change set or result it is from.",
            },
        },
        "bank",
        "entry",
        "content",
    ),
)
EDIT = Tool(
    "edit",
    "A new version of an entry with the new text; the record keeps the earlier versions and "
    "read returns the newest. `about` is kept when not given. An entry that does not exist is "
    "refused: use remember.",
    _arguments(
        {
            "bank": _BANK,
            "entry": {"type": "string", "maxLength": ENTRY_MAX},
            "content": {"type": "string", "maxLength": CONTENT_MAX},
            "about": _ABOUT,
        },
        "bank",
        "entry",
        "content",
    ),
)
INDEX = Tool(
    "index",
    "Adds the record's graded episodes not indexed yet to the index of interactions, one row "
    "per message and per tool call. A row's loop is its run's place in its experiment; "
    "`experiment_run` is stamped on the rows of a run that belongs to an experiment. Returns "
    "how many episodes and rows were added, and how many of them are of `loop` when given. "
    "Called again it adds nothing.",
    _arguments({"experiment_run": {"type": "integer"}, "loop": {"type": "integer"}}),
)
REPORT = Tool(
    "report",
    f"The scope's figures ({', '.join(NAMES)}), each with its count of cases, per partition, "
    "computed by the metrics server's measures. The scope is an object with any of "
    f"{', '.join(SCOPE)}. A partition with fewer than {LEAST} cases in the scope has no "
    "figures. Write no figure of your own beside these.",
    _arguments(
        {
            "scope": {
                "type": "object",
                "properties": {
                    name: {"type": "integer" if name in ("experiment_run", "loop") else "string"}
                    for name in SCOPE
                },
                "additionalProperties": False,
            }
        },
        "scope",
    ),
)
READING: tuple[Tool, ...] = (READ_SHARED,)
WRITING: tuple[Tool, ...] = (READ, REMEMBER, EDIT, INDEX, REPORT)
# The lab agent's address: `read` alone, for every bank.
LAB_READING: tuple[Tool, ...] = (READ,)


@dataclass(frozen=True)
class Reading:
    bank: str
    search: str
    about: Mapping[str, Any] | None
    limit: int


@dataclass(frozen=True)
class Entry:
    bank: str
    entry: str
    content: str
    about: Mapping[str, Any]
    from_record: str | None


@dataclass(frozen=True)
class Edit:
    bank: str
    entry: str
    content: str
    about: Mapping[str, Any] | None


@dataclass(frozen=True)
class Indexing:
    experiment_run: int | None
    loop: int | None


def no_tool(tool: str, tools: Sequence[Tool], address: str) -> Refused:
    """B159.57: why a tool an address does not offer is not called there."""
    return Refused(
        f"the {address} address of memory has no tool {tool!r}: its tools are "
        f"{', '.join(t.name for t in tools)}"
    )


def not_served(arguments: Mapping[str, Any], banks: Sequence[str], address: str) -> Refused | None:
    """B159.86: why a bank an address does not serve is not read there; none when the request
    names a bank it serves, or no bank at all (the tool's own check then answers)."""
    bank = arguments.get("bank")
    if not isinstance(bank, str) or bank not in BANKS or bank in banks:
        return None
    return Refused(
        f"the {address} address of memory does not serve the bank {bank}: its banks are "
        f"{', '.join(banks)}"
    )


def _known(tool: Tool, arguments: Mapping[str, Any]) -> Refused | None:
    """No argument but the tool's own: a workspace, an environment or a query is none."""
    allowed = tuple(tool.arguments["properties"])
    for name in arguments:
        if name not in allowed:
            return Refused(
                f"memory.{tool.name} takes no argument {name!r}: its arguments are "
                f"{', '.join(allowed) or 'none'}"
            )
    for name in tool.arguments["required"]:
        if arguments.get(name) in (None, ""):
            return Refused(f"memory.{tool.name} needs {name!r}")
    return None


def _bank(value: object) -> str | Refused:
    if not isinstance(value, str) or value not in BANKS:
        return Refused(f"the bank is one of {', '.join(BANKS)}")
    return value


def _text(name: str, value: object, most: int) -> str | Refused:
    if not isinstance(value, str) or not value.strip():
        return Refused(f"`{name}` is text, and not empty")
    if len(value) > most:
        return Refused(f"`{name}` is at most {most} characters; this one has {len(value)}")
    return value


def _about(value: object) -> Mapping[str, Any] | Refused:
    if not isinstance(value, Mapping):
        return Refused("`about` is an object of keys and values")
    found = {str(k): v for k, v in cast(Mapping[object, Any], value).items()}
    try:
        size = len(json.dumps(found, ensure_ascii=False))
    except (TypeError, ValueError):
        return Refused("`about` holds JSON values only")
    if size > ABOUT_MAX:
        return Refused(f"`about` is at most {ABOUT_MAX} characters as JSON; this one has {size}")
    return found


def _whole(name: str, value: object) -> int | Refused | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return Refused(f"`{name}` is a whole number")
    return value


def reading_of(arguments: Mapping[str, Any]) -> Reading | Refused:
    """B159.71: what `read` is asked for, or why it is refused."""
    bank = _known(READ, arguments) or _bank(arguments.get("bank"))
    if isinstance(bank, Refused):
        return bank
    search = arguments.get("search") or ""
    if not isinstance(search, str):
        return Refused("`search` is text")
    about = None if arguments.get("about") is None else _about(arguments["about"])
    if isinstance(about, Refused):
        return about
    limit = _whole("limit", arguments.get("limit"))
    if isinstance(limit, Refused):
        return limit
    if limit is not None and limit < 1:
        return Refused("`limit` is at least 1")
    return Reading(bank, search, about, min(limit or READ_DEFAULT, READ_MAX))


def entry_of(arguments: Mapping[str, Any]) -> Entry | Refused:
    """B159.71: the entry `remember` is asked to add, or why it is refused."""
    bank = _known(REMEMBER, arguments) or _bank(arguments.get("bank"))
    if isinstance(bank, Refused):
        return bank
    entry = _text("entry", arguments.get("entry"), ENTRY_MAX)
    if isinstance(entry, Refused):
        return entry
    content = _text("content", arguments.get("content"), CONTENT_MAX)
    if isinstance(content, Refused):
        return content
    about = _about(arguments.get("about") or {})
    if isinstance(about, Refused):
        return about
    record = arguments.get("from_record")
    if record is not None and (not isinstance(record, str) or not record):
        return Refused("`from_record` is a record's id")
    return Entry(bank, entry, content, about, record)


def edit_of(arguments: Mapping[str, Any]) -> Edit | Refused:
    """B159.71: the new version `edit` is asked to add, or why it is refused."""
    bank = _known(EDIT, arguments) or _bank(arguments.get("bank"))
    if isinstance(bank, Refused):
        return bank
    entry = _text("entry", arguments.get("entry"), ENTRY_MAX)
    if isinstance(entry, Refused):
        return entry
    content = _text("content", arguments.get("content"), CONTENT_MAX)
    if isinstance(content, Refused):
        return content
    about = None if arguments.get("about") is None else _about(arguments["about"])
    if isinstance(about, Refused):
        return about
    return Edit(bank, entry, content, about)


def indexing_of(arguments: Mapping[str, Any]) -> Indexing | Refused:
    """B159.71: what `index` is asked for, or why it is refused."""
    refused = _known(INDEX, arguments)
    if refused is not None:
        return refused
    experiment_run = _whole("experiment_run", arguments.get("experiment_run"))
    if isinstance(experiment_run, Refused):
        return experiment_run
    loop = _whole("loop", arguments.get("loop"))
    if isinstance(loop, Refused):
        return loop
    return Indexing(experiment_run, loop)


def scope_of(arguments: Mapping[str, Any]) -> Where | Refused:
    """B159.71: a report's scope as the measures' filters, or why it is refused. It names a
    place (an experiment, an experiment run, a loop, a department, an agent) and nothing
    that names one unit of work."""
    refused = _known(REPORT, arguments)
    if refused is not None:
        return refused
    scope = arguments.get("scope")
    if not isinstance(scope, Mapping):
        return Refused(f"`scope` is an object holding any of {', '.join(SCOPE)}")
    given = cast(Mapping[object, Any], scope)
    for name in given:
        if name not in SCOPE:
            return Refused(f"a scope holds {', '.join(SCOPE)}, and no {str(name)!r}")
    return where_of(given)


def indexed(asked: Indexing, added: Sequence[tuple[int | None, int]]) -> dict[str, Any]:
    """What `index` returns, from each added episode's loop and its count of rows."""
    found: dict[str, Any] = {
        "episodes": len(added),
        "rows": sum(rows for _, rows in added),
        "experiment_run": asked.experiment_run,
    }
    if asked.loop is not None:
        of_loop = [rows for loop, rows in added if loop == asked.loop]
        found["loop"] = asked.loop
        found["of_loop"] = {"episodes": len(of_loop), "rows": sum(of_loop)}
    return found


def report_of(
    scope: Where, answers: Mapping[str, Mapping[str, Mapping[str, Any]]]
) -> dict[str, Any]:
    """What `report` returns: per partition, each measure's figures with its count of cases,
    taken from the measures' own answers (`core.measure.answer`, ungrouped) and nothing
    else. A measure whose one group was left out as too small has no figures."""
    figures: dict[str, dict[str, Any]] = {}
    left_out: list[str] = []
    unit = "case"
    for partition, measures in answers.items():
        figures[partition] = {}
        for name, said in measures.items():
            unit = str(said["unit"])
            groups = cast(Sequence[Mapping[str, Any]], said["groups"])
            figures[partition][name] = dict(groups[0]) if groups else None
        if any(found is None for found in figures[partition].values()):
            left_out.append(partition)
    note = f"Counted in {unit}s. The figures are the metrics server's measures."
    if left_out:
        note += (
            f" No figures for {' and '.join(left_out)}: the scope holds fewer than {LEAST} "
            "cases there."
        )
    return {
        "scope": {name: getattr(scope, name) for name in scope.names()},
        "unit": unit,
        **figures,
        "note": note,
    }
