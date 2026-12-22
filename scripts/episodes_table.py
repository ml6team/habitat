# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A Markdown table of a run's graded episodes: outcome, effort, tokens and wall-clock.

    uv run --script scripts/episodes_table.py runs/<run>

Wall-clock is the time between the episode's `EpisodeStarted` and `EpisodeGraded` events,
so it includes the customer simulator, the agent, the env runtime and grading.
"""

import json
import sys
from datetime import datetime
from pathlib import Path


def events(run: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in (run / "events.jsonl").read_text().splitlines() if line]


def seconds(start: str, end: str) -> float:
    parse = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
    return (parse(end) - parse(start)).total_seconds()


def rows(run: Path) -> list[str]:
    started: dict[tuple[str, str, str], str] = {}
    lines: list[str] = []
    for event in events(run):
        payload = event["payload"]
        assert isinstance(payload, dict)
        key = (payload.get("agent"), payload.get("department"), payload.get("task_id"))
        if payload["type"] == "EpisodeStarted":
            started[key] = str(event["at"])  # type: ignore[index]
        if payload["type"] != "EpisodeGraded":
            continue
        name = str(payload["trajectory"]).removeprefix("sha256:") + ".json"
        archive = json.loads((run / "trajectories" / name).read_text())
        summary = archive.get("summary") or {}
        usage = summary.get("usage") or []
        tokens_in = sum(u["input_tokens"] for u in usage)
        tokens_out = sum(u["output_tokens"] for u in usage)
        wall = seconds(started[key], str(event["at"])) if key in started else float("nan")  # type: ignore[index]
        checks = ", ".join(
            f"{c['name']} {'pass' if c['passed'] else 'fail'}" for c in payload["checks"]
        )
        task = str(payload["task_id"])
        cells = (
            payload["department"],
            f"`{task if len(task) <= 28 else task[:25] + '...'}`",
            payload["agent"],
            payload["outcome"],
            checks or "-",
            payload["termination"],
            summary.get("steps", "-"),
            summary.get("tool_calls", "-"),
            len(archive["record"]["transcript"]),
            f"{tokens_in:,}",
            f"{tokens_out:,}",
            f"{wall:.0f}",
        )
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return lines


HEADER = (
    "Department", "Task", "Agent", "Outcome", "Gated checks", "Termination", "Steps",
    "Tool calls", "Turns", "Tokens in", "Tokens out", "Wall-clock s",
)  # fmt: skip


def main() -> int:
    run = Path(sys.argv[1])
    print("| " + " | ".join(HEADER) + " |")
    print("|" + "---|" * len(HEADER))
    for line in rows(run):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
