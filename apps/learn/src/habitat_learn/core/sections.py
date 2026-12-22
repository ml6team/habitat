"""A context round's components as GEPA's texts (design note 107 §7). Pure.

GEPA searches named texts. A module's component is its instruction text; a section's is its
canonical JSON: the tool guides as an object from tool name to guide, the playbook and the
exemplars as lists of their values. The round's seed takes each from the active context and
fills a module the context lacks from the harness's defaults, so a v1 parent's candidates carry
every module that runs. A candidate's context is the active one with the candidate's texts: its
lessons and digests are always the start's, never a learner's.
"""

from collections.abc import Iterable, Mapping, Sequence

from habitat_core.canonical import canonical_json
from habitat_core.context import (
    MODULES,
    AgentContext,
    Exemplar,
    PlaybookItem,
    with_default_instructions,
)
from habitat_core.exemplars import Played, demonstration
from habitat_core.learning import ContextRequest, JobResult, ProposedContext
from pydantic import TypeAdapter

_GUIDES = TypeAdapter(dict[str, str])
_ITEMS = TypeAdapter(tuple[PlaybookItem, ...])
_EXEMPLARS = TypeAdapter(tuple[Exemplar, ...])


def module_components(components: Iterable[str]) -> tuple[str, ...]:
    """The components that are modules' instructions, in order."""
    return tuple(c for c in components if c in MODULES)


def guides_text(guides: Mapping[str, str]) -> str:
    return canonical_json(dict(guides))


def playbook_text(items: Iterable[PlaybookItem]) -> str:
    return canonical_json([i.model_dump(mode="json") for i in items])


def exemplars_text(exemplars: Iterable[Exemplar]) -> str:
    return canonical_json([e.model_dump(mode="json") for e in exemplars])


def guides_of(text: str) -> dict[str, str]:
    return _GUIDES.validate_json(text)


def playbook_of(text: str) -> tuple[PlaybookItem, ...]:
    return _ITEMS.validate_json(text)


def exemplars_of(text: str) -> tuple[Exemplar, ...]:
    return _EXEMPLARS.validate_json(text)


def section_text(context: AgentContext, section: str) -> str:
    """A section of the context as its component's text."""
    match section:
        case "tool_guides":
            return guides_text(context.tool_guides)
        case "playbook":
            return playbook_text(context.playbook)
        case "exemplars":
            return exemplars_text(context.exemplars)
        case _:
            raise ValueError(f"{section!r} is not a section a learner writes")


def seed_candidate(request: ContextRequest) -> dict[str, str]:
    """B107.15: the round's seed, one text per component in GEPA's order. A module the active
    context has no instructions for takes the harness's default; one without a default cannot
    be searched, and the request is refused naming it."""
    searched = request.searched()
    modules = module_components(searched)
    filled = with_default_instructions(request.active, modules, request.defaults)
    missing = [m for m in modules if m not in filled.instructions]
    if missing:
        raise ValueError(
            "no instructions and no harness default for the module(s) " + ", ".join(missing)
        )
    return {
        c: filled.instructions[c] if c in MODULES else section_text(filled, c) for c in searched
    }


def candidate_context(active: AgentContext, candidate: Mapping[str, str]) -> AgentContext:
    """The context a candidate runs: the active one with the candidate's module texts and
    sections (design note 107 §7). Lessons and digests stay the active context's."""
    instructions = {
        **active.instructions,
        **{m: candidate[m] for m in module_components(candidate)},
    }
    update: dict[str, object] = {"instructions": instructions}
    if "tool_guides" in candidate:
        update["tool_guides"] = guides_of(candidate["tool_guides"])
    if "playbook" in candidate:
        update["playbook"] = playbook_of(candidate["playbook"])
    if "exemplars" in candidate:
        update["exemplars"] = exemplars_of(candidate["exemplars"])
    return active.model_copy(update=update)


def proposed_context(
    candidate: Mapping[str, str], parents: tuple[int, ...], validation: float | None = None
) -> ProposedContext:
    """One candidate as the round's result holds it: instructions for the module components
    only, and each searched section (none for a section the round did not search)."""
    return ProposedContext(
        instructions={m: candidate[m] for m in module_components(candidate)},
        parents=parents,
        validation=validation,
        tool_guides=guides_of(candidate["tool_guides"]) if "tool_guides" in candidate else None,
        playbook=playbook_of(candidate["playbook"]) if "playbook" in candidate else None,
        exemplars=exemplars_of(candidate["exemplars"]) if "exemplars" in candidate else None,
    )


def demonstration_of(result: JobResult) -> Exemplar | None:
    """The episode as a minimal verified demonstration (design note 107 §5); none unless it is a
    passing train episode with a short enough path."""
    summary = result.archive.summary
    return demonstration(
        Played(
            episode=result.episode_id,
            split=result.split,
            passed=result.outcome == "pass",
            department=result.archive.record.task.department,
            process=summary.intent if summary is not None else None,
            transcript=result.archive.record.transcript,
        )
    )


def pool_of(results: Sequence[JobResult]) -> tuple[Exemplar, ...]:
    """Every demonstration the results give, in order."""
    return tuple(found for r in results if (found := demonstration_of(r)) is not None)
