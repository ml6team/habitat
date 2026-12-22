"""The sentences a page prints as they are (design note 147 §7). Pure.

No run id, digest, profile name or layer id is in any of them: a layer reads as what it
changes (an agent's model, its instructions, its tools, the process), a tool as its title from
the workspace's policy or, without one, its own name, and a person as the role's id.
"""

from collections.abc import Mapping, Sequence

from habitat_core.events import LocatedFailure
from pydantic import JsonValue

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.types import What

# A step's layer, as the record names it, and what it changes in a page's words.
WHAT: Mapping[str, What] = {
    "model": "model",
    "models": "model",
    "prompt": "instructions",
    "context": "instructions",
    "harness": "tools",
    "environment": "process",
}
# How many of a call's arguments a line names.
MAIN_ARGUMENTS = 3


def humanised(identifier: str) -> str:
    """An id in words where nothing declares a title: `shopping_trip` reads "Shopping trip"."""
    return identifier.replace("_", " ").replace("-", " ").strip().capitalize()


def process_title(declared: Declared, process: str | None, recorded: str | None = None) -> str:
    """A case's title: the recorded one, else the process's as the workspace declares it,
    else the process's id in words."""
    if recorded:
        return recorded
    if process is None:
        return ""
    return declared.processes.get(process) or humanised(process)


def change_sentence(
    what: What, name: str, department: str, label: str | None = None, tried: int = 1
) -> str:
    """One change of a learning loop in a sentence, for whom it is."""
    if what == "model":
        if tried > 1 and label is None:
            return f"{tried} other models for {name}"
        return f"A new model for {name}: {label}" if label else f"A new model for {name}"
    if what == "instructions":
        return f"New instructions for {name}"
    if what == "playbook":
        return f"A new playbook for {name}"
    if what == "tools":
        return f"A change to {name}'s tools"
    return f"A change to the process at {department}"


def tool_words(declared: Declared, department: str, tool: str | None) -> str:
    """A tool as a line names it: its title, else its own name."""
    if tool is None:
        return ""
    return declared.title(department, tool) or tool


def located_why(declared: Declared, department: str, located: LocatedFailure) -> str:
    """Where the grader located a failure, in a sentence (note 147 §5's words)."""
    tool = tool_words(declared, department, located.tool)
    at = f": {tool}" if tool else ""
    match located.kind:
        case "missing_write":
            return f"Never made{at}" if tool else "A change that was due was never made"
        case "wrong_write":
            return f"Made wrongly{at}" if tool else "A change was made wrongly"
        case "tool_error":
            return f"A tool error at {tool}" if tool else "A tool error it did not recover from"
        case "transfer":
            return "Handed to a person"
        case "misroute":
            return "Passed to a colleague who could not do it"
        case "communication":
            return "Did not tell the customer what it had to"
        case _:
            return f"Went wrong at {tool}" if tool else ""


def _plain(value: JsonValue) -> str | None:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str | int | float):
        return str(value)
    return None


def main_arguments(arguments: Mapping[str, JsonValue] | None) -> str:
    """A call's main arguments: its first plain values, in the order given."""
    found = [text for value in (arguments or {}).values() if (text := _plain(value)) is not None]
    return ", ".join(found[:MAIN_ARGUMENTS])


def action_text(
    declared: Declared, department: str, tool: str, arguments: Mapping[str, JsonValue] | None
) -> str:
    """An action as its tool's title and its main arguments ("Cancel a pending order:
    #W123"); without a policy, the tool's own name (B147.8, B147.24)."""
    said = main_arguments(arguments)
    title = tool_words(declared, department, tool)
    return f"{title}: {said}" if said else title


def listed(words: Sequence[str]) -> str:
    """Words as a list in a sentence: "a, b and c"."""
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"
