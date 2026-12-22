"""Learning a failure class, not a task (design note 158).

A learning loop learns one way an agent fails across several tasks of its department. The
survey plays the agent's train tasks alone; its failed visits are grouped by their located
kind into candidate classes; a class's tasks are split into learning tasks (the learner reads
their visits) and held-out tasks (it never does, and the change is measured on them); and a
change whose added lines carry the learning tasks' specifics is refused by a string check,
before anything is measured. Every function here is pure: seeds are passed in.
"""

import hashlib
import math
import random
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Final

from .canonical import canonical_json
from .lab_types import (
    CandidateClass,
    JourneyRecord,
    LabConfig,
    LabLayer,
    VisitRecord,
    VisitTarget,
)
from .scenarios import ENDINGS

# --- The leak check (§3, B158.5, B158.6) ---------------------------------------------------------

MONTHS: Final = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip
_MONTH_NAMES: Final = frozenset((*MONTHS, *(m[:3] for m in MONTHS), "Sept"))
# An identifier: a token of four characters or more with a digit (reservation and user ids,
# ISO dates, order numbers).
_IDENTIFIER: Final = re.compile(r"(?<![\w-])(?=[\w-]*\d)[A-Za-z0-9][\w-]{3,}(?![\w-])")
# A three-letter code in capitals (airports, plan codes).
_CODE: Final = re.compile(r"(?<![\w-])[A-Z]{3}(?![\w-])")
# An amount: a number with a decimal point, or of three digits or more.
_AMOUNT: Final = re.compile(r"(?<![\w.])\$?\d+\.\d+(?![\w.])|(?<![\w.$])\d{3,}(?![\w.])")
# A month and a day: "May 17", "Sept. 3".
_DATE: Final = re.compile(
    r"\b(?:" + "|".join(sorted(_MONTH_NAMES, key=len, reverse=True)) + r")\.? \d{1,2}\b"
)
# A capitalised word: a name or a place when the records never write it in lower case.
_NAME: Final = re.compile(r"\b[A-Z][a-z]{2,}\b")
_WORDS: Final = re.compile(r"[\w.$-]+")
# How many leaked specifics a refusal names.
NAMED_LEAKS: Final = 5


def specifics(texts: Iterable[str], allowed: str) -> frozenset[str]:
    """B158.6: the leak list of a loop's learning tasks: from their records' texts, every
    identifier with a digit, every three-letter capital code, every amount, every month-and-day
    date and every capitalised word the texts never write in lower case; less every one the
    department's policy or its tools' schemas (`allowed`) hold, compared case-insensitively."""
    corpus = "\n".join(texts)
    lowered = allowed.lower()
    allowed_words = {w.strip(".") for w in _WORDS.findall(lowered)}
    found: set[str] = set()
    found.update(_IDENTIFIER.findall(corpus))
    found.update(_CODE.findall(corpus))
    found.update(_AMOUNT.findall(corpus))
    found.update(_DATE.findall(corpus))
    lower_words = set(re.findall(r"\b[a-z][a-z]+\b", corpus))
    found.update(
        word
        for word in _NAME.findall(corpus)
        if word.lower() not in lower_words and word not in _MONTH_NAMES
    )
    return frozenset(
        s
        for s in found
        if (s.lower() not in lowered if " " in s else s.lower() not in allowed_words)
    )


def added_lines(lines: Sequence[str]) -> tuple[str, ...]:
    """A change's added lines (`+`, never a diff's `+++` header), their marker taken off."""
    return tuple(line[1:] for line in lines if line.startswith("+") and not line.startswith("+++"))


def leaked(lines: Sequence[str], leaks: Collection[str]) -> tuple[str, ...]:
    """B158.5: the specifics a change's added lines carry, each once, as whole words and
    case-sensitively, in the order they first appear."""
    text = "\n".join(added_lines(lines))
    at: list[tuple[int, str]] = []
    for word in leaks:
        found = re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text)
        if found is not None:
            at.append((found.start(), word))
    return tuple(word for _, word in sorted(at))


def leak_words(found: Sequence[str]) -> str:
    """B158.5: a refusal's reason: "carries its learning tasks' specifics: DFW, 2024-05-17"."""
    named = ", ".join(found[:NAMED_LEAKS])
    more = f" and {len(found) - NAMED_LEAKS} more" if len(found) > NAMED_LEAKS else ""
    return f"carries its learning tasks' specifics: {named}{more}"


# --- The survey (§2, B158.7) ---------------------------------------------------------------------


def base_task(task: str) -> str:
    """A layout visit's task without its persona's suffix: `14~pe48790f0` is task `14`."""
    return task.split("~", 1)[0]


def survey_draw(
    train: Sequence[str], left_out: Iterable[str], size: int, seed: int
) -> tuple[str, ...]:
    """B158.7: the tasks a survey plays: the train tasks less those `left_out` names (the
    evaluation layout's, by their base task), at most `size`, drawn by `seed` and kept in the
    train split's order."""
    out = {base_task(t) for t in left_out}
    open_ = [t for t in train if base_task(t) not in out]
    if len(open_) <= size:
        return tuple(open_)
    chosen = set(random.Random(f"survey:{seed}").sample(sorted(open_), size))
    return tuple(t for t in open_ if t in chosen)


# --- The classes (§1, §8, B158.12 to B158.15) ----------------------------------------------------

# B158.15: the order a tie between candidates of one size is broken in.
KIND_ORDER: Final = (
    "wrong_write", "missing_write", "transfer", "tool_error", "communication", "misroute",
    "decisive_write", "ending",
)  # fmt: skip
KIND_WORDS: Final = {
    "wrong_write": "makes a write with the wrong records or arguments",
    "missing_write": "ends the conversation without a write the request needed",
    "transfer": "hands the customer to a person while the request could still be resolved",
    "tool_error": "does not recover after a tool error",
    "communication": "tells the customer something wrong, or not what they need",
    "misroute": "hands the case to a colleague who does not hold the step",
    "decisive_write": "makes a write the request did not call for",
    "ending": "goes on until the loop guard, the context window or the step limit ends the session",
}
# B158.15: the fixed class's layer by its kind: the harness for a tool error or an ending (a
# capability or a guard), the context for any other (missing knowledge or a procedure).
HARNESS_KINDS: Final = frozenset({"tool_error", "ending"})
# B158.14: the layer words a planner may give, and the spec's layer each names.
LAYER_WORDS: Final[dict[str, LabLayer]] = {
    "context": "prompt",
    "prompt": "prompt",
    "harness": "harness",
    "environment": "environment",
    "model": "model",
    "models": "model",
}


def class_kind(visit: VisitRecord, agent: str) -> str | None:
    """B158.12: a failed visit's class kind: its located kind when the decision was `agent`'s,
    `ending` when its session ended by an ending the agent owns; none for a passed visit or a
    failure that is not the agent's."""
    if visit.outcome != "fail":
        return None
    if visit.failure is not None:
        return visit.failure.turn.kind if visit.failure.agent == agent else None
    if visit.ending in ENDINGS:
        return "ending"
    return None


def _kind_rank(kind: str) -> int:
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


# Design note 159 (B159.46): a class needs this many tasks in the held-out partition.
LEAST_HELD_OUT: Final = 2
NO_PARTITIONS: Final[Mapping[str, str]] = {}


def task_part(task: str, partitions: Mapping[str, str]) -> str | None:
    """B159.46: the partition of a task (`learning` or `held_out`), a task with a persona's
    suffix in its base task's; none for a task with no partition."""
    return partitions.get(task) or partitions.get(base_task(task))


def partitioned(tasks: Iterable[str], partitions: Mapping[str, str]) -> bool:
    """B159.46: whether any of the tasks has a partition; with none the split is B158.13's."""
    return any(task_part(t, partitions) is not None for t in tasks)


def partition_tasks(
    tasks: Sequence[str], partitions: Mapping[str, str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """B159.46: a class's tasks in the learning partition and in the held-out partition, each
    in the class's order; a task with no partition is in neither."""
    return (
        tuple(t for t in tasks if task_part(t, partitions) == "learning"),
        tuple(t for t in tasks if task_part(t, partitions) == "held_out"),
    )


def short_of_partition(tasks: Sequence[str], partitions: Mapping[str, str]) -> str | None:
    """B159.46: why a class's tasks cannot be split by their partitions, or none when they
    can (or when none of them has a partition): fewer than two in the held-out partition, or
    none in the learning partition."""
    if not partitioned(tasks, partitions):
        return None
    learning, held = partition_tasks(tasks, partitions)
    if len(held) < LEAST_HELD_OUT:
        return f"it has {len(held)} tasks in the held-out partition, fewer than {LEAST_HELD_OUT}"
    if not learning:
        return "it has no task in the learning partition"
    return None


def candidate_classes(
    survey: Sequence[VisitRecord],
    agent: str,
    used: Collection[str],
    least: int,
    partitions: Mapping[str, str] = NO_PARTITIONS,
) -> tuple[CandidateClass, ...]:
    """B158.12: the agent's failed survey visits by kind, each with its distinct tasks in the
    survey's order, the tasks `used` by earlier loops left out; a group of fewer than `least`
    tasks is no candidate; the largest first, ties in `KIND_ORDER`. B159.46: nor is a group
    whose tasks have partitions with fewer than two of them held out."""
    groups: dict[str, list[str]] = {}
    for visit in survey:
        kind = class_kind(visit, agent)
        if kind is None or visit.task in used:
            continue
        tasks = groups.setdefault(kind, [])
        if visit.task not in tasks:
            tasks.append(visit.task)
    found = [
        CandidateClass(kind=k, tasks=tuple(t))
        for k, t in groups.items()
        if len(t) >= least and short_of_partition(t, partitions) is None
    ]
    return tuple(sorted(found, key=lambda c: (-len(c.tasks), _kind_rank(c.kind))))


def failed_tasks(survey: Sequence[VisitRecord], agent: str) -> tuple[str, ...]:
    """The tasks the agent's survey failed with a class kind, in the survey's order."""
    return tuple(dict.fromkeys(v.task for v in survey if class_kind(v, agent) is not None))


def passed_tasks(survey: Sequence[VisitRecord]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v.task for v in survey if v.outcome == "pass"))


def class_split(
    tasks: Sequence[str],
    learning: int,
    seed: int,
    loop: int,
    partitions: Mapping[str, str] = NO_PARTITIONS,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """B158.13: a class's learning tasks, `min(learning, n - 3)` of its `n` (at least one),
    drawn by the seed and the loop's number, and the rest held out; each in the class's
    order. B159.46: when any of its tasks has a partition, at most `learning` of its tasks in
    the learning partition, drawn the same way, and every task of it in the held-out
    partition held out."""
    if partitioned(tasks, partitions):
        open_, held = partition_tasks(tasks, partitions)
        order = list(open_)
        random.Random(f"class:{seed}:{loop}").shuffle(order)
        chosen = set(order[: max(0, learning)])
        return tuple(t for t in open_ if t in chosen), held
    n = len(tasks)
    taught = max(1, min(learning, n - 3))
    order = list(tasks)
    random.Random(f"class:{seed}:{loop}").shuffle(order)
    chosen = set(order[:taught])
    return tuple(t for t in tasks if t in chosen), tuple(t for t in tasks if t not in chosen)


def held_out_replays(held: int, replays: int, pairs: int) -> int:
    """B158.13: each held-out task's replays a side, so the pooled pairs reach `pairs`."""
    return max(replays, math.ceil(pairs / held)) if held else replays


def class_canaries(passed: Sequence[str], count: int, seed: int, loop: int) -> tuple[str, ...]:
    """B158.13: `count` of the tasks the survey passed (fewer when fewer passed), drawn by the
    seed and the loop's number, in the survey's order."""
    if count <= 0 or not passed:
        return ()
    drawn = random.Random(f"canaries:{seed}:{loop}")
    chosen = set(drawn.sample(sorted(passed), min(count, len(passed))))
    return tuple(t for t in passed if t in chosen)


def class_layer(word: str) -> LabLayer | None:
    """B158.14: the spec's layer a planner's layer word names, none for an unknown word."""
    return LAYER_WORDS.get(word.strip().lower())


def checked_class(
    statement: str,
    tasks: Sequence[str],
    layer: str,
    survey: Sequence[VisitRecord],
    agent: str,
    used: Collection[str],
    least: int,
    layers: Collection[LabLayer],
    leaks: Collection[str],
    partitions: Mapping[str, str] = NO_PARTITIONS,
) -> str | None:
    """B158.14: why a planner's class cannot be used, or none when it can: its distinct tasks
    fewer than `least`, a task an earlier loop used, a task the survey did not fail, a layer
    that is not one of the spec's writing steps, or a statement that carries a specific of its
    tasks' records (`leaks`). B159.46: or, its tasks having partitions, fewer than two of them
    held out."""
    named = list(dict.fromkeys(t.strip() for t in tasks if t.strip()))
    if len(named) < least:
        return f"it names {len(named)} tasks, fewer than {least}"
    again = [t for t in named if t in used]
    if again:
        return f"it names tasks an earlier loop used: {', '.join(again)}"
    failed = set(failed_tasks(survey, agent))
    other = [t for t in named if t not in failed]
    if other:
        return f"it names tasks the survey did not fail: {', '.join(other)}"
    short = short_of_partition(named, partitions)
    if short is not None:
        return short
    found = class_layer(layer)
    if found is None or found not in layers:
        return f"its layer {layer} is not one of the spec's"
    carried = leaked([f"+{statement}"], leaks)
    if carried:
        return f"its statement carries specifics: {', '.join(carried[:NAMED_LEAKS])}"
    return None


class FixedClass(CandidateClass):
    """B158.15: the fixed class: the largest candidate, its statement the kind's words and its
    layer by kind."""

    statement: str
    layer: LabLayer


def fixed_class(candidates: Sequence[CandidateClass]) -> FixedClass | None:
    """B158.15: the largest candidate (ties in `KIND_ORDER`, as `candidate_classes` orders
    them) as the loop's class; none without a candidate."""
    if not candidates:
        return None
    first = candidates[0]
    return FixedClass(
        kind=first.kind, tasks=first.tasks,
        statement=KIND_WORDS.get(first.kind, first.kind.replace("_", " ")),
        layer="harness" if first.kind in HARNESS_KINDS else "prompt",
    )  # fmt: skip


def agent_turn(agents: Sequence[str], loop: int, holding: Collection[str]) -> str | None:
    """B158.17: loop `loop`'s agent: the spec's agents in turn from loop 1, an agent holding
    no candidate class skipped; none when no agent holds one."""
    if not agents:
        return None
    for offset in range(len(agents)):
        agent = agents[(loop - 1 + offset) % len(agents)]
        if agent in holding:
            return agent
    return None


# --- Survey visits in the loop's shapes (B158.19 to B158.21) -------------------------------------

SURVEY: Final = "survey"


def class_journeys(visits: Sequence[VisitRecord]) -> tuple[JourneyRecord, ...]:
    """Survey visits as one-visit journeys, the shape a loop's diagnosis, failure points and
    canaries read; each journey named `survey~<store>~<task>`."""
    return tuple(
        JourneyRecord(
            scenario=SURVEY, journey=f"{SURVEY}~{v.store}~{v.task}", outcome=v.outcome,
            visits=(v,), seconds=v.seconds,
        )
        for v in visits
    )  # fmt: skip


def class_targets(visits: Sequence[VisitRecord]) -> tuple[VisitTarget, ...]:
    """B158.21: survey visits as replay targets: each played alone, without hand-over notes."""
    return tuple(
        VisitTarget(
            scenario=SURVEY, journey="", visit=0, store=v.store, task=v.task, run=v.run,
            episode=v.episode, agent=v.agent,
        )
        for v in visits
    )  # fmt: skip


def canary_verdict(
    changed: Sequence[VisitRecord], unchanged: Sequence[VisitRecord]
) -> tuple[bool, str]:
    """B158.22, B158.23: the canary tasks' replays, paired in order: whether they refuse the
    change (more pairs lost than won) and the words."""
    pairs = list(zip(changed, unchanged, strict=True))
    wins = sum(1 for a, b in pairs if a.outcome == "pass" and b.outcome != "pass")
    losses = sum(1 for a, b in pairs if a.outcome != "pass" and b.outcome == "pass")
    passed_with = sum(1 for v in changed if v.outcome == "pass")
    passed_without = sum(1 for v in unchanged if v.outcome == "pass")
    n = len(pairs)
    said = (
        f"on its canaries: passed {passed_with} of {n} with the change, {passed_without} of {n} "
        f"without (won {wins}, lost {losses})"
    )
    refused = losses > wins
    return refused, f"{said}: not adopted" if refused else said


# --- Design note 159 §8: a replay's record is its grade (B159.6, B159.7) -------------------------

_REPLAY: Final = re.compile(r"-c(\d+)-(.+)-r(\d+)-[0-9a-f]+$")


def candidate_digest(config: LabConfig) -> str:
    """B159.6: eight hex characters of a configuration's content, which a step's replay work
    carries so that a resumed step reads only the replays of the change it measures."""
    return hashlib.sha256(canonical_json(config.model_dump(mode="json")).encode()).hexdigest()[:8]


def replay_episode(work: str, arm: int, place: str, number: int, tag: str) -> str:
    """B159.6: a replay's episode id: its work, its arm (the configuration's position), its
    target's place among the step's targets, the replay's number (the customer's seed) and
    the play's tag."""
    return f"{work}-c{arm}-{place}-r{number}-{tag}"


def replay_key(episode: str, work: str) -> tuple[int, str, int] | None:
    """B159.6: the arm, place and number of a replay's episode id under `work`; none for an
    episode of another work or one that is no replay."""
    head = f"{work}-"
    if not episode.startswith(head):
        return None
    found = _REPLAY.fullmatch(episode[len(work) :])
    if found is None:
        return None
    return int(found.group(1)), found.group(2), int(found.group(3))


# --- Design note 159 §6: the pinned set (B159.3, B159.12 to B159.15) -----------------------------


def pinned_tasks(plays: Sequence[VisitRecord], least: int) -> tuple[str, ...]:
    """B159.12: the tasks passed in at least `least` of their plays, in the plays' order."""
    passed: dict[str, int] = {}
    for visit in plays:
        passed[visit.task] = passed.get(visit.task, 0) + (visit.outcome == "pass")
    return tuple(task for task, count in passed.items() if count >= least)


def pinned_verdict(
    changed: Sequence[VisitRecord], unchanged: Sequence[VisitRecord], margin: float
) -> tuple[bool, str]:
    """B159.3, B159.13, B159.15: the pinned tasks' replays: whether they refuse the change (its
    pass rate more than `margin` below the arm without it) and the words; an empty set judges
    nothing."""
    if not changed or not unchanged:
        return False, "no pinned set"
    passed_with = sum(1 for v in changed if v.outcome == "pass")
    passed_without = sum(1 for v in unchanged if v.outcome == "pass")
    said = (
        f"on its pinned set: passed {passed_with} of {len(changed)} with the change, "
        f"{passed_without} of {len(unchanged)} without"
    )
    refused = passed_with / len(changed) < passed_without / len(unchanged) - margin - 1e-9
    return refused, f"{said}, more than {margin:g} lower: not adopted" if refused else said
