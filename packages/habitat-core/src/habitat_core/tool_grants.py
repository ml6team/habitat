"""Which agent-side tools a department's badge grants, locked by a person (design note 076).

The lock lives in the constitution as `tools.lock.json`. The grader writes it from the
packs (`tools lock`); a person reviews the diff and commits it; the gateway renderer names
exactly these tools in each department's rule. A tool a pack adds is granted to nobody
until a person re-locks.
"""

from collections.abc import Iterable, Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .problems import Problem, Problems

TOOL_LOCK_FILE = "tools.lock.json"
# Tool names reach the gateway's CEL rules as string literals, so the lock admits only
# names that need no escaping.
ToolName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


class ToolLock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[0]
    departments: dict[str, tuple[ToolName, ...]]


def lock_tools(offered: Mapping[str, Iterable[str]]) -> ToolLock:
    """The lock for what the packs offer: every department's tools, deduplicated and sorted."""
    return ToolLock(
        version=0,
        departments={d: tuple(sorted(set(tools))) for d, tools in sorted(offered.items())},
    )


def lock_problems(lock: ToolLock, departments: Iterable[str]) -> Problems:
    """A department the lock leaves out, or one it names that the workspace does not have.
    A department that grants nothing is written as an empty list, never left out."""
    declared = set(departments)
    locked = set(lock.departments)
    missing = (
        Problem(
            code="tool_lock",
            message=f"the tool lock does not name department {d!r}: run `habitat tools lock`",
            file=TOOL_LOCK_FILE,
        )
        for d in sorted(declared - locked)
    )
    unknown = (
        Problem(
            code="tool_lock",
            message=f"the tool lock names department {d!r}, which the workspace does not have",
            file=TOOL_LOCK_FILE,
        )
        for d in sorted(locked - declared)
    )
    return (*missing, *unknown)
