"""States pinned before design note 090: what every τ task's probe trajectory produces.

A probe trajectory is a task's reset, a call to a tool that does not exist, every gold call
in order, and the first gold call again. For each it folds the reset's digest and content,
then every step's result, error flag, digest and content into one fingerprint per task, so
a change to how the pack serializes or hashes state shows up as a task whose fingerprint
moved. Each trajectory is stepped forward from its own reset, as a session and the grader's
replay step it: every step on the environment the previous step left.

    TAU2_DATA_DIR=.vendor/tau2-bench/data uv run --frozen --project packs/tau \\
        python tests/pinned.py > tests/fixtures/pinned-states.json

Regenerate it only with code whose results are known to be right: the file is the record
of what the pack returned before note 090's changes.
"""

import hashlib
import json
import sys
from typing import Any

from habitat_core.domain import EnvState, ToolCall

DOMAINS = ("retail", "telecom", "airline", "banking_knowledge")
UNKNOWN = ToolCall(id="probe-unknown", name="no_such_tool", arguments={})


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def probe_calls(gold: tuple[ToolCall, ...]) -> tuple[ToolCall, ...]:
    again = (gold[0].model_copy(update={"id": "probe-again"}),) if gold else ()
    return (UNKNOWN, *gold, *again)


def fingerprint(pack: Any, task_id: str, calls: tuple[ToolCall, ...]) -> dict[str, Any]:
    """One task's trajectory folded into a fingerprint."""
    folded = hashlib.sha256()
    state: EnvState = pack.reset(task_id, 0)
    folded.update(f"{state.digest}|{sha(state.content)}\n".encode())
    for call in calls:
        stepped = pack.step(state, call)
        result = stepped.result
        folded.update(
            f"{sha(result.content)}|{result.error}|{stepped.state.digest}|"
            f"{sha(stepped.state.content)}\n".encode()
        )
        state = stepped.state
    return {"steps": len(calls), "final": state.digest, "fingerprint": folded.hexdigest()}


def pinned(domain: str) -> dict[str, dict[str, Any]]:
    from habitat_pack_tau import environment, evaluation

    pack = environment(domain, {})
    suite = evaluation(pack)
    return {
        info.id: fingerprint(pack, info.id, probe_calls(suite.gold(info.id)))
        for info in pack.catalogue()
    }


def main() -> None:
    found = {domain: pinned(domain) for domain in DOMAINS}
    json.dump({"version": 0, "domains": found}, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
