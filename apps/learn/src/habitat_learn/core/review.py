"""The review: the diagnostic agent's second contract (design note 159 §4, "How steps 4 and 5
are built": B159.92). Pure.

A review is a run of its own. The agent is given one diagnosis or plan as it was recorded, and
never its author's trajectory, and tests it against the data with the reading tools: it counts
the class itself, looks for cases the cause does not explain, and checks the other diagnoses
for one it repeats. It answers supported, not supported or a duplicate of a named record, with
reasons. This module holds the signature, the instructions, the contract text, the inputs (a
function of the ask alone) and the check on the submitted answer.
"""

import json
from collections.abc import Mapping
from typing import Any, Final, cast, get_args

from habitat_core.harness_asks import ReviewAsk, Reviewed

SIGNATURE: Final = (
    "record: str, kind: str, content: str, others: list[str], contract: str "
    "-> review: dict[str, Any]"
)
VERDICTS: Final[tuple[str, ...]] = get_args(Reviewed)

INSTRUCTIONS: Final = (
    "You are the diagnostic agent of an organisation whose work is done by agents. `content` "
    "is a diagnosis or a plan (`kind` says which) as it was recorded; you are not given how "
    "its author reached it. Review it against the record, reached through your tools: count "
    "the class yourself, look for cases its cause does not explain, and check `others` for a "
    "diagnosis it repeats. Answer whether the data supports it. Read `contract` first: it "
    "names your tools and what a review must hold."
)

CONTRACT: Final = """\
Tools. Call every tool with keyword arguments; results are JSON values. A tool's name starts
with its server's name: `interactions_*` searches messages and tool calls and reads one
case's interactions in order, `traces_*` lists and reads full traces and runs read-only SQL
over the record's views, `metrics_*` returns measures, `memory_read` returns what earlier
loops remembered. Compute counts and comparisons in code; use `llm_query` and
`llm_query_batched` only to read many cases in bulk. One step of your code may run 30 minutes
at most; past that the review ends and returns nothing.

What to test, with the data and not with the record's own words:
1. The class. Run its query (for a plan: the query of the diagnosis it answers, when you can
   read it) and count the cases yourself, passed and failed. A class that selects passed
   cases as readily as failed ones is not supported.
2. The cause. Read failed cases of the class and look for ones the cause does not explain,
   and for passed cases in which the same thing happened.
3. For a plan: whether what it predicts follows from the cases, and what it puts at risk.
4. A duplicate. `others` lists the experiment's other diagnoses, each "<id>: <class in
   words>". A diagnosis that selects the same cases for the same cause as one of them is a
   duplicate of it.

Answer. SUBMIT(review={...}) with one object holding:
- verdict: "supported", "not_supported" or "duplicate"
- duplicate_of: for a duplicate, the id of the record in `others` it repeats; else leave out
- reasons: what you counted and found, with the cases that show it
A review with another verdict, a duplicate of a record that is not in `others`, or no
reasons is refused."""


def other_ids(ask: ReviewAsk) -> tuple[str, ...]:
    """The ids of the ask's other diagnoses: each line's text before its first ": ". The
    record under review is none of them, were it listed."""
    ids = (line.partition(": ")[0].strip() for line in ask.others)
    return tuple(found for found in ids if found and found != ask.record)


def review_inputs(ask: ReviewAsk) -> dict[str, Any]:
    """B159.92: what the review's module is given, from the ask alone: the record's id, its
    kind, its content as recorded, the other diagnoses, and the contract."""
    return {
        "record": ask.record,
        "kind": ask.kind,
        "content": json.dumps(ask.content, sort_keys=True, indent=1),
        "others": list(ask.others),
        "contract": CONTRACT,
    }


def review_of(raw: object, ask: ReviewAsk) -> tuple[Reviewed, str | None, str] | str:
    """B159.92: the submitted review as its verdict, the record it duplicates and its reasons,
    or why it is refused. A duplicate names one of the ask's other records by its id, and
    never the record under review; no other verdict names one."""
    if not isinstance(raw, Mapping):
        return "the review is not an object"
    found = {str(k): v for k, v in cast(Mapping[object, object], raw).items()}
    verdict = found.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        return f"the verdict {verdict!r} is not one of {', '.join(VERDICTS)}"
    reasons = _reasons(found.get("reasons"))
    if reasons is None:
        return "a review gives its reasons"
    named = found.get("duplicate_of") or None
    if verdict != "duplicate":
        if named is not None:
            return f"a review that is {verdict} names no duplicate: it named {named!r}"
        return cast(Reviewed, verdict), None, reasons
    ids = other_ids(ask)
    if not isinstance(named, str) or named not in ids:
        return (
            f"a duplicate names one of the other records by its id, and {named!r} is none of "
            f"them: {', '.join(ids) or 'there is no other record'}"
        )
    return "duplicate", named, reasons


def _reasons(value: object) -> str | None:
    """B159.92, design note 174 (B174.3): a review's reasons as one text: a text, or a list of
    texts one to a line, each trimmed and the blank ones left out; none when there is no text,
    or when an item of the list is no text."""
    if isinstance(value, str):
        return value.strip() or None
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    texts = [item for item in items if isinstance(item, str)]
    if len(texts) != len(items):
        return None
    return "\n".join(text.strip() for text in texts if text.strip()) or None
