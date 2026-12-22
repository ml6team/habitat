"""Reading a planner's text reply and rendering what it is shown (design note 033). Pure.

Small models follow a line format far more reliably than a JSON schema, so the planner
answers with one line per block, `<department> until HH:MM`. Badges and times are checked
by the engine (`habitat_core.allocation.validate_plan`), not here.
"""

import re

from habitat_core.floor_types import PlanBlock, PlanView

_LINE = re.compile(r"([a-z][a-z0-9_]*)\s*(?:until|till|to|-)\s*(\d{1,2}):(\d{2})", re.IGNORECASE)


def parse_blocks(text: str) -> tuple[tuple[PlanBlock, ...], str]:
    """The blocks in the reply, in order, and why there are none when there are none."""
    found: list[PlanBlock] = []
    for match in _LINE.finditer(text):
        department, hours, minutes = match.group(1).lower(), int(match.group(2)), match.group(3)
        if hours > 23:
            continue
        found.append(PlanBlock(department=department, until=f"{hours:02d}:{minutes}"))
    if not found:
        return (), "the reply holds no '<department> until HH:MM' lines"
    return tuple(found), ""


def queues_text(view: PlanView) -> str:
    return "\n".join(
        f"{q.department}: {q.waiting} waiting, oldest {q.oldest_wait} minutes" for q in view.queues
    )


def plan_text(view: PlanView) -> str:
    if not view.plan:
        return "none"
    return "\n".join(f"{b.department} until {b.until}" for b in view.plan)


def memories_text(view: PlanView) -> str:
    return "\n".join(f"- {m}" for m in view.memories) or "none"
