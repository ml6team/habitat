"""The tool guides' proposal (design note 107 §7, ADR information-rule). Pure.

The same kind of reflection as a module's: GEPA's instruction proposal, with the current guides
as a JSON object in place of the instructions, the agent's tools (name, description and
parameters) beside them, and each train record's tool errors. The answer is read back as a JSON
object of guides: a guide for a tool the agent's departments do not offer is dropped, one over
`GUIDE_LIMIT` characters is refused, and an answer that is not such an object gives none, so the
parent's guides stay.
"""

from collections.abc import Iterable

from habitat_core.canonical import canonical_json
from habitat_core.context import GUIDE_LIMIT
from habitat_core.domain import ToolSpec, Value

from habitat_learn.core.answers import json_object


class ReadGuides(Value):
    """The guides an answer gives, and why any it named were left out."""

    guides: dict[str, str]
    dropped: tuple[str, ...] = ()


def tools_text(tools: Iterable[ToolSpec]) -> str:
    return "\n".join(
        f"- {t.name}: {t.description.strip()}\n  Parameters: {canonical_json(t.parameters)}"
        for t in tools
    )


def guides_template(tools: Iterable[ToolSpec], preamble: str | None = None) -> str:
    """The guides' reflection template, with GEPA's placeholders (`<curr_param>` for the guides,
    `<side_info>` for the records); the config's preamble goes first, as for a module."""
    listed = tools_text(tools) or "- none"
    template = (
        "I give a customer service agent guides for the agent's tools: for each tool, a short "
        "text appended to the tool's description that says when to use it, the formats of its "
        "arguments and the mistakes to avoid. These are the current guides, a JSON object from "
        "a tool's name to its guide:\n"
        "```\n<curr_param>\n```\n\n"
        "### The agent's tools\n\n"
        f"{listed}\n\n"
        "### Episodes\n\n"
        "The following are episodes the agent played with these guides: the customer's opening, "
        "the conversation, the tool calls that answered with an error, and feedback on how the "
        "agent's work could be better:\n"
        "```\n<side_info>\n```\n\n"
        "### Answer\n\n"
        "Write new guides from what the episodes show, above all the tool errors: when a tool "
        "is the right one, the exact formats its arguments take, and what to do before calling "
        f"it. Name only the tools listed above, and keep each guide under {GUIDE_LIMIT} "
        "characters. Answer with the complete JSON object of guides only, from tool name to "
        "guide, inside one ``` block; leave out a tool that needs no guide."
    )
    return template if preamble is None else f"{preamble}\n\n{template}"


def read_guides(answer: str, tools: frozenset[str]) -> ReadGuides | None:
    """The answer's guides for the agent's tools, or none when the answer holds no JSON object
    (design note 107 §7: the parent's guides then stay)."""
    found = json_object(answer)
    if found is None:
        return None
    kept: dict[str, str] = {}
    dropped: list[str] = []
    for name, text in sorted(found.items()):
        if not isinstance(text, str) or not text.strip():
            dropped.append(f"{name}: not a guide")
        elif name not in tools:
            dropped.append(f"{name}: not a tool the agent's departments offer")
        elif len(text.strip()) > GUIDE_LIMIT:
            dropped.append(f"{name}: over {GUIDE_LIMIT} characters")
        else:
            kept[name] = text.strip()
    return ReadGuides(guides=kept, dropped=tuple(dropped))
