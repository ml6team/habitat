"""What GEPA's reflection model reads about an episode (design note 023). Pure.

One record per train episode: the customer's opening, the whole conversation in order
(design note 102: every customer and agent message, tool call and tool result, each clipped),
and feedback from the grader and the training reward, with the judges' scores and feedback,
the cost and people's notes (design note 082). Validation episodes never reach reflection.

Design note 107 §7: the playbook's records carry their episode id, the evidence the curator's
merge accepts, and triage's process label; the guides' records carry the tool errors.
"""

from collections.abc import Sequence

from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.learning import JobResult

from habitat_learn.core.scorecard import scorecard_lines

TEXT_LIMIT = 300
CALL_LIMIT = 200
DIFF_LIMIT = 5
# Design note 102: a conversation longer than this keeps its first and last turns.
TURN_LIMIT = 80
HEAD_TURNS = 10
TAIL_TURNS = 70


def _clip(text: str, limit: int = TEXT_LIMIT) -> str:
    return text if len(text) <= limit else f"{text[:limit]} [...]"


def opening(result: JobResult) -> str:
    customer = next(
        (
            t.content
            for t in result.archive.record.transcript
            if isinstance(t, Message) and t.role == "customer"
        ),
        "",
    )
    return _clip(customer)


def turn_line(turn: object) -> str | None:
    """One turn of the conversation as reflection reads it, clipped; none for a turn that is
    neither a message nor a tool call or result."""
    match turn:
        case Message(role="customer", content=content):
            return f"Customer: {_clip(content)}"
        case Message(role="agent", content=content):
            return f"Agent: {_clip(content)}"
        case ToolCall(side=side, name=name, arguments=arguments):
            who = "Agent" if side == "agent" else "Customer"
            return f"{who} called {name}({_clip(str(arguments), CALL_LIMIT)})"
        case ToolResult(content=content, error=error):
            return f"{'Tool error' if error else 'Tool result'}: {_clip(content, CALL_LIMIT)}"
        case _:
            return None


def conversation(result: JobResult) -> str:
    """B102.12: every turn in order; past `TURN_LIMIT` turns, the first `HEAD_TURNS` and the
    last `TAIL_TURNS`, with a line saying how many were left out."""
    lines = [line for t in result.archive.record.transcript if (line := turn_line(t)) is not None]
    if len(lines) <= TURN_LIMIT:
        return "\n".join(lines)
    left_out = len(lines) - HEAD_TURNS - TAIL_TURNS
    return "\n".join((*lines[:HEAD_TURNS], f"[{left_out} turns left out]", *lines[-TAIL_TURNS:]))


def feedback(result: JobResult) -> str:
    grade = result.archive.grade
    failed = [c.name for c in (grade.verdict.checks if grade.verdict else ()) if not c.passed]
    parts = [
        f"Outcome: {result.outcome}. Training reward {result.reward.score:g} "
        f"({'; '.join(result.reward.reasons)}).",
        f"The conversation ended with: {result.archive.record.termination}.",
    ]
    if failed:
        parts.append(f"Failed checks: {', '.join(failed)}.")
    if grade.alarm is not None:
        parts.append(f"Tamper alarm: {grade.alarm.reason}.")
    if grade.diff:
        shown = "; ".join(
            f"{c.path}: was {_clip(str(c.before), 80)}, expected {_clip(str(c.after), 80)}"
            for c in grade.diff[:DIFF_LIMIT]
        )
        parts.append(f"Final state against the correct outcome: {shown}.")
    elif result.outcome == "pass":
        parts.append("The final state matched the correct outcome.")
    # Design note 082: the judges, the cost and people's notes (train records only).
    parts.extend(scorecard_lines(result))
    return " ".join(parts)


def tool_errors(result: JobResult) -> tuple[str, ...]:
    """Every tool call the agent made that answered with an error, with the error, clipped."""
    transcript = result.archive.record.transcript
    calls = {t.id: t for t in transcript if isinstance(t, ToolCall) and t.side == "agent"}
    return tuple(
        f"{call.name}({_clip(str(call.arguments), CALL_LIMIT)}): {_clip(t.content, CALL_LIMIT)}"
        for t in transcript
        if isinstance(t, ToolResult) and t.error and (call := calls.get(t.call_id)) is not None
    )


def records(results: Sequence[JobResult], component: str) -> list[dict[str, object]]:
    """GEPA's reflective dataset for one component, from train episodes only (B023.11): a
    module's records, the playbook's with their episode ids and process, and the guides' with
    their tool errors (design note 107 §7)."""
    found: list[dict[str, object]] = []
    for result in results:
        if result.split != "train":
            continue
        task = result.archive.record.task
        summary = result.archive.summary
        inputs = {"department": task.department, "customer's opening": opening(result)}
        output: object = conversation(result)
        if component == "triage":
            output = summary.intent if summary else ""
        record: dict[str, object] = {}
        if component == "playbook":
            record["Episode"] = result.episode_id
            if summary is not None and summary.intent:
                record["Process"] = summary.intent
        record.update({"Inputs": inputs, "Generated Outputs": output})
        if component == "tool_guides":
            record["Tool errors"] = "\n".join(tool_errors(result)) or "none"
        record["Feedback"] = feedback(result)
        found.append(record)
    return found
