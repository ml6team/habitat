"""Rows the `docker` tests seed a lab's record with, as the administrator: episodes on a
learning task, a held-out task and a task with no partition, with their spans and archives."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from habitat_dataset.core.index import Interaction, Place, ToolSpan, interactions

from .pg import Environment

RUN = "run-1"
DEPARTMENT = "desk"
AT = datetime(2026, 11, 3, 9, 0, tzinfo=UTC)
# task -> its partition, none for a task control assigned to neither.
TASKS: dict[str, str | None] = {"t-learn": "learning", "t-held": "held_out", "t-none": None}


def episode_of(task: str) -> str:
    return f"ep-{task}"


def trace_of(episode: str, run: str = RUN) -> str:
    """Note 150 §4: the first 32 hex characters of the SHA-256 of `<run>/<episode>`."""
    return hashlib.sha256(f"{run}/{episode}".encode()).hexdigest()[:32]


def archive(task: str) -> dict[str, Any]:
    return {
        "episode_id": episode_of(task),
        "agent": "ava",
        "record": {
            "transcript": [
                {"kind": "message", "role": "customer", "content": f"Where is my parcel {task}?"},
                {"kind": "call", "id": "c1", "name": "find_parcel", "side": "agent",
                 "arguments": {"task": task}},
                {"kind": "result", "call_id": "c1", "content": "in transit", "error": False},
                {"kind": "message", "role": "agent", "content": f"Parcel {task} is in transit."},
            ],
            "calls": [],
        },
    }  # fmt: skip


def place(task: str, case: str | None = None, step: int = 0) -> Place:
    episode = episode_of(task)
    return Place(
        run=RUN, case_id=case or episode, episode=episode, trace_id=trace_of(episode), at=AT,
        step=step, department=DEPARTMENT, agent="ava", experiment="exp", experiment_run=1, loop=1,
    )  # fmt: skip


def rows_of(task: str, case: str | None = None, step: int = 0) -> tuple[Interaction, ...]:
    return interactions(
        archive(task), place(task, case, step), [ToolSpan(f"{task}-tool"[:16], "find_parcel")]
    )


def _attributes(pairs: dict[str, str]) -> Jsonb:
    return Jsonb([{"key": k, "value": {"stringValue": v}} for k, v in pairs.items()])


def seed_episode(
    connection: Any, task: str, outcome: str, case: str | None = None, step: int = 0
) -> None:
    """One graded episode on a task, with a model span and a tool span of its trace."""
    episode = episode_of(task)
    case_id = case or episode
    connection.execute(
        "INSERT INTO record.cases (run, case_id, opened_seq, opened_at, closed_at, outcome) "
        "VALUES (%s, %s, 0, %s, %s, %s) ON CONFLICT DO NOTHING",
        (RUN, case_id, AT, AT + timedelta(seconds=60), "right" if outcome == "pass" else "wrong"),
    )
    connection.execute(
        "INSERT INTO record.episodes (run, episode, case_id, step, agent, department, task, "
        "split, started_seq, started_at, ended_at, outcome) "
        "VALUES (%s, %s, %s, %s, 'ava', %s, %s, 'train', 0, %s, %s, %s)",
        (RUN, episode, case_id, step, DEPARTMENT, task, AT, AT + timedelta(seconds=60), outcome),
    )
    start = int(AT.timestamp()) * 1_000_000_000
    for number, (call, span, attributes) in enumerate(
        (
            ("model", f"{task}-model"[:16], {
                "gen_ai.operation.name": "chat",
                "gen_ai.input.messages": f"Where is my parcel {task}?",
                "gen_ai.output.messages": f"Parcel {task} is in transit.",
            }),
            ("tool", f"{task}-tool"[:16], {
                "gen_ai.tool.name": "find_parcel",
                "gen_ai.tool.call.arguments": f'{{"task": "{task}"}}',
                "gen_ai.tool.call.result": "in transit",
            }),
        )
    ):  # fmt: skip
        connection.execute(
            "INSERT INTO record.spans (trace_id, span_id, name, kind, start_time_unix_nano, "
            "end_time_unix_nano, attributes, resource, scope, started_at, run, episode, case_id, "
            "role, call, tool, input_tokens, output_tokens) VALUES "
            "(%s, %s, %s, 1, %s, %s, %s, '{}', '{}', %s, %s, %s, %s, 'agent.ava.resolve', %s, "
            "%s, 100, 20)",
            (
                trace_of(episode), span, call, start + number * 1_000_000_000,
                start + (number + 1) * 1_000_000_000, _attributes(attributes), AT, RUN, episode,
                case_id, call, "find_parcel" if call == "tool" else None,
            ),
        )  # fmt: skip


def seed_run(environment: Environment) -> None:
    """The run and the partitions of `TASKS`."""
    with environment.connect() as connection:
        connection.execute("INSERT INTO record.runs (run) VALUES (%s)", (RUN,))
        for task, part in TASKS.items():
            if part is not None:
                connection.execute(
                    "INSERT INTO harness.partitions (subject_kind, subject, department, part, "
                    "assigned_seq) VALUES ('task', %s, %s, %s, 0)",
                    (task, DEPARTMENT, part),
                )
