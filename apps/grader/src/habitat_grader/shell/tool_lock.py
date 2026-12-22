"""The workspace's tool lock, from its packs (design note 076)."""

from habitat_core.tool_grants import ToolLock, lock_tools

from habitat_grader.core.tool_lock import offered_tools
from habitat_grader.shell.context import GraderContext


def tool_lock(context: GraderContext) -> ToolLock:
    return lock_tools({d.id: offered_tools(d.environment) for d in context.departments.values()})
