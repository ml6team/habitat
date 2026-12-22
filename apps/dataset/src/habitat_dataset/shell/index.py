"""Filling the index from the lab's record (design note 159 §2a, B159.31): every graded
episode that has an archive and no row in `harness.interactions` yet gets one row per message
and per tool call. It runs with the tracker's address, which may read the episodes, their
archives and their tool spans and append to the index, and may change nothing in either.
"""

import json
from typing import Any

import psycopg

from habitat_dataset.core.index import Place, ToolSpan, interactions
from habitat_dataset.shell.db import Database, Refusal
from habitat_dataset.shell.load import write_interactions

# The episodes to index, each with its place; the trace id is the steps view's.
_EPISODES = """
SELECT e.run, e.case_id, e.episode, e.step, e.department, e.agent, e.started_at,
       c.process, r.experiment, r.loop, a.body,
       coalesce(
         (SELECT s.trace_id FROM record.spans s
           WHERE s.run = e.run AND s.episode = e.episode
           ORDER BY s.start_time_unix_nano LIMIT 1),
         left(encode(sha256(convert_to(e.run || '/' || e.episode, 'UTF8')), 'hex'), 32)
       )
FROM record.episodes e
JOIN record.archives a ON a.digest = e.archive
LEFT JOIN record.cases c ON c.run = e.run AND c.case_id = e.case_id
LEFT JOIN harness.run_place r ON r.run = e.run
WHERE NOT EXISTS (
  SELECT FROM harness.interactions i WHERE i.run = e.run AND i.episode = e.episode
)
ORDER BY e.run, e.started_seq
"""
_TOOL_SPANS = """
SELECT span_id, tool FROM record.spans
WHERE run = %s AND episode = %s AND call = 'tool' AND tool IS NOT NULL
ORDER BY start_time_unix_nano
"""


def index_episodes(
    database: Database, experiment_run: int | None = None
) -> tuple[tuple[int | None, int], ...]:
    """Index every episode not indexed yet. Returns, per episode read, its loop and the rows
    added; run again it adds nothing. A row's experiment and loop are its run's place
    (`harness.run_place`); the record derives no experiment run, so the one given is stamped
    on the rows of a run that belongs to an experiment."""
    added: list[tuple[int | None, int]] = []
    try:
        with database.connect() as connection, connection.transaction():
            found: list[tuple[Any, ...]] = connection.execute(_EPISODES).fetchall()
            for row in found:
                run, case_id, episode = str(row[0]), str(row[1]), str(row[2])
                spans = [
                    ToolSpan(span_id=str(s[0]), tool=str(s[1]))
                    for s in connection.execute(_TOOL_SPANS, (run, episode)).fetchall()
                ]
                place = Place(
                    run=run, case_id=case_id, episode=episode, trace_id=str(row[11]),
                    at=row[6], step=row[3], department=row[4], agent=row[5], process=row[7],
                    experiment=row[8], loop=row[9],
                    experiment_run=None if row[8] is None else experiment_run,
                )  # fmt: skip
                rows = interactions(json.loads(row[10]), place, spans)
                added.append((row[9], write_interactions(connection, rows)))
    except psycopg.Error as error:
        raise Refusal(f"the record was not indexed: {' '.join(str(error).split())}") from error
    return tuple(added)


def index_record(database: Database) -> tuple[int, int]:
    """Index every episode not indexed yet. Returns the episodes read and the rows added;
    run again it adds nothing."""
    added = index_episodes(database)
    return len(added), sum(rows for _, rows in added)
