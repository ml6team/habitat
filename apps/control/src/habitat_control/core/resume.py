"""What a gate run again can reuse (design note 069). Pure.

A gate names each planned validation episode before it runs: a prefix from the decision it
works towards (agent, layer, candidate, incumbent, models profile, the last decision on the
candidate) and the episode's place in the plan. Run again before deciding, the gate finds
the episodes the log already graded under those names and runs only the rest. Episodes of
learning rounds are never reused: their ids are random, so the gate's validation stays
fresh evidence the learner did not select on.
"""

import hashlib

from habitat_core.canonical import canonical_json
from habitat_core.events import EpisodeGraded, EpisodeStarted, GateDecided, Layer, Log


def last_decision(log: Log, agent: str, layer: Layer, candidate: str) -> int:
    """The seq of the last gate decision on this candidate, or -1."""
    return max(
        (
            e.seq
            for e in log
            if isinstance(e.payload, GateDecided)
            and (e.payload.agent, e.payload.layer, e.payload.candidate) == (agent, layer, candidate)
        ),
        default=-1,
    )


def gate_prefix(
    agent: str, layer: Layer, candidate: str, incumbent: str, profile: str, since: int
) -> str:
    """The name every validation episode of one gate attempt shares."""
    body = canonical_json([agent, layer, candidate, incumbent, profile, since])
    return "gate-" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def planned_prefix(prefix: str, index: int) -> str:
    return f"{prefix}-{index}-"


def graded_by_prefix(log: Log, prefix: str) -> dict[int, str]:
    """For each planned index, the archive of an episode the log graded under its name."""
    started = {
        e.payload.episode_id
        for e in log
        if isinstance(e.payload, EpisodeStarted)
        and e.payload.episode_id is not None
        and e.payload.episode_id.startswith(f"{prefix}-")
    }
    found: dict[int, str] = {}
    for envelope in log:
        payload = envelope.payload
        if not isinstance(payload, EpisodeGraded) or payload.episode_id not in started:
            continue
        index = payload.episode_id.removeprefix(f"{prefix}-").split("-", 1)[0]
        if index.isdigit():
            found.setdefault(int(index), payload.trajectory)
    return found
