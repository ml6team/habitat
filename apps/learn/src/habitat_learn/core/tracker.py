"""The tracker agent's task and what its answer holds (design note 159 §3, "How step 3 is
built": B159.57, B159.70). Pure.

The tracker runs once a loop, after the result, as a recursive language model with the reading
servers' tools and the `memory` server's five at its writing address. This module holds what
the shell builds the module from (the signature, the instructions, the contract text and the
inputs, each a function of the ask alone, B159.56) and the function that makes a memory entry
of one write the `memory` server acknowledged. The answer's entries are those, never what the
model says it wrote.
"""

import json
from collections.abc import Mapping
from typing import Any, Final, cast

from habitat_core.harness_asks import TrackAsk
from habitat_core.harness_records import MemoryEntry
from pydantic import ValidationError

from habitat_learn.core.performance import plan_text

SIGNATURE: Final = (
    "loop: str, diagnosis: str, plan: str, change: list[str], result: str, figures: str, "
    "contract: str -> summary: str, entries: list[dict[str, Any]]"
)
# "At most a handful" (the note); a loop of the fixed order produces one thing worth judging.
ENTRIES_LIMIT: Final = 4
# The `memory` server's tools that write an entry, as the agent's code names them.
WRITES: Final = ("memory_remember", "memory_edit")

INSTRUCTIONS: Final = (
    "You are the tracker agent of an organisation whose work is done by agents. A learning "
    "loop has ended: `diagnosis`, `plan`, `change` and `result` say what it tried and how it "
    "ended, and `figures` are the figures computed for it. Write down what the next loop and "
    "the next experiment should know, in the memory banks. Read the banks first. Write at most "
    f"{ENTRIES_LIMIT} entries. Compute no figure of your own: quote the ones you were given. "
    "Read `contract` first: it names your tools and what to write where."
)

CONTRACT: Final = f"""\
Tools. Call every tool with keyword arguments; results are JSON values. `interactions_*`,
`traces_*` and `metrics_*` read the record. The memory banks:
- `memory_read(bank=..., search=..., about=...)`: a bank's current entries, newest first.
- `memory_remember(bank=..., entry=..., content=..., about=..., from_record=...)`: adds an
  entry at version 1. `entry` is its name (at most 120 characters), `content` its text (at most
  4000), `about` an object of keys and values to find it by, `from_record` the id of the
  record it is from, only as `loop` gives it. An entry that exists is refused: edit it.
- `memory_edit(bank=..., entry=..., content=...)`: a new version of an entry; the earlier
  text is kept.
- `memory_index` and `memory_report` are run for you after every move: leave them.
A write the server refuses is an error in your code; it wrote nothing.

What to do, in this order:
1. Read the bank `agent` and the bank `precedents` for this agent and this class.
2. In the bank `agent`, remember what was tried at which class with what verdict, about
   {{"agent": ..., "class": ..., "verdict": ...}}.
3. In the bank `precedents`, remember the diagnosis, its change set and its verdict, named by
   its class and about {{"class": ..., "lever": ..., "verdict": ...}}.
4. An entry you read that this loop supersedes: edit it, and say what superseded it.
At most {ENTRIES_LIMIT} entries in all, counting edits; a write past that is refused. Write
no case's specifics (an id, a name, an amount, a date) and no figure that is not in `figures`
or `result`.

Answer. SUBMIT(summary="...", entries=[...]) with what the loop showed in one paragraph and
the entries you wrote, each {{"bank": ..., "entry": ...}}."""


def loop_text(ask: TrackAsk) -> str:
    """Where the loop is, and the record its diagnosis is kept under."""
    record = f"; the diagnosis's record is {ask.record}" if ask.record else ""
    return (
        f"Experiment {ask.experiment}, experiment run {ask.experiment_run}, learning loop "
        f"{ask.loop}: the agent {ask.agent} of the department {ask.department}{record}"
    )


def diagnosis_text(ask: TrackAsk) -> str:
    found = ask.diagnosis
    if found is None:
        return "No diagnosis was made in this loop."
    return (
        f"Failure class: {found.failure_class}\n"
        f"The class as a query: {found.class_query}\n"
        f"Cause: {found.cause}\n"
        f"Lever: {found.lever}\n"
        f"Why this lever: {found.reason}\n"
        f"Refuted by: {found.refuted_by}"
    )


def result_text(ask: TrackAsk) -> str:
    """The loop's result: its verdict, the verdict in words, and its counts as recorded."""
    counts = ask.result.model_dump(mode="json", exclude={"verdict", "text"})
    return (
        f"Verdict: {ask.result.verdict}\n{ask.result.text}\n"
        f"As recorded: {json.dumps(counts, sort_keys=True)}"
    )


def track_inputs(ask: TrackAsk) -> dict[str, Any]:
    """B159.56, B159.70: what the tracker's module is given, from the ask and nothing else."""
    if ask.plan is None:
        plan = "No plan was made in this loop."
    elif not ask.plan.supported:
        plan = f"The plan answered that the diagnosis is not supported: {ask.plan.evidence}"
    else:
        plan = plan_text(ask.plan)
    return {
        "loop": loop_text(ask),
        "diagnosis": diagnosis_text(ask),
        "plan": plan,
        "change": list(ask.change_lines),
        "result": result_text(ask),
        "figures": json.dumps(ask.figures, sort_keys=True, indent=1),
        "contract": CONTRACT,
    }


def entry_written(arguments: Mapping[str, Any], acknowledged: object) -> MemoryEntry | None:
    """B159.70: the entry one acknowledged write made: the bank, the entry and the version
    are the `memory` server's answer, the content and what it is about are what the server
    was given. None when the answer acknowledges no write."""
    found = acknowledged
    if isinstance(found, str):
        try:
            found = json.loads(found)
        except ValueError:
            return None
    if not isinstance(found, Mapping):
        return None
    said = cast(Mapping[str, object], found)
    about = arguments.get("about")
    try:
        return MemoryEntry.model_validate(
            {
                "bank": said.get("bank"),
                "entry": said.get("entry"),
                "version": said.get("version"),
                "about": dict(cast(Mapping[str, Any], about)) if isinstance(about, Mapping) else {},
                "content": arguments.get("content"),
                "from_record": arguments.get("from_record"),
            }
        )
    except ValidationError:
        return None


def over_limit(written: int) -> str | None:
    """Why a further write is refused before the server is asked, once the limit is reached."""
    if written < ENTRIES_LIMIT:
        return None
    return f"this run writes at most {ENTRIES_LIMIT} entries, and has written them: SUBMIT"
