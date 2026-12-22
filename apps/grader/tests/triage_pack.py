"""The desk pack with processes, and gold that differs per task (design note 044).

Sealed s1 cancels, s2 hands off, s3 only reads; train v1 cancels, v2 reads.
"""

from types import ModuleType

from habitat_core.domain import ToolCall
from habitat_core.triage import Process

from .desk_pack import DeskEnvironment, DeskSuite, module

PROCESSES = (
    Process(label="cancel", description="Cancel the pending order"),
    Process(label="transfer", description="Hand the customer to a person"),
    Process(label="inform", description="Answer a question"),
)
GOLD = {
    "s1": ("cancel",),
    "s2": ("transfer_to_human_agents",),
    "s3": (),
    "v1": ("cancel",),
    "v2": (),
}
PROCESS = {"s1": "cancel", "s2": "transfer", "s3": "inform", "v1": "cancel", "v2": "inform"}


class TriageDesk(DeskEnvironment):
    def processes(self) -> tuple[Process, ...]:
        return PROCESSES

    def process_of(self, gold: tuple[ToolCall, ...]) -> str:
        names = [c.name for c in gold]
        if "cancel" in names:
            return "cancel"
        return "transfer" if "transfer_to_human_agents" in names else "inform"


class TriageSuite(DeskSuite):
    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        return tuple(
            ToolCall(id=f"gold-{i}", name=name, arguments={})
            for i, name in enumerate(GOLD.get(task_id, ("cancel",)))
        )


def triage_module() -> ModuleType:
    pack = module()
    pack.environment = lambda domain, options: TriageDesk()  # type: ignore[attr-defined]
    pack.evaluation = lambda env: TriageSuite()  # type: ignore[attr-defined]
    return pack
