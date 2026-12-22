"""Agent contexts: the artefacts the context layer changes (design notes 020 and 107). Pure.

A context holds an agent's instructions per harness module, note 020's lessons, and context
v2's sections: a policy digest per department, a playbook of itemised entries, exemplars and
tool guides. Its id is a content address, so the same content reached twice has one id, and
the agent is part of the content: two agents with the same text own two artefacts. Every v2
section is omitted from the content when empty, so every context recorded before keeps its id.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .artefacts import artifact_id
from .canonical import canonical_json, sha256_hex
from .digest import PolicyDigest, RuleId, repeated_rules, rules_text
from .domain import Value

CONTEXT_KIND = "context"
MAX_LESSONS = 12
LESSON_LIMIT = 400
# Design note 107: the modules a context may instruct; the agent's own are required, the
# sub-agents' optional (a missing one runs the harness's default).
MODULES: tuple[str, ...] = ("triage", "resolve", "planner", "verifier")
OPTIONAL_MODULES: tuple[str, ...] = ("planner", "verifier")
PLAYBOOK_LIMIT = 40
ITEM_LIMIT = 300
EXEMPLAR_LIMIT = 4
EXEMPLAR_STEPS = 8
SNIPPET_LIMIT = 300
ARGUMENT_LIMIT = 200
GUIDE_LIMIT = 500
CHARS_PER_TOKEN = 4

Text = Annotated[str, Field(min_length=1)]
ItemId = Annotated[str, Field(pattern=r"^p[1-9][0-9]{0,3}$")]
ExemplarId = Annotated[str, Field(pattern=r"^e-[0-9a-f]{8}$")]
ItemType = Literal["strategy", "pitfall", "recipe"]
ItemSource = Literal["reflection", "person"]
ToolGuide = Annotated[str, Field(min_length=1, max_length=GUIDE_LIMIT)]
Snippet = Annotated[str, Field(max_length=SNIPPET_LIMIT)]
SECTIONS: tuple[str, ...] = (
    "instructions",
    "digest",
    "playbook",
    "exemplars",
    "tool_guides",
    "lessons",
)


def _empty(value: object) -> bool:
    return value is None or value == () or value == {}


class Lesson(Value):
    """A short rule drawn from episodes, citing the episode ids it rests on."""

    text: Annotated[str, Field(min_length=1, max_length=LESSON_LIMIT)]
    cites: tuple[str, ...] = Field(min_length=1)


class Scope(Value):
    """Where an item or an exemplar applies: a department, optionally narrowed to one process
    (triage's label, note 044) and one tool."""

    department: Text
    process: str | None = Field(default=None, exclude_if=_empty)
    tool: str | None = Field(default=None, exclude_if=_empty)


class PlaybookItem(Value):
    id: ItemId
    type: ItemType
    scope: Scope
    text: Annotated[str, Field(min_length=1, max_length=ITEM_LIMIT)]
    source: ItemSource
    episodes: tuple[Text, ...] = Field(min_length=1)
    rules: tuple[RuleId, ...] = Field(default=(), exclude_if=_empty)
    helpful: int = Field(default=0, ge=0)
    harmful: int = Field(default=0, ge=0)


class ExemplarStep(Value):
    """One call of a demonstration: the tool and its arguments as canonical JSON, clipped."""

    tool: Text
    arguments: Annotated[str, Field(max_length=ARGUMENT_LIMIT + 32)]


class Exemplar(Value):
    id: ExemplarId
    scope: Scope
    request: Annotated[str, Field(min_length=1, max_length=SNIPPET_LIMIT + 32)]
    steps: tuple[ExemplarStep, ...] = Field(min_length=1, max_length=EXEMPLAR_STEPS)
    closing: Annotated[str, Field(max_length=SNIPPET_LIMIT + 32)] = ""
    episode: Text


def _repeated(ids: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(i for i, n in Counter(ids).items() if n > 1))


class AgentContext(Value):
    agent: str
    harness: str
    instructions: dict[str, Text]
    lessons: tuple[Lesson, ...] = Field(default=(), max_length=MAX_LESSONS)
    # Design note 107: context v2's sections, each omitted when empty.
    digests: dict[str, PolicyDigest] = Field(
        default_factory=dict[str, PolicyDigest], exclude_if=_empty
    )
    playbook: tuple[PlaybookItem, ...] = Field(
        default=(), max_length=PLAYBOOK_LIMIT, exclude_if=_empty
    )
    exemplars: tuple[Exemplar, ...] = Field(
        default=(), max_length=EXEMPLAR_LIMIT, exclude_if=_empty
    )
    tool_guides: dict[str, ToolGuide] = Field(
        default_factory=dict[str, ToolGuide], exclude_if=_empty
    )

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        items = _repeated(p.id for p in self.playbook)
        exemplars = _repeated(e.id for e in self.exemplars)
        rules = repeated_rules(self.digests.values())
        problems = (
            *(f"playbook: the id {i!r} appears twice" for i in items),
            *(f"exemplars: the id {i!r} appears twice" for i in exemplars),
            *(f"digests: the rule id {r!r} appears twice" for r in rules),
        )
        if problems:
            raise ValueError("; ".join(problems))
        return self


def context_content(context: AgentContext) -> str:
    return canonical_json(context.model_dump(mode="json"))


def context_id(context: AgentContext) -> str:
    return artifact_id(CONTEXT_KIND, 0, context_content(context))


def module_problems(context: AgentContext, modules: tuple[str, ...]) -> tuple[str, ...]:
    """What keeps a context from fitting an agent's modules, as messages; empty when it fits.
    The sub-agents' modules (planner, verifier) are optional (design note 107)."""
    allowed = set(modules) | set(OPTIONAL_MODULES)
    extra = sorted(set(context.instructions) - allowed)
    missing = sorted(set(modules) - set(context.instructions))
    return (
        *(f"instructions for {name!r}, a module the agent does not have" for name in extra),
        *(f"no instructions for the agent's module {name!r}" for name in missing),
    )


def ownership_problems(context: AgentContext, agent: str, harness: str) -> tuple[str, ...]:
    """Why a context may not be proposed for this agent and harness; empty when it may."""
    return (
        *(
            (f"the context belongs to {context.agent!r}, not {agent!r}",)
            if context.agent != agent
            else ()
        ),
        *(
            (f"the context is for the harness {context.harness!r}, not {harness!r}",)
            if context.harness != harness
            else ()
        ),
    )


def with_default_instructions(
    context: AgentContext, modules: Sequence[str], defaults: Mapping[str, str]
) -> AgentContext:
    """The context with the harness's default instructions for every module in `modules` it
    lacks: a v1 parent's candidates then carry every module that runs (design note 107 §7)."""
    missing = {m: defaults[m] for m in modules if m not in context.instructions and m in defaults}
    if not missing:
        return context
    return context.model_copy(update={"instructions": {**context.instructions, **missing}})


def item_version(item: PlaybookItem) -> str:
    """An item's version: the digest of its text. Counts name the version they were gathered
    on, so an update starts a new version's counters (design note 107 §4)."""
    return sha256_hex(item.text)[:16]


def exemplar_chain(exemplar: Exemplar) -> tuple[str, ...]:
    """An exemplar's tool chain: its calls' names in order."""
    return tuple(step.tool for step in exemplar.steps)


def scope_label(scope: Scope) -> str:
    return ", ".join(part for part in (scope.department, scope.process, scope.tool) if part)


def items_text(items: Iterable[PlaybookItem]) -> str:
    """Playbook items as resolve reads them: one line per item, with its id and type."""
    return "\n".join(f"{i.id} ({i.type}): {i.text}" for i in items)


def examples_text(exemplars: Iterable[Exemplar]) -> str:
    """Exemplars as resolve reads them: per case, the request, the calls and the closing."""
    blocks = [
        "\n".join(
            (
                f"Example {e.id} ({scope_label(e.scope)}):",
                f"Customer: {e.request}",
                *(f"Agent called {s.tool}({s.arguments})" for s in e.steps),
                *((f"Agent: {e.closing}",) if e.closing else ()),
            )
        )
        for e in exemplars
    ]
    return "\n\n".join(blocks)


def guides_text(guides: Mapping[str, str]) -> str:
    return "\n".join(f"{tool}: {text}" for tool, text in sorted(guides.items()))


def lessons_lines(lessons: Iterable[Lesson]) -> str:
    return "\n".join(f"{n}. {lesson.text}" for n, lesson in enumerate(lessons, start=1))


def estimated_tokens(text: str) -> int:
    """Tokens estimated at four characters a token (note 088's default); none for no text."""
    return len(text) // CHARS_PER_TOKEN


def section_tokens(context: AgentContext) -> dict[str, int]:
    """Each section's estimated tokens, as the scorecard and the comparison report them
    (design note 107 §8)."""
    return {
        "instructions": estimated_tokens("".join(context.instructions.values())),
        "digest": estimated_tokens("\n".join(rules_text(d) for d in context.digests.values())),
        "playbook": estimated_tokens(items_text(context.playbook)),
        "exemplars": estimated_tokens(examples_text(context.exemplars)),
        "tool_guides": estimated_tokens(guides_text(context.tool_guides)),
        "lessons": estimated_tokens(lessons_lines(context.lessons)),
    }
