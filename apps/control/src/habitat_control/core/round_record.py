"""A round's record of the episodes its job API ran (design note 072). Pure.

A retried attempt of a round replays what an earlier attempt already ran: an episode request
is answered from the record when an episode with the same key is recorded and this attempt has
not replayed it yet, first come first served, so a learner that asks for the same episode twice
on purpose gets a new one the second time.
"""

from collections.abc import Sequence

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import Value
from habitat_core.events import Layer
from habitat_core.learning import JobRequest
from pydantic import JsonValue

from habitat_control.core.environment import JobEntry


class RecordedJob(Value):
    """A ledger entry as the round records it (note 023): which artefact ran on which task."""

    context: str
    department: str
    task_id: str
    split: str
    proxy: float
    verified: float
    layer: Layer = "context"
    artefact: str = ""
    tokens: int = 0
    # Design note 082: the scorecard's measures, the judges' scores and the variant (V6),
    # kept so a retried attempt's ledger counts them as the first attempt did.
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    seconds: float | None = None
    closed: bool = True
    handed_off: bool = False
    handoff_warranted: bool | None = None
    completion: float | None = None
    quality: float | None = None
    judged: bool = False
    environment: str | None = None


class RecordedEpisode(Value):
    """One episode the round's job API ran: its request's key, its ledger entry, what the
    learner was answered (without the archive, which the run's trajectories hold)."""

    key: str
    job: RecordedJob
    entry: JobEntry
    result: dict[str, JsonValue]
    trajectory: str


def episode_key(request: JobRequest) -> str:
    """The same task, seed, context or profile, variant and tag: the same episode request."""
    return sha256_hex(canonical_json(request.model_dump(mode="json")))


def replay_index(
    recorded: Sequence[RecordedEpisode], replayed: frozenset[int], key: str
) -> int | None:
    """The first recorded episode with this key that this attempt has not replayed yet."""
    return next(
        (i for i, episode in enumerate(recorded) if episode.key == key and i not in replayed),
        None,
    )
