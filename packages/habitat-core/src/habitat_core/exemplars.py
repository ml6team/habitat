"""Exemplars: minimal, verified demonstrations from passing train episodes, deduplicated by
scope and tool chain, selected by a deterministic bootstrap, and chosen per episode by
situation (design note 107 §3, §5; research 05 lesson 3). Pure."""

from collections.abc import Sequence

from .canonical import canonical_json, sha256_hex
from .context import (
    ARGUMENT_LIMIT,
    EXEMPLAR_LIMIT,
    EXEMPLAR_STEPS,
    SNIPPET_LIMIT,
    Exemplar,
    ExemplarStep,
    Scope,
    exemplar_chain,
)
from .domain import Message, ToolCall, ToolResult, Turn, Value
from .playbook import fits, scope_rank


class Played(Value):
    """What a demonstration is built from: one episode the round played and its record."""

    episode: str
    split: str
    passed: bool
    department: str
    process: str | None = None
    transcript: tuple[Turn, ...]


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]} [...]"


def exemplar_id(episode: str, chain: Sequence[str]) -> str:
    return "e-" + sha256_hex(canonical_json([episode, list(chain)]))[:8]


def demonstration(played: Played) -> Exemplar | None:
    """The episode as a minimal verified demonstration, or none: only a passing train episode
    gives one; errored calls and repeats of an identical call are left out; a path of more than
    `EXEMPLAR_STEPS` calls, or of none, is not a demonstration."""
    if not played.passed or played.split != "train":
        return None
    errored = {t.call_id for t in played.transcript if isinstance(t, ToolResult) and t.error}
    seen: set[str] = set()
    steps: list[ExemplarStep] = []
    for turn in played.transcript:
        if not isinstance(turn, ToolCall) or turn.side != "agent" or turn.id in errored:
            continue
        arguments = canonical_json(turn.arguments)
        key = f"{turn.name}:{arguments}"
        if key in seen:
            continue
        seen.add(key)
        steps.append(ExemplarStep(tool=turn.name, arguments=_clip(arguments, ARGUMENT_LIMIT)))
    if not steps or len(steps) > EXEMPLAR_STEPS:
        return None
    messages = [t for t in played.transcript if isinstance(t, Message)]
    request = next((m.content for m in messages if m.role == "customer"), "")
    closing = next((m.content for m in reversed(messages) if m.role == "agent"), "")
    if not request.strip():
        return None
    chain = tuple(s.tool for s in steps)
    return Exemplar(
        id=exemplar_id(played.episode, chain),
        scope=Scope(department=played.department, process=played.process),
        request=_clip(request, SNIPPET_LIMIT),
        steps=tuple(steps),
        closing=_clip(closing, SNIPPET_LIMIT),
        episode=played.episode,
    )


def _length(exemplar: Exemplar) -> tuple[int, int, str]:
    """Shorter first: fewer calls, then a shorter request, then the episode id."""
    return (len(exemplar.steps), len(exemplar.request), exemplar.episode)


def deduplicated(pool: Sequence[Exemplar]) -> tuple[Exemplar, ...]:
    """One demonstration per scope and tool chain, the shortest, in pool order of first sight."""
    best: dict[tuple[str, tuple[str, ...]], Exemplar] = {}
    for found in pool:
        key = (canonical_json(found.scope.model_dump(mode="json")), exemplar_chain(found))
        if key not in best or _length(found) < _length(best[key]):
            best[key] = found
    return tuple(best.values())


def _process(exemplar: Exemplar) -> str:
    return exemplar.scope.process or ""


def select_exemplars(pool: Sequence[Exemplar], limit: int = EXEMPLAR_LIMIT) -> tuple[Exemplar, ...]:
    """A first selection: up to `limit` demonstrations with distinct tool chains, the shortest
    of each process first so the selection covers as many processes as it can."""
    candidates = sorted(deduplicated(pool), key=_length)
    chosen: list[Exemplar] = []
    chains: set[tuple[str, ...]] = set()
    for process in sorted({_process(e) for e in candidates}):
        found = next(
            (e for e in candidates if _process(e) == process and exemplar_chain(e) not in chains),
            None,
        )
        if found is not None and len(chosen) < limit:
            chosen.append(found)
            chains.add(exemplar_chain(found))
    for found in candidates:
        if len(chosen) >= limit:
            break
        if exemplar_chain(found) not in chains:
            chosen.append(found)
            chains.add(exemplar_chain(found))
    return tuple(chosen)


def next_exemplars(
    current: Sequence[Exemplar], pool: Sequence[Exemplar], limit: int = EXEMPLAR_LIMIT
) -> tuple[Exemplar, ...]:
    """The exemplars component's next proposal (design note 107 §5): fill an empty or short
    selection; otherwise replace its weakest member (one whose process the others cover, the
    longest; else the longest) with the best unused demonstration (one of an uncovered process
    first). The current selection when nothing unused is left."""
    if not current:
        return select_exemplars(pool, limit)
    chains = {exemplar_chain(e) for e in current}
    unused = sorted((e for e in deduplicated(pool) if exemplar_chain(e) not in chains), key=_length)
    if not unused:
        return tuple(current)
    if len(current) < limit:
        covered = {_process(e) for e in current}
        pick = next((e for e in unused if _process(e) not in covered), unused[0])
        return (*current, pick)
    shared = [e for e in current if sum(_process(o) == _process(e) for o in current) > 1]
    weakest = max(shared or current, key=_length)
    rest = [e for e in current if e is not weakest]
    covered = {_process(e) for e in rest}
    pick = next((e for e in unused if _process(e) not in covered), unused[0])
    return tuple(pick if e is weakest else e for e in current)


def select_for(
    exemplars: Sequence[Exemplar],
    department: str,
    process: str | None,
    tools: frozenset[str],
    k: int,
) -> tuple[Exemplar, ...]:
    """The exemplars an episode receives (design note 107 §3): those whose scope fits, a
    process match first, then the shorter, then by id."""
    eligible = [e for e in exemplars if fits(e.scope, department, process, tools)]
    ranked = sorted(eligible, key=lambda e: (scope_rank(e.scope), len(e.steps), e.id))
    return tuple(ranked[: max(k, 0)])
