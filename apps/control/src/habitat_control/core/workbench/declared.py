"""What a workspace declares that the read contracts show (design note 150 §6 and §9). Pure.

A tool's title and kind come from the workspace's verification policy and nowhere else (note
147, check 5): without a policy a title, a kind and whether a call can be undone are unknown,
never guessed. Whom an agent asks above which limit comes from the controls of the
workspace's organisation document; a workspace that declares none shows none.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from habitat_core.organisation import Organisation, Role
from habitat_core.verification_types import ToolPolicy, VerificationPolicy

from habitat_control.core.workbench.types import (
    Asks,
    DepartmentTools,
    ToolKind,
    ToolRow,
    ToolsView,
)

# The unit of a control's limit: the organisation document states it in euros (`above_eur`).
LIMIT_UNIT = "EUR"


@dataclass(frozen=True)
class Declared:
    """The workspace as the projections read it; empty in a bare replay."""

    policy: VerificationPolicy | None = None
    # Per agent, the controls its role's actions fall under.
    asks: Mapping[str, tuple[Asks, ...]] = field(default_factory=dict[str, tuple[Asks, ...]])
    # A process's title by its id (the workspace's scenarios and processes).
    processes: Mapping[str, str] = field(default_factory=dict[str, str])
    # What an agent does at its department, by agent (its role's title in a team).
    roles: Mapping[str, str] = field(default_factory=dict[str, str])
    # An experiment's title by its name, where the workspace's spec gives one.
    experiments: Mapping[str, str] = field(default_factory=dict[str, str])
    # A model option's label by its id.
    options: Mapping[str, str] = field(default_factory=dict[str, str])

    def tool(self, department: str, tool: str | None) -> ToolPolicy | None:
        if self.policy is None or tool is None:
            return None
        found = self.policy.departments.get(department)
        return found.tools.get(tool) if found is not None else None

    def title(self, department: str, tool: str | None) -> str | None:
        found = self.tool(department, tool)
        return found.title if found is not None else None

    def kind(self, department: str, tool: str | None) -> ToolKind | None:
        found = self.tool(department, tool)
        return found.kind if found is not None else None

    def undoable(self, department: str, tool: str | None) -> bool | None:
        """False for an irreversible write, true for other tools the policy names, none when
        it names none (B147.8, B147.24)."""
        found = self.tool(department, tool)
        return None if found is None else found.kind != "irreversible_write"


def _performs(role: Role, action: str) -> bool:
    return not role.person and (role.tools == "all" or action in role.tools)


def asks_of(document: Organisation | None) -> dict[str, tuple[Asks, ...]]:
    """Per agent, whom it asks above which limit: the controls of its unit whose actions its
    role may perform (note 150 §9). A person is the role's id, never a name."""
    found: dict[str, tuple[Asks, ...]] = {}
    if document is None:
        return found
    for unit in document.units.values():
        for role in unit.roles.values():
            mine = tuple(
                Asks(
                    role=control.requires,
                    actions=tuple(a for a in control.actions if _performs(role, a)),
                    above=control.above_eur,
                    unit=LIMIT_UNIT if control.above_eur is not None else None,
                )
                for control in unit.controls
                if any(_performs(role, action) for action in control.actions)
            )
            if not mine:
                continue
            for agent in role.agents:
                found[agent] = (*found.get(agent, ()), *mine)
    return found


def tools_view(declared: Declared) -> ToolsView:
    """`/api/tools`: per department, each tool's title and kind; empty without a policy. A
    tool the policy gives no title reads as its own name."""
    if declared.policy is None:
        return ToolsView()
    return ToolsView(
        departments=tuple(
            DepartmentTools(
                department=department,
                tools=tuple(
                    ToolRow(tool=tool, title=found.title or tool, kind=found.kind)
                    for tool, found in held.tools.items()
                ),
            )
            for department, held in declared.policy.departments.items()
        )
    )
