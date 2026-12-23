"""What an episode is delivered from its context, chosen once by situation (design note 107 §3,
ADR information-rule). Pure.

The situation is the episode's department, triage's process label (when triage ran) and the
tools offered after the profile hides some. The department's digest is always delivered when
the context has one; playbook items and exemplars are chosen by scope, at most the profile's
`playbook_k` and `exemplar_k` of each. Without a department nothing is chosen. Resolve reads
each delivered section as an input of its own; a section with nothing delivered adds none, so
a context without v2 sections gives exactly today's prompt.
"""

from collections.abc import Iterable, Mapping

from habitat_core.context import (
    AgentContext,
    Exemplar,
    Lesson,
    PlaybookItem,
    estimated_tokens,
    examples_text,
    guides_text,
    items_text,
    lessons_lines,
)
from habitat_core.digest import rules_text
from habitat_core.domain import Value
from habitat_core.exemplars import select_for
from habitat_core.playbook import select_items

# Resolve's inputs for the delivered sections, in the order its signature holds them.
RULES = "policy_rules"
PLAYBOOK = "playbook"
EXAMPLES = "examples"
RESOLVE_SECTIONS: tuple[str, ...] = (RULES, PLAYBOOK, EXAMPLES)


class Delivery(Value):
    """What an episode is delivered by situation: its department's digest as rules text, and
    the chosen playbook items and exemplars in rank order."""

    rules: str = ""
    items: tuple[PlaybookItem, ...] = ()
    exemplars: tuple[Exemplar, ...] = ()


NOTHING = Delivery()


def digest_rules(context: AgentContext | None, department: str | None) -> str:
    """The department's digest as resolve and the verifier read it; empty without one."""
    if context is None or department is None:
        return ""
    found = context.digests.get(department)
    return rules_text(found) if found is not None else ""


def choose(
    context: AgentContext | None,
    department: str | None,
    process: str | None,
    tools: frozenset[str],
    playbook_k: int,
    exemplar_k: int,
) -> Delivery:
    """The episode's delivery: the digest of its department, and the items and exemplars
    whose scope fits its department, triage's `process` and the offered `tools`, ranked by
    the core's selection (`select_items`, `select_for`)."""
    if context is None or department is None:
        return NOTHING
    return Delivery(
        rules=digest_rules(context, department),
        items=select_items(context.playbook, department, process, tools, playbook_k),
        exemplars=select_for(context.exemplars, department, process, tools, exemplar_k),
    )


def resolve_inputs(delivery: Delivery) -> dict[str, str]:
    """Resolve's extra inputs: `policy_rules`, `playbook` and `examples`, in that order, each
    only when something of it is delivered."""
    texts = {
        RULES: delivery.rules,
        PLAYBOOK: items_text(delivery.items),
        EXAMPLES: examples_text(delivery.exemplars),
    }
    return {name: text for name, text in texts.items() if text}


def delivered_ids(delivery: Delivery) -> tuple[str, ...]:
    """The delivered items' ids, then the delivered exemplars' ids, each in rank order."""
    return (*(i.id for i in delivery.items), *(e.id for e in delivery.exemplars))


def offered_guides(guides: Mapping[str, str], tools: frozenset[str]) -> dict[str, str]:
    """The guides that reach a tool's description: those of the offered tools."""
    return {tool: text for tool, text in guides.items() if tool in tools}


def delivered_tokens(
    delivery: Delivery,
    instructions: str,
    guides: Mapping[str, str],
    lessons: Iterable[Lesson],
) -> dict[str, int]:
    """Each delivered section's estimated tokens, the non-zero ones (design note 107 §3, §8):
    resolve's `instructions`, the `digest`, the `playbook` items, the `exemplars`, the
    `tool_guides` of the offered tools, and the `lessons`."""
    tokens = {
        "instructions": estimated_tokens(instructions),
        "digest": estimated_tokens(delivery.rules),
        "playbook": estimated_tokens(items_text(delivery.items)),
        "exemplars": estimated_tokens(examples_text(delivery.exemplars)),
        "tool_guides": estimated_tokens(guides_text(guides)),
        "lessons": estimated_tokens(lessons_lines(lessons)),
    }
    return {section: count for section, count in tokens.items() if count}
