"""The playbook: itemised deltas, a deterministic merge, counters from paired train replays,
selection by situation, people's seeds, and what a learner may not change (design note 107
§3, §4, §6, §7). Pure.

The curator answers with add, update and delete operations, never a playbook (ACE's lesson:
a whole rewrite collapses a context). `merge` applies them after the counts gathered so far,
keeps people's items theirs, prunes harmful reflection items and caps the playbook.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from .context import (
    ITEM_LIMIT,
    PLAYBOOK_LIMIT,
    AgentContext,
    ItemType,
    PlaybookItem,
    Scope,
    item_version,
)
from .domain import Value

SIMILAR = 0.8
# Common words that carry no rule: left out when two texts are compared.
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "if",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "this",
        "to",
        "was",
        "were",
        "when",
        "with",
        "you",
        "your",
    ]
)


class AddItem(Value):
    op: Literal["add"] = "add"
    type: ItemType
    scope: Scope
    text: Annotated[str, Field(min_length=1, max_length=ITEM_LIMIT)]
    episodes: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()


class UpdateItem(Value):
    op: Literal["update"] = "update"
    id: str
    text: Annotated[str, Field(min_length=1, max_length=ITEM_LIMIT)]
    episodes: tuple[str, ...] = ()


class DeleteItem(Value):
    op: Literal["delete"] = "delete"
    id: str
    reason: str = ""


Delta = Annotated[AddItem | UpdateItem | DeleteItem, Field(discriminator="op")]
_DELTA = TypeAdapter[Delta](Delta)


class ParsedDeltas(Value):
    deltas: tuple[Delta, ...]
    problems: tuple[str, ...] = ()


def _json_list(text: str) -> object:
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    body = fenced.group(1) if fenced else text
    start, end = body.find("["), body.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("no JSON list in the answer")
    return json.loads(body[start : end + 1])


def parse_deltas(text: str) -> ParsedDeltas:
    """The curator's answer as deltas. An answer that is not a JSON list of deltas gives none;
    an element that is not a delta is left out and reported."""
    try:
        found = _json_list(text)
    except (ValueError, json.JSONDecodeError) as error:
        return ParsedDeltas(deltas=(), problems=(f"not a list of deltas: {error}",))
    if not isinstance(found, list):
        return ParsedDeltas(deltas=(), problems=("not a list of deltas",))
    deltas: list[Delta] = []
    problems: list[str] = []
    for index, element in enumerate(found):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        try:
            deltas.append(_DELTA.validate_python(element))
        except ValidationError as error:
            problems.append(f"delta {index}: {error.errors()[0]['msg']}")
    return ParsedDeltas(deltas=tuple(deltas), problems=tuple(problems))


class ItemCount(Value):
    """Counts for one item version (its id and its text's digest), from paired train replays."""

    item: str
    version: str
    helpful: int = Field(default=0, ge=0)
    harmful: int = Field(default=0, ge=0)


class Merged(Value):
    playbook: tuple[PlaybookItem, ...]
    applied: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()
    pruned: tuple[str, ...] = ()
    flagged: tuple[str, ...] = ()


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) >= 4 and word[-1] == word[-2] and word[-1] not in "aeiou":
        word = word[:-1]
    return word


def _terms(text: str) -> frozenset[str]:
    return frozenset(
        _stem(w) for w in re.findall(r"[a-z0-9#]+", text.lower()) if w not in _STOPWORDS
    )


def similarity(first: str, second: str) -> float:
    """Token-set similarity of two texts, after common words and suffixes are left out."""
    a, b = _terms(first), _terms(second)
    return len(a & b) / len(a | b) if a | b else 1.0


def _number(item_id: str) -> int:
    return int(item_id[1:])


def _counted(
    items: Sequence[PlaybookItem], counts: Iterable[ItemCount]
) -> tuple[PlaybookItem, ...]:
    totals: dict[tuple[str, str], tuple[int, int]] = {}
    for count in counts:
        helpful, harmful = totals.get((count.item, count.version), (0, 0))
        totals[(count.item, count.version)] = (helpful + count.helpful, harmful + count.harmful)
    found: list[PlaybookItem] = []
    for item in items:
        helpful, harmful = totals.get((item.id, item_version(item)), (0, 0))
        found.append(
            item.model_copy(
                update={"helpful": item.helpful + helpful, "harmful": item.harmful + harmful}
            )
            if helpful or harmful
            else item
        )
    return tuple(found)


def _cited(episodes: Iterable[str], evidence: frozenset[str]) -> tuple[str, ...]:
    return tuple(sorted({e for e in episodes if e in evidence}))


def merge(
    playbook: Sequence[PlaybookItem],
    deltas: Sequence[Delta],
    *,
    evidence: frozenset[str],
    departments: frozenset[str],
    rules: frozenset[str] | None = None,
    counts: Sequence[ItemCount] = (),
    limit: int = PLAYBOOK_LIMIT,
) -> Merged:
    """The playbook after `deltas`, in note 107 §4's order: counts, citations, people's items,
    deletes, updates, adds, prune, cap. `evidence` is the train episodes the curator was shown;
    `rules` the digest's rule ids (none: rule citations are kept as given)."""
    items = list(_counted(playbook, counts))
    by_id = {i.id: i for i in items}
    applied: list[str] = []
    dropped: list[str] = []
    next_number = max((_number(i.id) for i in playbook), default=0) + 1
    ordered = (
        *(d for d in deltas if isinstance(d, DeleteItem)),
        *(d for d in deltas if isinstance(d, UpdateItem)),
        *(d for d in deltas if isinstance(d, AddItem)),
    )
    for delta in ordered:
        match delta:
            case DeleteItem(id=item_id) | UpdateItem(id=item_id) if item_id not in by_id:
                dropped.append(f"{delta.op} {item_id}: unknown id")
            case DeleteItem(id=item_id) | UpdateItem(id=item_id) if (
                by_id[item_id].source == "person"
            ):
                dropped.append(f"{delta.op} {item_id}: a person's item; only a person changes it")
            case DeleteItem(id=item_id):
                del by_id[item_id]
                applied.append(f"delete {item_id}")
            case UpdateItem(id=item_id, text=text, episodes=episodes):
                cited = _cited(episodes, evidence)
                if not cited:
                    dropped.append(f"update {item_id}: no citation of a train episode it saw")
                    continue
                old = by_id[item_id]
                by_id[item_id] = old.model_copy(
                    update={
                        "text": text,
                        "episodes": tuple(sorted({*old.episodes, *cited})),
                        "helpful": 0,
                        "harmful": 0,
                    }
                )
                applied.append(f"update {item_id}")
            case AddItem(scope=scope) if scope.department not in departments:
                dropped.append(f"add: the department {scope.department!r} is not the agent's")
            case AddItem(type=kind, scope=scope, text=text, episodes=episodes, rules=cited_rules):
                cited = _cited(episodes, evidence)
                if not cited:
                    dropped.append("add: no citation of a train episode it saw")
                    continue
                kept_rules = tuple(r for r in cited_rules if rules is None or r in rules)
                twin = next(
                    (
                        i
                        for i in by_id.values()
                        if i.scope == scope and similarity(i.text, text) >= SIMILAR
                    ),
                    None,
                )
                if twin is not None:
                    by_id[twin.id] = twin.model_copy(
                        update={"episodes": tuple(sorted({*twin.episodes, *cited}))}
                    )
                    applied.append(f"add merged into {twin.id}")
                    continue
                new_id = f"p{next_number}"
                next_number += 1
                by_id[new_id] = PlaybookItem(
                    id=new_id, type=kind, scope=scope, text=text, source="reflection",
                    episodes=cited, rules=kept_rules,
                )  # fmt: skip
                applied.append(f"add {new_id}")
    kept = sorted(by_id.values(), key=lambda i: _number(i.id))
    pruned = [i for i in kept if i.source == "reflection" and i.harmful > i.helpful]
    flagged = [i for i in kept if i.source == "person" and i.harmful > i.helpful]
    kept = [i for i in kept if i not in pruned]
    over = len(kept) - limit
    if over > 0:
        leaving = sorted(
            (i for i in kept if i.source == "reflection"),
            key=lambda i: (i.helpful - i.harmful, _number(i.id)),
        )[:over]
        pruned += leaving
        kept = [i for i in kept if i not in leaving]
    return Merged(
        playbook=tuple(kept),
        applied=tuple(applied),
        dropped=tuple(dropped),
        pruned=tuple(f"{i.id}: {i.helpful} helpful, {i.harmful} harmful" for i in pruned),
        flagged=tuple(f"{i.id}: a person's item counted {i.harmful} harmful" for i in flagged),
    )


# --- Counters from paired train replays -------------------------------------------------------


class PairedOutcome(Value):
    """One task a parent and its child played with the same seed: who passed, and which items
    each episode was delivered."""

    task: str
    parent_passed: bool
    child_passed: bool
    parent_delivered: tuple[str, ...] = ()
    child_delivered: tuple[str, ...] = ()


def paired_counts(
    parent: Sequence[PlaybookItem],
    child: Sequence[PlaybookItem],
    outcomes: Sequence[PairedOutcome],
) -> tuple[ItemCount, ...]:
    """Counts for the item versions only one side holds, from the tasks whose outcomes differ
    (design note 107 §4): delivered in the winner's episode, helpful; in the loser's, harmful."""
    parent_versions = {(i.id, item_version(i)) for i in parent}
    child_versions = {(i.id, item_version(i)) for i in child}
    only_child = sorted(child_versions - parent_versions)
    only_parent = sorted(parent_versions - child_versions)
    totals: dict[tuple[str, str], tuple[int, int]] = {}

    def add(key: tuple[str, str], won: bool) -> None:
        helpful, harmful = totals.get(key, (0, 0))
        totals[key] = (helpful + won, harmful + (not won))

    for outcome in outcomes:
        if outcome.parent_passed == outcome.child_passed:
            continue
        for key in only_child:
            if key[0] in outcome.child_delivered:
                add(key, outcome.child_passed)
        for key in only_parent:
            if key[0] in outcome.parent_delivered:
                add(key, outcome.parent_passed)
    return tuple(
        ItemCount(item=item_id, version=version, helpful=helpful, harmful=harmful)
        for (item_id, version), (helpful, harmful) in sorted(totals.items())
    )


# --- Selection by situation ------------------------------------------------------------------


def fits(scope: Scope, department: str, process: str | None, tools: frozenset[str]) -> bool:
    return (
        scope.department == department
        and (scope.process is None or scope.process == process)
        and (scope.tool is None or scope.tool in tools)
    )


def scope_rank(scope: Scope) -> int:
    """A process match before a tool match before a department-wide entry."""
    return 0 if scope.process is not None else 1 if scope.tool is not None else 2


def select_items(
    playbook: Sequence[PlaybookItem],
    department: str,
    process: str | None,
    tools: frozenset[str],
    k: int,
) -> tuple[PlaybookItem, ...]:
    """The items an episode receives (design note 107 §3)."""
    eligible = [i for i in playbook if fits(i.scope, department, process, tools)]
    ranked = sorted(
        eligible, key=lambda i: (scope_rank(i.scope), -(i.helpful - i.harmful), _number(i.id))
    )
    return tuple(ranked[: max(k, 0)])


# --- People's seeds ------------------------------------------------------------------------------


class ReviewSeed(Value):
    """A review a person may seed the playbook from: the episode, its split, who reviewed it
    (an actor kind) and what they said."""

    episode: str
    department: str
    split: str
    by: str
    verdict: str
    note: str
    process: str | None = None


def seed_items(playbook: Sequence[PlaybookItem], reviews: Sequence[ReviewSeed]) -> Merged:
    """Items a person seeds from real people's reviews of train episodes (design note 107 §6):
    a human's note becomes a `person` item; a simulated person's review, a review of another
    split, and a note already in the playbook do not."""
    items = list(playbook)
    applied: list[str] = []
    dropped: list[str] = []
    next_number = max((_number(i.id) for i in playbook), default=0) + 1
    for review in reviews:
        note = review.note.strip()[:ITEM_LIMIT]
        if review.by != "human":
            dropped.append(f"{review.episode}: reviewed by {review.by}, not a real person")
        elif review.split != "train":
            dropped.append(f"{review.episode}: a {review.split} episode, not train")
        elif not note:
            dropped.append(f"{review.episode}: the review has no note")
        elif any(similarity(i.text, note) >= SIMILAR for i in items):
            dropped.append(f"{review.episode}: the playbook already says it")
        else:
            new_id = f"p{next_number}"
            next_number += 1
            items.append(
                PlaybookItem(
                    id=new_id,
                    type="strategy" if review.verdict == "ok" else "pitfall",
                    scope=Scope(department=review.department, process=review.process),
                    text=note,
                    source="person",
                    episodes=(review.episode,),
                )
            )
            applied.append(f"seed {new_id} from {review.episode}")
    return Merged(playbook=tuple(items), applied=tuple(applied), dropped=tuple(dropped))


# --- What a learner may not change ------------------------------------------------------------


def _persons(items: Iterable[PlaybookItem]) -> dict[str, PlaybookItem]:
    return {i.id: i for i in items if i.source == "person"}


def _fixed(item: PlaybookItem) -> PlaybookItem:
    """A person's item without its counters, which a learner may change."""
    return item.model_copy(update={"helpful": 0, "harmful": 0})


def learner_change_problems(
    start: AgentContext,
    candidate: AgentContext,
    train: frozenset[str],
    tools: frozenset[str],
) -> tuple[str, ...]:
    """Why a learner's candidate changes what only a person writes, or cites what its round did
    not play on train (design note 107 §7); empty when it does neither. `train` is the round's
    train episodes; `tools` the tools the agent's departments offer."""
    problems: list[str] = []
    if candidate.digests != start.digests:
        problems.append("the candidate changes digests, which only a person writes")
    if candidate.lessons != start.lessons:
        problems.append("the candidate changes lessons, which no learner writes")
    theirs, ours = _persons(start.playbook), _persons(candidate.playbook)
    for item_id, item in theirs.items():
        if item_id not in ours or _fixed(ours[item_id]) != _fixed(item):
            problems.append(f"the candidate changes the person's item {item_id}")
    problems.extend(
        f"the candidate adds the person's item {item_id}"
        for item_id in sorted(set(ours) - set(theirs))
    )
    known = {(i.id, item_version(i), i.episodes) for i in start.playbook}
    for item in candidate.playbook:
        if (
            item.source == "reflection"
            and (item.id, item_version(item), item.episodes) not in known
        ):
            problems.extend(
                f"item {item.id} cites {e}, not a train episode of this round"
                for e in item.episodes
                if e not in train and e not in _start_citations(start, item.id)
            )
    started = {e.id for e in start.exemplars}
    problems.extend(
        f"exemplar {e.id} cites {e.episode}, not a train episode of this round"
        for e in candidate.exemplars
        if e.id not in started and e.episode not in train
    )
    problems.extend(
        f"a guide for {tool}, a tool the agent's departments do not offer"
        for tool in sorted(candidate.tool_guides)
        if tool not in tools and candidate.tool_guides[tool] != start.tool_guides.get(tool)
    )
    return tuple(problems)


def _start_citations(start: AgentContext, item_id: str) -> frozenset[str]:
    """The citations the starting context's item of this id already held: an update may keep
    them."""
    found = next((i for i in start.playbook if i.id == item_id), None)
    return frozenset(found.episodes) if found is not None else frozenset()


def counts_by_item(counts: Iterable[ItemCount]) -> Mapping[str, tuple[int, int]]:
    """Summed counts per item id, for a report."""
    totals: dict[str, tuple[int, int]] = {}
    for count in counts:
        helpful, harmful = totals.get(count.item, (0, 0))
        totals[count.item] = (helpful + count.helpful, harmful + count.harmful)
    return totals
