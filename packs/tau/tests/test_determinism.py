"""B012.6 for banking: search results carry no wall-clock timing, so a replay matches.

τ's banking search tools append "[Timing: retrieval=1ms, ...]" to every result. τ's own
evaluator never notices, because its replay skips read-only calls; Habitat's grader replays
every call and compares results, so the pack strips the timing.
"""

from pathlib import Path

import pytest
from habitat_core.domain import ToolCall, ToolResult

from habitat_pack_tau.pack import deterministic


def test_the_timing_suffix_is_stripped() -> None:
    raw = ToolResult(call_id="c", content="1. Doc\n   ID: d1\n\n[Timing: retrieval=1ms, total=1ms]")
    assert deterministic(raw).content == "1. Doc\n   ID: d1"
    assert deterministic(ToolResult(call_id="c", content="plain")).content == "plain"


@pytest.mark.tau
def test_b012_6_banking_search_results_are_deterministic(tau_data_dir: Path) -> None:
    from habitat_pack_tau import environment

    pack = environment("banking_knowledge", {})
    state = pack.reset("task_002", 0)
    call = ToolCall(id="c", name="KB_search", arguments={"query": "credit card cash back offers"})
    results = {pack.step(state, call).result.content for _ in range(20)}
    assert len(results) == 1
    assert "[Timing:" not in results.pop()
