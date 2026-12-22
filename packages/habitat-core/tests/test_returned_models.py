"""`Usage.returned_models`, the model versions the provider returned for a role's calls
(design note 119). It came after archives were recorded: omitted when empty, so a usage
without it dumps exactly as before and every recorded archive keeps its digest."""

import json
from pathlib import Path

from habitat_core.canonical import canonical_json
from habitat_core.episodes import EpisodeArchive, Usage, archive_digest

ROOT = Path(__file__).resolve().parents[3]
TRAJECTORIES = ROOT / "fixtures" / "sample-run" / "trajectories"
# A role's usage as the rollout recorded it before note 119.
RECORDED = {
    "role": "agent.ava.resolve",
    "calls": 2,
    "input_tokens": 5338,
    "output_tokens": 762,
    "cached_input_tokens": 1525,
    "latencies": [0.81, 1.2],
    "throttled": 1,
    "waited": 0.5,
}
VERSIONS = ["gemini-3.5-flash-lite-001", "gemini-3.5-flash-lite-002"]


def test_a_usage_without_returned_models_dumps_exactly_as_before() -> None:
    usage = Usage.model_validate(RECORDED)
    assert usage.returned_models == ()
    assert usage.model_dump(mode="json") == RECORDED
    assert canonical_json(usage.model_dump(mode="json")) == canonical_json(RECORDED)


def test_recorded_archives_keep_their_digests() -> None:
    paths = sorted(TRAJECTORIES.glob("*.json"))
    assert paths
    for path in paths:
        archive = EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8"))
        assert archive.summary is not None
        assert archive.summary.usage
        assert all(usage.returned_models == () for usage in archive.summary.usage)
        assert archive_digest(archive) == f"sha256:{path.stem}"


def test_returned_models_round_trip_in_first_seen_order() -> None:
    usage = Usage.model_validate({**RECORDED, "returned_models": VERSIONS})
    dumped = usage.model_dump(mode="json")
    assert dumped == {**RECORDED, "returned_models": VERSIONS}
    assert Usage.model_validate_json(json.dumps(dumped)) == usage
    assert usage.returned_models == tuple(VERSIONS)
