"""A learning loop's positive branches combined for their validation (design note 139 §3,
B139.5, B139.11). Pure.

Pieces that add, combine: the playbook's items (the union, in order of their branch's rank, an
item whose text equals one already taken dropped, colliding ids renumbered, the playbook's
limit kept), plugins by name, tool guides, tool notes and settings by key, and set-valued
settings (middleware, hidden tools, sub-agents) as unions of what each branch added. Pieces
that replace take the best-ranked branch that changed them: a module's instructions, and the
context's other sections. Every piece names the branch it came from, and every piece left out
says why.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from .context import PLAYBOOK_LIMIT, AgentContext, PlaybookItem
from .domain import Value
from .harness import HarnessProfile, HarnessSettings
from .lab_types import CombinedPart, LeftOut

# A branch: its step, its gain against the loop's start, and its artefact.
type Branch[T] = tuple[int, float, T]

# Settings that hold a set: what each branch added is kept, what any branch removed goes.
SET_SETTINGS: tuple[str, ...] = ("middleware", "hidden_tools", "sub_agents")
# Settings that hold a mapping: combined key by key.
KEYED_SETTINGS: tuple[str, ...] = ("tool_notes", "plugins")
# The context's sections a branch replaces whole when it changes them.
REPLACED_SECTIONS: tuple[str, ...] = ("digests", "exemplars", "lessons")


class CombinedContext(Value):
    content: AgentContext
    parts: tuple[CombinedPart, ...]
    left_out: tuple[LeftOut, ...]
    lines: tuple[str, ...] = ()


class CombinedProfile(Value):
    content: HarnessProfile
    parts: tuple[CombinedPart, ...]
    left_out: tuple[LeftOut, ...]
    lines: tuple[str, ...] = ()


def _ranked[T](branches: Sequence[Branch[T]], order: Sequence[int] | None) -> list[Branch[T]]:
    """The branches best first: in `order` (their steps), else by gain, the larger first."""
    if order is not None:
        rank = {step: index for index, step in enumerate(order)}
        return sorted(branches, key=lambda b: rank.get(b[0], len(rank)))
    return sorted(branches, key=lambda b: -b[1])


def _name(names: Mapping[int, str] | None, step: int) -> str:
    return (names or {}).get(step, f"intervention {step}")


def _same(what: str, piece: str, winner: str) -> str:
    return f"its {piece}: the same {what} as {winner}'s, which gained more"


def _number(item_id: str) -> int:
    return int(item_id[1:]) if item_id[1:].isdigit() else 0


def _playbook(
    start: AgentContext,
    ranked: Sequence[Branch[AgentContext]],
    names: Mapping[int, str] | None,
) -> tuple[tuple[PlaybookItem, ...], list[CombinedPart], list[LeftOut], list[str]]:
    starting = {item.id: item for item in start.playbook}
    parts: list[CombinedPart] = []
    left: list[LeftOut] = []
    lines: list[str] = []
    # A start item a branch updated or deleted: the best-ranked branch that touched it decides.
    kept: list[PlaybookItem] = []
    for item in start.playbook:
        touched: list[tuple[int, PlaybookItem | None]] = []
        for step, _, context in ranked:
            theirs = next((i for i in context.playbook if i.id == item.id), None)
            if theirs != item:
                touched.append((step, theirs))
        if not touched:
            kept.append(item)
            continue
        step, found = touched[0]
        verb = "deleted" if found is None else "updated"
        parts.append(CombinedPart(piece=f"playbook item {item.id} ({verb})", step=step))
        lines.append(f"playbook item {item.id} {verb} by {_name(names, step)}")
        if found is not None:
            kept.append(found)
        for other, _ in touched[1:]:
            left.append(
                LeftOut(
                    step=other,
                    why=_same("item", f"change to playbook item {item.id}", _name(names, step)),
                )
            )
    texts: dict[str, tuple[int | None, str]] = {item.text.strip(): (None, item.id) for item in kept}
    taken = {item.id for item in kept}
    highest = max((_number(i) for i in (*taken, *starting)), default=0)
    for step, _, context in ranked:
        for item in context.playbook:
            if item.id in starting:
                continue
            text = item.text.strip()
            if text in texts:
                source, first = texts[text]
                where = (
                    f"{_name(names, source)}'s item {first}"
                    if source is not None
                    else (f"the start's item {first}")
                )
                left.append(
                    LeftOut(step=step, why=f"its playbook item {item.id}: the same text as {where}")
                )
                continue
            if len(kept) >= PLAYBOOK_LIMIT:
                left.append(
                    LeftOut(
                        step=step,
                        why=f"its playbook item {item.id}: the playbook's limit of "
                        f"{PLAYBOOK_LIMIT} items",
                    )
                )
                continue
            new_id = item.id
            if new_id in taken:
                highest += 1
                new_id = f"p{highest}"
            highest = max(highest, _number(new_id))
            taken.add(new_id)
            kept.append(item.model_copy(update={"id": new_id}))
            texts[text] = (step, new_id)
            parts.append(CombinedPart(piece=f"playbook item {new_id}", step=step))
            renamed = f" (its {item.id})" if new_id != item.id else ""
            lines.append(f"+ playbook item {new_id} from {_name(names, step)}{renamed}: {text}")
    return tuple(kept), parts, left, lines


def _keyed(
    label: str,
    start: Mapping[str, Any],
    ranked: Sequence[tuple[int, Mapping[str, Any]]],
    names: Mapping[int, str] | None,
) -> tuple[dict[str, Any], list[CombinedPart], list[LeftOut], list[str]]:
    """A mapping combined key by key: each key from the best-ranked branch that changed it."""
    result = dict(start)
    parts: list[CombinedPart] = []
    left: list[LeftOut] = []
    lines: list[str] = []
    keys = sorted({k for _, found in ranked for k in found} | set(start))
    for key in keys:
        changed = [
            (step, found.get(key)) for step, found in ranked if found.get(key) != start.get(key)
        ]
        if not changed:
            continue
        step, value = changed[0]
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
        parts.append(CombinedPart(piece=f"{label} {key}", step=step))
        lines.append(f"{label} {key} from {_name(names, step)}")
        for other, _ in changed[1:]:
            left.append(LeftOut(step=other, why=_same(label, f"{label} {key}", _name(names, step))))
    return result, parts, left, lines


def combine_contexts(
    start: AgentContext,
    branches: Sequence[Branch[AgentContext]],
    *,
    order: Sequence[int] | None = None,
    names: Mapping[int, str] | None = None,
) -> CombinedContext:
    """B139.11, B139.5: the branches' contexts combined on the start's: the playbook's union,
    tool guides by tool, and each module's instructions and each other changed section from the
    best-ranked branch that changed it."""
    ranked = _ranked(branches, order)
    parts: list[CombinedPart] = []
    left: list[LeftOut] = []
    lines: list[str] = []
    instructions = dict(start.instructions)
    for module in sorted(
        {m for _, _, c in ranked for m in c.instructions} | set(start.instructions)
    ):
        changed = [
            step
            for step, _, c in ranked
            if c.instructions.get(module) != start.instructions.get(module)
        ]
        if not changed:
            continue
        winner = changed[0]
        text = next(c.instructions.get(module) for s, _, c in ranked if s == winner)
        if text is None:
            instructions.pop(module, None)
        else:
            instructions[module] = text
        parts.append(CombinedPart(piece=f"{module} instructions", step=winner))
        lines.append(f"{module} instructions from {_name(names, winner)}")
        left.extend(
            LeftOut(
                step=other,
                why=_same("component", f"{module} instructions", _name(names, winner)),
            )
            for other in changed[1:]
        )
    playbook, found_parts, found_left, found_lines = _playbook(start, ranked, names)
    parts.extend(found_parts)
    left.extend(found_left)
    lines.extend(found_lines)
    guides, guide_parts, guide_left, guide_lines = _keyed(
        "tool guide", start.tool_guides, [(s, c.tool_guides) for s, _, c in ranked], names
    )
    parts.extend(guide_parts)
    left.extend(guide_left)
    lines.extend(guide_lines)
    update: dict[str, object] = {
        "instructions": instructions,
        "playbook": playbook,
        "tool_guides": guides,
    }
    for section in REPLACED_SECTIONS:
        changed = [s for s, _, c in ranked if getattr(c, section) != getattr(start, section)]
        if not changed:
            continue
        winner = changed[0]
        update[section] = next(getattr(c, section) for s, _, c in ranked if s == winner)
        parts.append(CombinedPart(piece=section, step=winner))
        left.extend(
            LeftOut(step=other, why=_same("component", section, _name(names, winner)))
            for other in changed[1:]
        )
    return CombinedContext(
        content=start.model_copy(update=update),
        parts=tuple(parts),
        left_out=tuple(left),
        lines=tuple(lines),
    )


def combine_profiles(
    start: HarnessProfile,
    branches: Sequence[Branch[HarnessProfile]],
    *,
    order: Sequence[int] | None = None,
    names: Mapping[int, str] | None = None,
) -> CombinedProfile:
    """B139.11: the branches' harness profiles combined on the start's: plugins by name, tool
    notes by tool, set-valued settings as unions of what each branch added, and every other
    setting from the best-ranked branch that changed it (B139.18's tie-break is the order's)."""
    ranked = _ranked(branches, order)
    before = start.settings
    values: dict[str, Any] = {}
    parts: list[CombinedPart] = []
    left: list[LeftOut] = []
    lines: list[str] = []
    for field in HarnessSettings.model_fields:
        mine = getattr(before, field)
        theirs = [(s, getattr(p.settings, field)) for s, _, p in ranked]
        if field in SET_SETTINGS:
            result = set(mine)
            for step, found in theirs:
                for added in sorted(set(found) - set(mine)):
                    if added not in result:
                        result.add(added)
                        parts.append(CombinedPart(piece=f"{field} {added}", step=step))
                        lines.append(f"+ {field} {added} from {_name(names, step)}")
                for removed in sorted(set(mine) - set(found)):
                    if removed in result:
                        result.discard(removed)
                        parts.append(CombinedPart(piece=f"{field} {removed} (removed)", step=step))
                        lines.append(f"- {field} {removed} by {_name(names, step)}")
            values[field] = tuple(sorted(result))
            continue
        if field in KEYED_SETTINGS:
            label = "plugin" if field == "plugins" else "tool note"
            combined, found_parts, found_left, found_lines = _keyed(label, mine, theirs, names)
            values[field] = combined
            parts.extend(found_parts)
            left.extend(found_left)
            lines.extend(found_lines)
            continue
        changed = [(s, v) for s, v in theirs if v != mine]
        if not changed:
            continue
        step, value = changed[0]
        values[field] = value
        parts.append(CombinedPart(piece=f"setting {field}", step=step))
        lines.append(f"setting {field}: {mine!r} -> {value!r} from {_name(names, step)}")
        left.extend(
            LeftOut(step=other, why=_same("setting", f"setting {field}", _name(names, step)))
            for other, _ in changed[1:]
        )
    settings = before.model_copy(update=values)
    return CombinedProfile(
        content=start.model_copy(
            update={"settings": HarnessSettings.model_validate(settings.model_dump())}
        ),
        parts=tuple(parts),
        left_out=tuple(left),
        lines=tuple(lines),
    )
