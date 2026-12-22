"""The library's processes and the rule that labels a task from its gold calls (note 044).

Pure. The process is that of the first gold call that defines one: a renewal, a hold
placed or cancelled, a fee waived, or a handoff to a librarian. Reads define none, so a
task whose gold only looks things up (a refusal, an answer) is `inform`.
"""

from typing import Final

from habitat_core.domain import ToolCall
from habitat_core.triage import INFORM, TRANSFER, Process

PROCESSES: Final[tuple[Process, ...]] = (
    Process(label="renew_loan", description="Renew a book the member has on loan"),
    Process(label="place_hold", description="Place a hold on a book for the member"),
    Process(label="cancel_hold", description="Cancel one of the member's holds"),
    Process(label="waive_fee", description="Waive a fee on the member's account"),
    Process(label=TRANSFER, description="Hand the member over to a librarian"),
    Process(label=INFORM, description="Answer a question or explain a refusal; change nothing"),
)

DEFINING: Final = {
    "renew_loan": "renew_loan",
    "place_hold": "place_hold",
    "cancel_hold": "cancel_hold",
    "waive_fee": "waive_fee",
    "transfer_to_librarian": TRANSFER,
}


def process_of(gold: tuple[ToolCall, ...]) -> str:
    return next((DEFINING[c.name] for c in gold if c.name in DEFINING), INFORM)
