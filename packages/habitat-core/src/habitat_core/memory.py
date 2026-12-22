"""The memory stream: importance from the verifier, retrieval, reflection due (note 033). Pure.

Retrieval follows Generative Agents §4.1: recency, importance and relevance, each scaled to
[0, 1] over the candidates and weighted equally. Relevance is lexical here.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping

from .events import Log, MemoryRecorded
from .floor_types import Memory

RECENCY_DECAY = 0.995
REFLECTION_THRESHOLD = 150
HANDOFF_IMPORTANCE = 2
PLAN_IMPORTANCE = 3
_WORD = re.compile(r"[a-z][a-z0-9_]{2,}")
_STOP = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "was", "were", "are", "has",
        "have", "had", "not", "but", "its", "into", "than", "then", "there", "which", "who",
        "what", "when", "where", "how", "now", "need", "needs", "case", "task",
    }
)  # fmt: skip


def expected_pass(passes: int, fails: int) -> float:
    """The posterior mean pass rate under Beta(1 + passes, 1 + fails)."""
    return (1 + passes) / (2 + passes + fails)


def importance(expected: float, passed: bool, handed_off: bool) -> int:
    """The verifier's surprise, on the paper's scale of 1 to 10."""
    surprise = abs((1.0 if passed else 0.0) - expected)
    score = 1 + round(9 * surprise) + (HANDOFF_IMPORTANCE if handed_off else 0)
    return max(1, min(10, score))


def observation_text(
    department: str,
    task_id: str,
    case: str,
    passed: bool,
    failed_checks: tuple[str, ...],
    termination: str,
    handed_off: bool,
) -> str:
    parts = [f"{department} task {task_id} (case {case}): {'passed' if passed else 'failed'}"]
    if not passed and failed_checks:
        parts.append(f"failed checks: {', '.join(failed_checks)}")
    if termination:
        parts.append(f"ended by {termination}")
    if handed_off:
        parts.append("handed off to a person")
    return "; ".join(parts)


def words(text: str) -> Counter[str]:
    return Counter(w for w in _WORD.findall(text.lower()) if w not in _STOP)


def relevance(query: str, text: str) -> float:
    """Cosine similarity of word counts."""
    a, b = words(query), words(text)
    dot = sum(a[w] * b[w] for w in a.keys() & b.keys())
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


def _scaled(values: list[float]) -> list[float]:
    low, high = min(values), max(values)
    if high == low:
        return [1.0 for _ in values] if high > 0 else [0.0 for _ in values]
    return [(v - low) / (high - low) for v in values]


def retrieve(memories: Iterable[Memory], query: str, now: int, k: int) -> tuple[Memory, ...]:
    """The k memories with the highest equal-weighted recency, importance and relevance.
    `now` and memory minutes are simulated clock minutes; ties go to the newer memory."""
    found = list(memories)
    if not found or k <= 0:
        return ()
    recency = _scaled([RECENCY_DECAY ** max(0.0, (now - m.minute) / 60) for m in found])
    weight = _scaled([m.importance / 10 for m in found])
    fit = _scaled([relevance(query, m.text) for m in found])
    scored = sorted(
        zip(found, recency, weight, fit, strict=True),
        key=lambda item: (-(item[1] + item[2] + item[3]), -item[0].minute, item[0].id),
    )
    return tuple(m for m, *_ in scored[:k])


def streams(log: Log) -> Mapping[str, tuple[Memory, ...]]:
    """Every agent's memories in the order they were recorded."""
    found: dict[str, list[Memory]] = {}
    for envelope in log:
        if isinstance(envelope.payload, MemoryRecorded):
            found.setdefault(envelope.payload.agent, []).append(envelope.payload.memory)
    return {agent: tuple(memories) for agent, memories in found.items()}


def importance_since(memories: Iterable[Memory], since: int | None) -> int:
    """Summed importance of memories at or after clock minute `since` (all when None)."""
    return sum(m.importance for m in memories if since is None or m.minute >= since)


def reflection_due(memories: Iterable[Memory], since: int | None) -> bool:
    return importance_since(memories, since) >= REFLECTION_THRESHOLD
