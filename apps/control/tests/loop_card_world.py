"""Synthetic harness experiments for the loop card's features (design note 168). Every record
here is made up: the tasks, diagnoses, plans and counts follow the shapes of a harness loop and
come from no recorded run."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from habitat_core.change_screen import PointReading, ScreenReading
from habitat_core.dataset import ClassCounts, Diagnosis, record_of
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    AgentRef,
    CandidatesRanked,
    ChainStopped,
    ChangeSetRecorded,
    CheckPlayed,
    ClassNamed,
    DepartmentRef,
    DiagnosisRecorded,
    EpisodeStarted,
    ExperimentStarted,
    JourneyCompleted,
    JourneyStarted,
    LeftOutCandidate,
    Log,
    MoveMade,
    ObservationRecorded,
    Payload,
    PlanRecorded,
    RankedCandidate,
    ResultRecorded,
    RunStarted,
    ScenariosRan,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.harness_records import (
    ArmCount,
    ChangeLines,
    ChangeSetRecord,
    ImprovementPlan,
    LoopResult,
    Move,
    PlannedChange,
)
from habitat_core.lab_types import (
    FailureClass,
    LabConfig,
    LocatedTurn,
    ReplayVerdict,
    VisitFailure,
    VisitOutcome,
    VisitRecord,
    VisitTarget,
)
from habitat_core.record import experiment_runs
from habitat_core.town import default_layout

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, loop_rows
from habitat_control.core.workbench.reading import read_run
from habitat_control.core.workbench.types import LoopRow
from habitat_control.shell.memory import MemoryRuns

EXPERIMENT = "harness-demo"
BASELINE = "baseline-demo-v1"
LOOP_RUNS = tuple(f"exp-{EXPERIMENT}-layers-s{seed}" for seed in range(3))
CONTROL = Actor(kind="system", id="control")
T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
START = LabConfig()
CHANGED = (LabConfig(context="changed-1"), LabConfig(context="changed-2"))
OLDER = LabConfig(context="older")
LEARNING = tuple(f"learn-{n}" for n in range(7))
HELD = tuple(f"held-{n}" for n in range(7))
PINNED = ("pin-0",)


def _visit(
    task: str, outcome: VisitOutcome, *, transfer: bool = False, run: str = "r"
) -> VisitRecord:
    failure = (
        VisitFailure(agent="dev", turn=LocatedTurn(kind="transfer", action=3, turn=5))
        if transfer
        else VisitFailure(agent="dev", turn=LocatedTurn(kind="wrong_write", action=4, turn=7))
        if outcome == "fail"
        else None
    )
    return VisitRecord(
        store="airline", task=task, agent="dev", episode=f"{task}-e", run=run,
        outcome=outcome, failure=failure,
    )  # fmt: skip


def _diagnosis(agent: str, statement: str, cause: str) -> Diagnosis:
    return Diagnosis(
        scope="the airline desk", agent=agent, failure_class=statement,
        class_query="select case_id from cases", cases=("case-a",), cause=cause,
        lever="context", reason="the instructions do not say when", covers=7,
        refuted_by="the same failures where the instructions are explicit",
    )  # fmt: skip


DIAGNOSES = (
    _diagnosis("dev", "Dev hands a request to a person instead of serving it", "unclear policy"),
    _diagnosis("dev", "Dev writes from its own summary", "no re-read before a write"),
    _diagnosis("kai", "Kai's toggle fails on an argument error", "a wrong argument"),
)
RECORDS = tuple(record_of(d) for d in DIAGNOSES)
COUNTS = (
    ClassCounts(learning=7, learning_passed=0, held_out=8, held_out_passed=0),
    ClassCounts(learning=7, learning_passed=0, held_out=9, held_out_passed=1),
    ClassCounts(learning=9, learning_passed=2, held_out=4, held_out_passed=1),
)


def _target(task: str) -> VisitTarget:
    return VisitTarget(
        scenario="trip", journey="trip~j1", visit=0, store="airline", task=task, run=BASELINE,
        episode=f"{task}-e", agent="dev",
    )  # fmt: skip


def _replays(
    purpose: str,
    candidate: LabConfig,
    changed: Sequence[Sequence[VisitRecord]],
    unchanged: Sequence[Sequence[VisitRecord]],
    tasks: Sequence[str],
) -> VisitsReplayed:
    return VisitsReplayed(
        step=0, layer="prompt", agent="dev", candidate=candidate,
        targets=tuple(_target(t) for t in tasks),
        changed=tuple(tuple(v) for v in changed), unchanged=tuple(tuple(v) for v in unchanged),
        verdict=ReplayVerdict(
            replays=1, passed_with=0, passed_without=0, wins=0, losses=0, route="quality",
            adopted=False, text="read",
        ),
        purpose=purpose,  # pyright: ignore[reportArgumentType]
    )  # fmt: skip


def _move(number: int, tool: str, seconds: float, tokens: int, **more: object) -> MoveMade:
    return MoveMade(
        loop=1,
        move=Move.model_validate(
            {"number": number, "tool": tool, "reason": f"the lab agent's reason for {tool}",
             "seconds": seconds, "tokens": tokens, "chosen_tokens": 1000, **more}
        ),
        experiment_run=1,
    )  # fmt: skip


def _loop(
    number: int,
    *,
    chosen: int | None,
    verdict: str,
    candidate: LabConfig,
    surface: str,
    held: tuple[Sequence[Sequence[VisitRecord]], Sequence[Sequence[VisitRecord]]],
    ranked: bool,
    diagnoses: bool,
    finding: str = "",
    extra: Sequence[Payload] = (),
    stop: bool = False,
    split_pinned: bool = False,
) -> tuple[Payload, ...]:
    run = LOOP_RUNS[number - 1]
    found: list[Payload] = [
        RunStarted(
            run_id=run, workspace="demo", profile="local", seed=number - 1,
            departments=(
                DepartmentRef(id="airline", name="Airline", domain="airline"),
                DepartmentRef(id="telecom", name="Telco", domain="telecom"),
            ),
            agents=(
                AgentRef(id="dev", name="Dev", badges=("airline",)),
                AgentRef(id="kai", name="Kai", badges=("telecom",)),
            ),
            layout=default_layout(("airline", "telecom")),
        ),
        ExperimentStarted(
            experiment=EXPERIMENT, arm="layers", seed=number - 1, spec="sha256:0", overrides={}
        ),
        ScenariosRan(
            purpose="start", layout="scenarios", config=START, journeys=(), source=BASELINE
        ),
        SurveyRecorded(
            agent="dev", store="airline", tasks=LEARNING,
            visits=tuple(_visit(t, "fail", transfer=True) for t in LEARNING),
        ),
        _move(1, "observe", 600.0, 4_000_000),
    ]  # fmt: skip
    if diagnoses:
        found += [
            DiagnosisRecorded(
                record=r, diagnosis=d, experiment=EXPERIMENT, experiment_run=1, loop=number,
                counts=c,
            )
            for r, d, c in zip(RECORDS, DIAGNOSES, COUNTS, strict=True)
        ]  # fmt: skip
    if ranked:
        found.append(
            CandidatesRanked(
                loop=number, experiment_run=1,
                chosen=RECORDS[chosen] if chosen is not None else None, by="source",
                candidates=() if chosen is None else (
                    RankedCandidate(record=RECORDS[0], statement=DIAGNOSES[0].failure_class,
                                    agent="dev", rank=1, failed=7, held_out=8),
                    RankedCandidate(record=RECORDS[1], statement=DIAGNOSES[1].failure_class,
                                    agent="dev", rank=2, failed=7, held_out=9),
                ),
                left_out=(
                    LeftOutCandidate(record=RECORDS[2], statement=DIAGNOSES[2].failure_class,
                                     why="selects 4 held-out cases"),
                ) if chosen is not None else tuple(
                    LeftOutCandidate(record=r, statement=d.failure_class,
                                     why="selects 4 held-out cases")
                    for r, d in zip(RECORDS, DIAGNOSES, strict=True)
                ),
            )
        )  # fmt: skip
    if chosen is None:
        found += [
            AgentLoopFinished(loop=number, agent="dev", store="airline", finding=finding,
                              nothing_adopted=True),
        ]  # fmt: skip
        return tuple(found)
    record = RECORDS[chosen]
    plan, change = f"plan-{number}", f"change-{number}"
    found += [
        ClassNamed(
            loop=number, diagnosis=record,
            failure_class=FailureClass(
                agent="dev", store="airline", statement=DIAGNOSES[chosen].failure_class,
                kind="diagnosis", tasks=(*LEARNING, *HELD), learning=LEARNING, held_out=HELD,
                replays=1, layer="prompt", source="diagnosis",
            ),
        ),
        PlanRecorded(
            record=plan, loop=number, experiment=EXPERIMENT, experiment_run=1,
            plan=ImprovementPlan(
                diagnoses=(record,), changes=(PlannedChange(lever="context", change="say when"),),
                predicts="hand-overs fall from 8 of 8 to at most 2", at_risk="required hand-overs",
            ),
            answers=(record,),
        ),
        ChangeSetRecorded(
            record=change, loop=number, experiment=EXPERIMENT, experiment_run=1,
            change_set=ChangeSetRecord(
                agent="dev", plan=plan, summary="when to hand over",
                changes=(ChangeLines(surface=surface, lines=("+ serve a request policy allows",)),),  # pyright: ignore[reportArgumentType]
            ),
            candidate=candidate, answers=(plan,),
        ),
        ScreenRan(
            step=0, attempt=1, variant=1, candidate=candidate, start=START, points=(),
            answers=(), fixes=3, breaks=0, screened_out=False, change_set=change, loop=number,
            reading=ScreenReading(
                points=(
                    PointReading(kind="transfer", task="learn-0", state="fix", start_right=2,
                                 start_asks=10, right=8, asks=10),
                    PointReading(kind="decisive_write", task="learn-1", tool="book", guard=True,
                                 state="holds", start_right=9, start_asks=10, right=9, asks=10),
                ),
                fixes=3, failure_points=7, breaks=0, guard_points=2, asks_again=1,
                not_readable=1, surfaces=(surface,),  # pyright: ignore[reportArgumentType]
            ),
        ),
        _move(2, "screen", 300.0, 1_000_000),
        _replays("held_out", candidate, held[0], held[1], HELD[: len(held[0])]),
        (
            _replays("pinned", candidate, [[_visit("pin-0", "pass")], []],
                     [[], [_visit("pin-1", "pass")]], ("pin-0", "pin-1"))
            if split_pinned
            else _replays("pinned", candidate, [[_visit("pin-0", "pass")]],
                          [[_visit("pin-0", "pass")]], PINNED)
        ),
        _move(3, "run_loop", 900.0, 1_500_000),
        _move(4, "refuse", 0.0, 0, refused="no change set in hand") if verdict == "refused"
        else _move(4, "adopt", 0.0, 0),
        ResultRecorded(
            record=f"result-{number}", loop=number, experiment=EXPERIMENT, experiment_run=1,
            result=LoopResult(
                diagnosis=record, plan=plan, change_set=change, verdict=verdict,  # pyright: ignore[reportArgumentType]
                text="read by task",
                held_with=ArmCount(passed=sum(v.outcome == "pass" for vs in held[0] for v in vs),
                                   played=sum(len(vs) for vs in held[0])),
                held_without=ArmCount(passed=sum(v.outcome == "pass" for vs in held[1] for v in vs),
                                      played=sum(len(vs) for vs in held[1])),
                tasks_won=0, tasks_lost=0, tasks_tied=len(held[0]), p=1.0,
                pinned_with=ArmCount(passed=1, played=2),
                pinned_without=ArmCount(passed=2, played=2),
                handed_with=5, handed_without=5, decided_by="lab_agent",
                reason="hand-overs unchanged", rule="would not: 0 tasks won",
                rule_adopts=verdict == "adopted" or None,
                gain_points=10.0 if verdict == "adopted" else 0.0,
                looks=1,
            ),
        ),
        *extra,
        AgentLoopFinished(
            loop=number, agent="dev", store="airline", finding=finding or "the loop's finding",
            adopted=(0,) if verdict == "adopted" else (), nothing_adopted=verdict != "adopted",
        ),
    ]  # fmt: skip
    if stop:
        found.append(
            ChainStopped(loop=number + 1, reason="max_experiment_runs", text="ends", loops=number)
        )
    return tuple(found)


def _same(n: int, passed_after: int) -> tuple[list[list[VisitRecord]], list[list[VisitRecord]]]:
    after = [[_visit(t, "pass" if i < passed_after else "fail")] for i, t in enumerate(HELD[:n])]
    before = [[_visit(t, "fail", transfer=i % 2 == 0)] for i, t in enumerate(HELD[:n])]
    return after, before


def _refused(n: int) -> tuple[list[list[VisitRecord]], list[list[VisitRecord]]]:
    return [[_visit(t, "fail", transfer=True)] for t in HELD[:n]], [
        [_visit(t, "fail", transfer=True)] for t in HELD[:n]
    ]


def logs_of(variant: str) -> dict[str, tuple[Payload, ...]]:
    """The runs of one synthetic experiment, by variant."""
    baseline: tuple[Payload, ...] = (
        RunStarted(
            run_id=BASELINE, workspace="demo", profile="local", seed=0,
            departments=(DepartmentRef(id="airline", name="Airline", domain="airline"),),
            agents=(AgentRef(id="dev", name="Dev", badges=("airline",)),),
            layout=default_layout(("airline",)),
        ),
    )  # fmt: skip
    if variant == "no_diagnosis":
        one = _loop(
            1,
            chosen=None,
            verdict="refused",
            held=([], []),
            ranked=True,
            diagnoses=True,
            finding='No diagnosis can be tried: "x": selects 4 held-out cases.',
            candidate=CHANGED[0],
            surface="playbook",
        )
        return {BASELINE: baseline, LOOP_RUNS[0]: one}
    first_verdict = "adopted" if variant in ("adopted_same", "reverted") else "refused"
    first_held = _same(7, 5) if first_verdict == "adopted" else _refused(7)
    one = _loop(
        1, chosen=0, verdict=first_verdict, held=first_held, ranked=True, diagnoses=True,
        candidate=CHANGED[0], surface="playbook",
    )  # fmt: skip
    extra: list[Payload] = []
    if variant == "reverted":
        extra.append(
            CheckPlayed(loop=2, experiment=EXPERIMENT, experiment_run=1, kind="end", covers=(1,),
                        config=CHANGED[0], reference_plays=10, reverted=(1,), in_effect=START)
        )  # fmt: skip
    if variant == "protocol":
        extra.append(
            ObservationRecorded(loop=2, experiment_run=1, agent="dev", store="airline",
                                config=OLDER, plays=1, visits=(_visit("learn-0", "fail"),))
        )  # fmt: skip
    second_verdict = "adopted" if variant == "adopted_different" else "refused"
    if variant == "adopted_different":
        # The arm with the change on two tasks, the arm without it on two others.
        g = [[_visit("held-0", "pass")], [_visit("held-1", "pass")], [], []]
        b = [[], [], [_visit("held-2", "fail")], [_visit("held-3", "fail")]]
        second_held: tuple[Sequence[Sequence[VisitRecord]], Sequence[Sequence[VisitRecord]]] = (
            g,
            b,
        )
    else:
        second_held = _refused(5)
    two = _loop(2, chosen=1, verdict=second_verdict, held=second_held, ranked=False,
                diagnoses=False, candidate=CHANGED[1], surface="resolve", extra=extra, stop=True,
                split_pinned=variant == "adopted_different")  # fmt: skip
    return {BASELINE: baseline, LOOP_RUNS[0]: one, LOOP_RUNS[1]: two}


def written(payloads: Mapping[str, Sequence[Payload]]) -> dict[str, Log]:
    """The runs appended to the in-memory store, each event a minute after the one before."""
    runs = MemoryRuns()
    logs: dict[str, Log] = {}
    for index, (run, found) in enumerate(payloads.items()):
        store = runs.create(run)
        for n, payload in enumerate(found):
            store.append(payload, CONTROL, T0 + timedelta(hours=index * 2, minutes=n))
        logs[run] = tuple(store.read())
    return logs


def rows_of(variant: str, logs: Mapping[str, Log] | None = None) -> tuple[LoopRow, ...]:
    held = logs if logs is not None else written(logs_of(variant))
    record = Record(
        rows=experiment_runs(held),
        readings={run: read_run(run, log) for run, log in held.items()},
    )
    return loop_rows(EXPERIMENT, record, Declared())


def concurrent_run(in_flight: bool) -> Log:
    """A run that played one journey three times at once (each play two visits), and with
    `in_flight` a fourth play whose visits have started and whose completion has not."""
    found: list[Payload] = [
        RunStarted(
            run_id="plays", workspace="demo", profile="local", seed=0,
            departments=(DepartmentRef(id="airline", name="Airline", domain="airline"),),
            agents=(AgentRef(id="dev", name="Dev", badges=("airline",)),),
            layout=default_layout(("airline",)),
        ),
    ]  # fmt: skip
    plays = 4 if in_flight else 3
    found += [JourneyStarted(journey="trip~j1", template="trip", steps=(), seed=0)] * plays
    for step in range(2):
        for play in range(plays):
            found.append(
                EpisodeStarted(
                    agent="dev", department="airline", task_id=f"t{step}", split="train",
                    seed=0, episode_id=f"p{play}-s{step}", journey="trip~j1",
                )
            )  # fmt: skip
    for play in range(3):
        found.append(
            JourneyCompleted(journey="trip~j1", episodes=(f"p{play}-s0", f"p{play}-s1"),
                             outcomes=("pass", "pass"), outcome="pass")
        )  # fmt: skip
    return written({"plays": found})["plays"]
