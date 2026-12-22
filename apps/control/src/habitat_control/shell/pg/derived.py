"""The record's derived tables (design note 150 §3): `episodes`, `cases` and
`experiment_runs`, written in the transaction of the append they are computed from and
rebuildable from the log alone.

`apply` is the one way a row is derived: an append calls it for each envelope it inserts, and
`rebuild` empties a run's rows and calls it for every envelope of the run in order, so the
two cannot differ (B150.30). The rules are note 150 §1's, the same `habitat_core.record`
reads a log by.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, cast

from habitat_core.classes import base_task
from habitat_core.events import (
    AgentLoopFinished,
    CaseHandedOff,
    ChangeSetRecorded,
    CheckPlayed,
    DiagnosisRecorded,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentRunEnded,
    ExperimentRunStarted,
    JourneyCompleted,
    JourneyStarted,
    LabStopped,
    LoopContinued,
    MoveMade,
    PartitionsAssigned,
    PlanRecorded,
    ResultRecorded,
    ReviewRecorded,
    ScenariosRan,
    StrategyRevised,
    VisitsReplayed,
)
from habitat_core.harness_clock import Tick, loop_clock, up_to_mark
from habitat_core.harness_records import MOVES
from habitat_core.record import ExperimentRun, Part, journey_case
from psycopg.types.json import Jsonb

from habitat_control.shell.pg.database import Connection

# The event types an experiment's runs are read from (`habitat_core.record.experiment_runs`).
EXPERIMENT_TYPES = ("ExperimentStarted", "ScenariosRan", "ComparisonRegistered")
# A case's outcome from a grade: the map's words (note 150 §6). A tampered episode is wrong;
# one the grader could not grade is not verified.
CASE_OUTCOME = {"pass": "right", "fail": "wrong", "tamper": "wrong", "ungradable": "not_verified"}
_WORSE = {"right": 0, "not_verified": 1, "wrong": 2}


def _episode_case(connection: Connection, run: str, episode: str) -> str | None:
    row = connection.execute(
        "SELECT case_id FROM record.episodes WHERE run = %s AND episode = %s", (run, episode)
    ).fetchone()
    return str(row[0]) if row else None


def _latest_journey(connection: Connection, run: str, journey: str, before: int) -> int | None:
    row = connection.execute(
        "SELECT max(seq) FROM record.events WHERE type = 'JourneyStarted' AND run = %s "
        "AND seq < %s AND payload->>'journey' = %s",
        (run, before, journey),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _started(connection: Connection, envelope: Envelope, payload: EpisodeStarted) -> None:
    run, seq = envelope.run, envelope.seq
    episode = payload.episode_id or f"seq-{seq}"
    if payload.case is not None:
        case = payload.case
    else:
        opened = (
            _latest_journey(connection, run, payload.journey, seq)
            if payload.journey is not None
            else None
        )
        case = (
            journey_case(payload.journey, opened)
            if payload.journey is not None and opened is not None
            else episode
        )
    connection.execute(
        "INSERT INTO record.cases (run, case_id, journey, title, opened_seq, opened_at) "
        "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (run, case, payload.journey, payload.title, seq, envelope.at),
    )
    # A session id is unique where present; a second episode naming one keeps none, so a
    # derived index never refuses an append.
    connection.execute(
        "INSERT INTO record.episodes (run, episode, case_id, step, session_id, agent, "
        "department, task, split, journey, title, started_seq, started_at) "
        "SELECT %s, %s, %s, "
        "(SELECT count(*) FROM record.episodes WHERE run = %s AND case_id = %s), "
        "CASE WHEN EXISTS (SELECT FROM record.episodes WHERE session_id = %s) THEN NULL "
        "ELSE %s END, %s, %s, %s, %s, %s, %s, %s, %s ON CONFLICT DO NOTHING",
        (
            run, episode, case, run, case, payload.session, payload.session, payload.agent,
            payload.department, payload.task_id, payload.split, payload.journey, payload.title,
            seq, envelope.at,
        ),
    )  # fmt: skip


def _graded(connection: Connection, envelope: Envelope, payload: EpisodeGraded) -> None:
    run = envelope.run
    located = Jsonb(payload.located.model_dump(mode="json")) if payload.located else None
    connection.execute(
        "UPDATE record.episodes SET graded_seq = %s, outcome = %s, located = %s, archive = %s, "
        "termination = %s WHERE run = %s AND episode = %s",
        (
            envelope.seq, payload.outcome, located, payload.trajectory, payload.termination,
            run, payload.episode_id,
        ),
    )  # fmt: skip
    case = _episode_case(connection, run, payload.episode_id)
    if case is None:
        return
    # A journey's case closes with its journey; any other with its latest grade, and stays
    # wrong once a step was.
    row = connection.execute(
        "SELECT process, outcome FROM record.cases WHERE run = %s AND case_id = %s", (run, case)
    ).fetchone()
    if row is None or row[0] is not None:
        return
    found = CASE_OUTCOME[payload.outcome]
    held = cast(str | None, row[1])
    outcome = found if held is None or _WORSE[found] >= _WORSE.get(held, 0) else held
    connection.execute(
        "UPDATE record.cases SET closed_at = %s, outcome = %s WHERE run = %s AND case_id = %s",
        (envelope.at, outcome, run, case),
    )


def _played_as(connection: Connection, envelope: Envelope, payload: ScenariosRan) -> None:
    """A run of the processes names what its own cases were played as; a loop's start cites
    cases of another run, which keep what that run called them."""
    data = payload.model_dump(mode="json")
    journeys = cast(list[dict[str, Any]], data.get("journeys") or [])
    episodes = [
        str(visit["episode"])
        for journey in journeys
        for visit in cast(list[dict[str, Any]], journey.get("visits") or [])
        if visit.get("episode") and visit.get("run") in (None, envelope.run)
    ]
    if episodes:
        connection.execute(
            "UPDATE record.cases SET played_as = %s WHERE run = %s AND case_id IN "
            "(SELECT case_id FROM record.episodes WHERE run = %s AND episode = ANY(%s))",
            (payload.purpose, envelope.run, envelope.run, episodes),
        )


def apply(connection: Connection, envelope: Envelope) -> None:
    """Derive this envelope's rows. The envelope's own row is already in `events`."""
    run, seq, payload = envelope.run, envelope.seq, envelope.payload
    if isinstance(payload, JourneyStarted):
        connection.execute(
            "INSERT INTO record.cases (run, case_id, process, journey, title, opened_seq, "
            "opened_at) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (
                run, journey_case(payload.journey, seq), payload.template, payload.journey,
                payload.title, seq, envelope.at,
            ),
        )  # fmt: skip
    elif isinstance(payload, EpisodeStarted):
        _started(connection, envelope, payload)
    elif isinstance(payload, EpisodeGraded):
        _graded(connection, envelope, payload)
    elif isinstance(payload, EpisodeCompleted):
        if payload.episode_id is not None:
            connection.execute(
                "UPDATE record.episodes SET ended_seq = %s, ended_at = %s "
                "WHERE run = %s AND episode = %s",
                (seq, envelope.at, run, payload.episode_id),
            )
    elif isinstance(payload, JourneyCompleted):
        opened = _latest_journey(connection, run, payload.journey, seq)
        if opened is not None:
            connection.execute(
                "UPDATE record.cases SET closed_at = %s, outcome = %s "
                "WHERE run = %s AND case_id = %s",
                (
                    envelope.at,
                    CASE_OUTCOME[payload.outcome],
                    run,
                    journey_case(payload.journey, opened),
                ),
            )
    elif isinstance(payload, CaseHandedOff):
        case = payload.case or (
            _episode_case(connection, run, payload.episode_id) if payload.episode_id else None
        )
        if case is not None:
            connection.execute(
                "UPDATE record.cases SET to_person = true WHERE run = %s AND case_id = %s",
                (run, case),
            )
    elif isinstance(payload, ScenariosRan):
        _played_as(connection, envelope, payload)
    elif isinstance(payload, PartitionsAssigned):
        # Design note 159 §2 (B159.30): a subject keeps the part it was first given.
        for row in payload.rows:
            connection.execute(
                "INSERT INTO harness.partitions (subject_kind, subject, department, part, "
                "assigned_seq) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (row.subject_kind, row.subject, row.department, row.part, seq),
            )
    elif isinstance(payload, DiagnosisRecorded):
        _diagnosed(connection, envelope, payload)
    elif isinstance(payload, PlanRecorded):
        _record(
            connection, envelope, payload.record, "plan", payload.experiment,
            payload.experiment_run, payload.loop, payload.answers, payload.plan,
        )  # fmt: skip
    elif isinstance(payload, ChangeSetRecorded):
        _record(
            connection, envelope, payload.record, "change_set", payload.experiment,
            payload.experiment_run, payload.loop, payload.answers, payload.change_set,
            agent=payload.change_set.agent,
        )  # fmt: skip
    elif isinstance(payload, ResultRecorded):
        found = payload.result
        _record(
            connection, envelope, payload.record, "result", payload.experiment,
            payload.experiment_run, payload.loop,
            tuple(r for r in (found.change_set, found.plan, found.diagnosis) if r)[:1],
            found, verdict=found.verdict,
        )  # fmt: skip
        _experiment_run(connection, payload.experiment, payload.experiment_run)
    elif isinstance(payload, MoveMade):
        _moved(connection, envelope, payload)
    elif isinstance(payload, ReviewRecorded):
        # Steps 4 and 5 (B159.92): a review is a record that answers what it reviewed.
        _record(
            connection, envelope, payload.record, "review", payload.experiment,
            payload.experiment_run, payload.loop, payload.answers, payload.review,
            verdict=payload.review.verdict,
        )  # fmt: skip
    elif isinstance(payload, ExperimentRunStarted | ExperimentRunEnded | StrategyRevised):
        # B159.95, B159.97: the experiment run's strategy and why it ended, on its row.
        _experiment_run(connection, payload.experiment, payload.experiment_run)
    elif isinstance(payload, VisitsReplayed) and payload.purpose in ("held_out", "confirmation"):
        _used(connection, payload)
    elif isinstance(payload, LoopContinued | AgentLoopFinished | LabStopped | CheckPlayed):
        # B159.110: a continuation, a loop's end and a run's stop move the clock of the
        # experiment runs the run's moves belong to. Design note 162 (B162.17): so does a
        # check of the processes, which also decides which gains are verified.
        _clocked(connection, envelope.run)


# In step 3 an experiment has one experiment run, numbered 1, on strategy 0 (the fixed order).
EXPERIMENT_RUN = 1
STRATEGY = 0
# Under the lab agent (steps 4 and 5) a loop's moves are numbered from 1 and a loop makes
# fewer than this many, so `(loop - 1) * LAB_SPAN + number` orders an experiment run's moves.
LAB_SPAN = 1000


def _record(
    connection: Connection,
    envelope: Envelope,
    record: str,
    kind: str,
    experiment: str,
    experiment_run: int,
    loop: int,
    answers: Sequence[str],
    body: Any,
    *,
    agent: str | None = None,
    verdict: str | None = None,
) -> None:
    """Design note 159, step 3 (B159.73): a plan, a change set or a result is a row of
    `harness.records` with the records it answers: a plan its diagnosis, a change set its
    plan, a result its change set (its plan or its diagnosis when it has none)."""
    connection.execute(
        "INSERT INTO harness.records (record, kind, experiment, experiment_run, loop, answers, "
        "agent, verdict, body, run, seq) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (record) DO UPDATE SET body = EXCLUDED.body, run = EXCLUDED.run, "
        "seq = EXCLUDED.seq",
        (
            record, kind, experiment, experiment_run, loop, list(answers), agent, verdict,
            Jsonb(body.model_dump(mode="json")), envelope.run, envelope.seq,
        ),
    )  # fmt: skip


def _experiment_of(connection: Connection, run: str) -> str:
    """The experiment a run's moves belong to: the one the run is a loop of, else the one
    its records name, else the run itself."""
    row = (
        connection.execute(
            "SELECT experiment FROM record.experiment_runs WHERE run = %s "
            "ORDER BY (part = 'loop') DESC, experiment LIMIT 1",
            (run,),
        ).fetchone()
        or connection.execute(
            "SELECT experiment FROM harness.records WHERE run = %s ORDER BY seq LIMIT 1", (run,)
        ).fetchone()
    )
    return str(row[0]) if row and row[0] is not None else run


def _moved(connection: Connection, envelope: Envelope, payload: MoveMade) -> None:
    """B159.73: a move is a row of `harness.moves`, numbered through the experiment run: a
    loop's moves follow the loop before's."""
    move = payload.move
    experiment = _experiment_of(connection, envelope.run)
    arguments: dict[str, Any] = {
        "loop": payload.loop, "number": move.number, "skipped": move.skipped,
        "episodes": move.episodes, "error": move.error, "text": move.text,
    }  # fmt: skip
    # Steps 4 and 5 (B159.90): a move of the lab agent's experiment run, with the arguments
    # it chose and what choosing took; a refused move with why, a move made in its place
    # with its error. A move of the fixed order holds none of these and is numbered as before.
    lab = payload.experiment_run is not None
    experiment_run = payload.experiment_run or EXPERIMENT_RUN
    number = (payload.loop - 1) * (LAB_SPAN if lab else len(MOVES)) + move.number
    if lab:
        arguments["arguments"] = dict(move.arguments)
        chose = {
            "refused": move.refused, "fallback": move.fallback,
            "chosen_seconds": move.chosen_seconds, "chosen_tokens": move.chosen_tokens,
        }  # fmt: skip
        arguments.update({name: value for name, value in chose.items() if value is not None})
        if move.refused_proposals:
            # B160.71: what the lab server refused before this move was chosen.
            arguments["refused_proposals"] = list(move.refused_proposals)
    connection.execute(
        "INSERT INTO harness.moves (experiment, experiment_run, move, tool, reason, arguments, "
        "result, run, seq, seconds, tokens) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (experiment, experiment_run, move) DO UPDATE SET tool = EXCLUDED.tool, "
        "reason = EXCLUDED.reason, arguments = EXCLUDED.arguments, result = EXCLUDED.result, "
        "run = EXCLUDED.run, seq = EXCLUDED.seq, seconds = EXCLUDED.seconds, "
        "tokens = EXCLUDED.tokens",
        (
            experiment, experiment_run, number, move.tool, move.reason, Jsonb(arguments),
            move.record, envelope.run, envelope.seq, move.seconds + (move.chosen_seconds or 0),
            move.tokens + (move.chosen_tokens or 0),
        ),
    )  # fmt: skip
    _experiment_run(connection, experiment, experiment_run)


def _clocked(connection: Connection, run: str) -> None:
    """The rows of the experiment runs a run's moves belong to, written again."""
    found = connection.execute(
        "SELECT DISTINCT experiment, experiment_run FROM harness.moves WHERE run = %s", (run,)
    ).fetchall()
    for experiment, experiment_run in cast(list[tuple[str, int]], found):
        _experiment_run(connection, experiment, experiment_run)


def run_clock(
    loops: Mapping[str, Sequence[Tick]],
) -> tuple[datetime | None, datetime | None, float]:
    """Design note 159, "The clock of a loop" (B159.110): an experiment run's clock from its
    loops' events, each loop read up to its latest move, continuation, end or stop: its first
    loop's first event, the latest of those events, and the hours its loops worked (stopped
    time is in neither a stage nor these hours, B159.103). Pure."""
    clocks = [c for c in (loop_clock(up_to_mark(events)) for events in loops.values()) if c]
    if not clocks:
        return None, None, 0.0
    return (
        min(c.started for c in clocks),
        max(c.ended for c in clocks),
        sum(c.work_seconds for c in clocks) / 3600,
    )


def _run_clock(
    connection: Connection, experiment: str, experiment_run: int
) -> tuple[datetime | None, datetime | None, float]:
    """`run_clock` of the experiment run's loops: the runs its moves were recorded in, each
    with what the clock reads of its events."""
    rows = connection.execute(
        "SELECT e.run, e.at, e.type, e.payload->'move'->>'tool', "
        "(e.payload->'move'->>'chosen_seconds')::double precision, "
        "CASE WHEN e.type = 'LoopContinued' "
        "THEN (e.payload->>'stopped_seconds')::double precision END, "
        "CASE WHEN e.type = 'ScenariosRan' THEN e.payload->>'purpose' END "
        "FROM record.events e WHERE e.run IN (SELECT DISTINCT m.run FROM harness.moves m "
        "WHERE m.experiment = %s AND m.experiment_run = %s) ORDER BY e.run, e.seq",
        (experiment, experiment_run),
    ).fetchall()
    loops: dict[str, list[Tick]] = {}
    for run, at, kind, tool, chosen, stopped, purpose in rows:
        loops.setdefault(str(run), []).append(
            Tick(
                at=at, type=str(kind), tool=tool, chosen_seconds=chosen,
                stopped_seconds=stopped, purpose=purpose,
            )
        )  # fmt: skip
    return run_clock(loops)


def _experiment_run(connection: Connection, experiment: str, experiment_run: int) -> None:
    """B159.73: the experiment run's row, computed whole from its moves and its results: its
    loops, the points its adopted results gained on held-out cases and its moves' tokens.
    B159.110: its hours are its loops' working time by their clocks, from its first loop's
    first event to the latest move, continuation, end or stop the record holds; no move's own
    seconds are summed. B159.95, B159.97: the strategy it ran on is the latest version its
    events name (`ExperimentRunStarted`, `StrategyRevised`), 0 in the fixed order; why it
    ended is its `ExperimentRunEnded`'s reason."""
    started, ended, hours = _run_clock(connection, experiment, experiment_run)
    named = (
        "FROM record.events x WHERE x.payload->>'experiment' = %(experiment)s "
        "AND x.payload->>'experiment_run' = %(run)s::text AND x.type"
    )
    connection.execute(
        "INSERT INTO harness.experiment_runs (experiment, experiment_run, strategy, started_at, "
        "ended_at, loops, gain_points, hours, tokens, ended_because) "
        "SELECT %(experiment)s, %(run)s, "
        "coalesce((SELECT max((x.payload->'strategy'->>'version')::integer) "
        f"{named} IN ('ExperimentRunStarted', 'StrategyRevised')), %(strategy)s), "
        "%(started)s, %(ended)s, "
        "count(DISTINCT (m.arguments->>'loop')::integer), "
        "coalesce((SELECT sum((r.body->>'gain_points')::double precision) "
        "FROM harness.records r WHERE r.kind = 'result' AND r.verdict = 'adopted' "
        "AND r.experiment = %(experiment)s AND r.experiment_run = %(run)s "
        # Design note 162 §6 (B162.14, B162.16, B162.17): verified is said of checked gains
        # only: a provisional adoption counts once a check covered it, and never once a
        # check reverted it.
        "AND NOT EXISTS (SELECT 1 FROM record.events c WHERE c.type = 'CheckPlayed' "
        "AND c.payload->>'experiment' = %(experiment)s "
        "AND c.payload->'reverted' @> to_jsonb(r.loop)) "
        "AND (NOT coalesce((r.body->>'provisional')::boolean, false) "
        "OR EXISTS (SELECT 1 FROM record.events c WHERE c.type = 'CheckPlayed' "
        "AND c.payload->>'experiment' = %(experiment)s "
        "AND c.payload->'checked' @> to_jsonb(r.loop)))), 0), "
        "%(hours)s, coalesce(sum(m.tokens), 0)::bigint, "
        f"(SELECT x.payload->>'reason' {named} = 'ExperimentRunEnded' ORDER BY x.seq DESC LIMIT 1) "
        "FROM harness.moves m "
        "WHERE m.experiment = %(experiment)s AND m.experiment_run = %(run)s "
        "HAVING count(*) > 0 "
        "ON CONFLICT (experiment, experiment_run) DO UPDATE SET "
        "strategy = EXCLUDED.strategy, ended_because = EXCLUDED.ended_because, "
        "started_at = EXCLUDED.started_at, ended_at = EXCLUDED.ended_at, loops = EXCLUDED.loops, "
        "gain_points = EXCLUDED.gain_points, hours = EXCLUDED.hours, tokens = EXCLUDED.tokens",
        {
            "experiment": experiment,
            "run": experiment_run,
            "strategy": STRATEGY,
            "started": started,
            "ended": ended,
            "hours": hours,
        },
    )


def _used(connection: Connection, payload: VisitsReplayed) -> None:
    """B159.68: the uses of each held-out task a replay measured: how many held-out replays
    in the record name it, counted from the events, so a run rebuilt counts each once.
    Design note 170 (B170.20): a confirmation's replays are uses too."""
    for store, task in {(t.store, t.task) for t in payload.targets}:
        connection.execute(
            "UPDATE harness.partitions p SET uses = ("
            "SELECT count(*) FROM record.events e, jsonb_array_elements(e.payload->'targets') t "
            "WHERE e.type = 'VisitsReplayed' "
            "AND e.payload->>'purpose' IN ('held_out', 'confirmation') "
            "AND t->>'task' = %(task)s AND t->>'store' = %(store)s) "
            "WHERE p.subject_kind = 'task' AND p.part = 'held_out' "
            "AND p.subject = %(base)s AND p.department = %(store)s",
            {"task": task, "store": store, "base": base_task(task)},
        )


def _diagnosed(connection: Connection, envelope: Envelope, payload: DiagnosisRecorded) -> None:
    """Design note 159 §3 (B159.35, B159.36): a diagnosis is a row of `harness.records`; the
    event that carries its counts replaces the row's body."""
    found = payload.diagnosis
    body = payload.model_dump(mode="json", exclude={"type", "record"})
    connection.execute(
        "INSERT INTO harness.records (record, kind, experiment, experiment_run, loop, "
        "department, agent, lever, class_query, body, run, seq) "
        "VALUES (%s, 'diagnosis', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (record) DO UPDATE SET body = EXCLUDED.body, seq = EXCLUDED.seq",
        (
            payload.record, payload.experiment, payload.experiment_run, payload.loop,
            found.department, found.agent, found.lever, found.class_query, Jsonb(body),
            envelope.run, envelope.seq,
        ),
    )  # fmt: skip


def touches_experiments(envelope: Envelope) -> bool:
    """Whether the envelope can change `experiment_runs`: one of the types they are read
    from, or a run's first event, which may make it the source a loop already cites."""
    return envelope.seq == 0 or envelope.payload.type in EXPERIMENT_TYPES


def experiment_rows(
    facts: Iterable[tuple[str, str, str | None, int | None, str | None]], runs: Sequence[str]
) -> tuple[ExperimentRun, ...]:
    """`habitat_core.record.experiment_runs`, from what the three event types say: per event
    its run, type, experiment, seed and source, in order of run and seq. Pure."""
    started: dict[str, tuple[str, int]] = {}
    proofs: set[str] = set()
    loops: set[str] = set()
    sources: dict[str, list[str]] = {}
    for run, kind, experiment, seed, source in facts:
        if kind == "ExperimentStarted" and run not in started and experiment is not None:
            started[run] = (experiment, seed or 0)
        elif kind == "ComparisonRegistered":
            proofs.add(run)
        elif kind == "ScenariosRan":
            loops.add(run)
            if source is not None:
                sources.setdefault(run, []).append(source)
    rows: dict[tuple[str, str], ExperimentRun] = {}
    for run, (experiment, seed) in started.items():
        part: Part = "proof" if run in proofs else "loop" if run in loops else "other"
        position = seed + 1 if part == "loop" else seed
        rows[(experiment, run)] = ExperimentRun(
            experiment=experiment, run=run, part=part, position=position
        )
    known = set(runs)
    for (experiment, run), row in tuple(rows.items()):
        if row.part != "loop":
            continue
        for source in sources.get(run, ()):
            if source in known and source not in started:
                rows.setdefault(
                    (experiment, source),
                    ExperimentRun(experiment=experiment, run=source, part="baseline", position=0),
                )
    return tuple(sorted(rows.values(), key=experiment_order))


_PART_ORDER: dict[str, int] = {"baseline": 0, "loop": 1, "proof": 2, "other": 3}


def experiment_order(row: ExperimentRun) -> tuple[str, int, int, str]:
    return (row.experiment, _PART_ORDER[row.part], row.position, row.run)


def refresh_experiments(connection: Connection) -> None:
    """Write `experiment_runs` again from the events it is read from. The table is small and
    the events few (a handful per run), so it is computed whole, under the table's lock."""
    connection.execute("LOCK TABLE record.experiment_runs IN SHARE ROW EXCLUSIVE MODE")
    facts = connection.execute(
        "SELECT run, type, payload->>'experiment', (payload->>'seed')::integer, "
        "payload->>'source' FROM record.events WHERE type = ANY(%s) ORDER BY run, seq",
        (list(EXPERIMENT_TYPES),),
    ).fetchall()
    runs = [str(row[0]) for row in connection.execute("SELECT run FROM record.runs").fetchall()]
    rows = experiment_rows(
        ((str(r[0]), str(r[1]), r[2], r[3], r[4]) for r in facts),
        runs,
    )
    connection.execute("DELETE FROM record.experiment_runs")
    for row in rows:
        connection.execute(
            "INSERT INTO record.experiment_runs (experiment, run, part, position) "
            "VALUES (%s, %s, %s, %s)",
            (row.experiment, row.run, row.part, row.position),
        )


def rebuild(connection: Connection, run: str, log: Iterable[Envelope]) -> None:
    """Empty the run's derived rows and derive them again from its log, in order."""
    connection.execute("DELETE FROM record.episodes WHERE run = %s", (run,))
    connection.execute("DELETE FROM record.cases WHERE run = %s", (run,))
    # Design note 159 §2a: a run's derived harness rows. Partitions are kept: a subject's
    # part is assigned once and never moves.
    # A record a memory entry was written from is kept (the entry references it) and written
    # again in place.
    connection.execute(
        "DELETE FROM harness.records r WHERE r.run = %s AND NOT EXISTS "
        "(SELECT FROM harness.memory m WHERE m.from_record = r.record)",
        (run,),
    )
    # Step 3 (B159.73): the run's moves, and the experiment runs they belong to, which the
    # moves the log holds bring back.
    touched = connection.execute(
        "DELETE FROM harness.moves WHERE run = %s RETURNING experiment, experiment_run", (run,)
    ).fetchall()
    for experiment, experiment_run in set(cast(list[tuple[str, int]], touched)):
        connection.execute(
            "DELETE FROM harness.experiment_runs WHERE experiment = %s AND experiment_run = %s",
            (experiment, experiment_run),
        )
        _experiment_run(connection, experiment, experiment_run)
    for envelope in log:
        apply(connection, envelope)
