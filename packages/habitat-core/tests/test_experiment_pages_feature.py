"""Step definitions for features/experiment_pages.feature (design note 144)."""

from datetime import UTC, datetime, timedelta

from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    AgentLoopFinished,
    ChainStopped,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeStarted,
    LabPlanned,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    MemoryUpdated,
    ModelsShortlisted,
    Payload,
    ScenariosRan,
    append,
)
from habitat_core.lab_types import (
    AgentMemory,
    JourneyRecord,
    LocatedTurn,
    ScenariosPurpose,
    ShortlistedOption,
    SpendTotal,
    VisitFailure,
    VisitRecord,
)
from habitat_core.runs import ProcessesScorecard, RunCard, run_card, visit_runs
from habitat_core.scenarios_report import ScenariosReport, scenarios_report

from .lab_logs import BASELINE, RUN, SYSTEM, add, planned, run_started

scenarios("experiment_pages.feature")


def _start(until: str | None = None) -> Log:
    log: Log = ()
    log = add(log, run_started("local"))
    plan = planned("local", ("model", "prompt")).model_copy(
        update={"subject": "scenarios", "until": until}
    )
    return add(log, plan)


@given("a scenarios loop's log from before note 144", target_fixture="log")
def before_144() -> Log:
    return _start()


@given("a scenarios seed job whose chain stopped before loop 6 after 5 loops", target_fixture="log")
def chain_stopped() -> Log:
    log = _start()
    log = add(
        log,
        ChainStopped(
            loop=6, reason="no_improvement", text="loops 4 and 5 adopted nothing", loops=5
        ),
    )
    return add(log, LabStopped(layer=None, reason="done", step=0, text="the chain stopped"))


@given(
    "a scenarios run whose chain stopped before loop 3, its environment pass searching the Shop",
    target_fixture="log",
)
def stop_searching() -> Log:
    log = _start()
    log = add(
        log,
        ChainStopped(
            loop=3, reason="no_improvement", text="loops 1 and 2 adopted nothing", loops=2
        ),
    )
    return add(
        log,
        LabStepStarted(
            step=0, layer="environment", items=0, attempt=1, of=1, agent="lena",
            label="the environment step: the learners write one change",
        ),
    )  # fmt: skip


@when("its card is read", target_fixture="card")
def its_card(log: Log) -> RunCard:
    return run_card(RUN, log, {})


@then(parsers.parse('its card is titled "{title}", marked as the stop\'s'))
def stop_titled(card: RunCard, title: str) -> None:
    assert card.loop is not None
    assert card.loop.name == title
    assert card.loop.stop is True


@then("it is running, saying what runs now")
def stop_running(card: RunCard) -> None:
    assert card.loop is not None
    assert card.loop.running is True
    assert card.loop.now is not None
    assert card.loop.adopted is None


@given(
    "a scenarios loop's log with its plan's deadline, a shortlist and the memory",
    target_fixture="log",
)
def with_memory() -> Log:
    log = _start("2026-10-27T04:45:00Z")
    log = add(
        log,
        ModelsShortlisted(
            loop=1, agent="lena", store="retail", catalogue=("qwen4b-none", "e4b-low"),
            chosen=(ShortlistedOption(option="qwen4b-none", label="Qwen3.5 4B, no reasoning",
                                      reason="larger, and no other agent has screened it"),),
            left_out=(ShortlistedOption(option="e4b-low", label="Gemma 4 E4B, low reasoning",
                                        reason="lost at the Airline in loop 1"),),
            source="planner",
        ),
    )  # fmt: skip
    memory = AgentMemory(
        agent="lena", store="retail", option="qwen4b-none",
        option_label="Qwen3.5 4B, no reasoning", settled_loop=1, settled_how="adopted",
        loops=(1,), status="open", status_text="open",
    )  # fmt: skip
    return add(log, MemoryUpdated(loop=1, agents=(memory,), next="lena"))


@when("its record is read", target_fixture="report")
def read(log: Log) -> ScenariosReport:
    return scenarios_report(log)


@then("the record has no chain stop, no memory, no shortlist and no deadline")
def none_of_them(report: ScenariosReport) -> None:
    assert report.chain is None
    assert report.memory is None
    assert report.shortlists == ()
    assert report.until is None


@then("the record's dump has none of their fields")
def dump_unchanged(report: ScenariosReport) -> None:
    dumped = report.model_dump(mode="json")
    for field in ("chain", "memory", "shortlists", "until"):
        assert field not in dumped


@then(parsers.parse('the record\'s chain stop says "{text}" for {loops:d} loops'))
def stop_says(report: ScenariosReport, text: str, loops: int) -> None:
    assert report.chain is not None
    assert report.chain.text == text
    assert report.chain.loops == loops
    assert report.running is None


@then(parsers.parse('the record\'s deadline is "{until}"'))
def deadline(report: ScenariosReport, until: str) -> None:
    assert report.until == until


@then("the record's memory names lena's model settled in loop 1")
def memory_settled(report: ScenariosReport) -> None:
    assert report.memory is not None
    lena = next(a for a in report.memory.agents if a.agent == "lena")
    assert lena.settled_loop == 1
    assert lena.option_label == "Qwen3.5 4B, no reasoning"


@then(
    parsers.parse(
        'the record\'s shortlist chose "{chosen}" and left out "{left}" from the {source}'
    )
)
def shortlist(report: ScenariosReport, chosen: str, left: str, source: str) -> None:
    (found,) = report.shortlists
    assert [o.option for o in found.chosen] == [chosen]
    assert [o.option for o in found.left_out] == [left]
    assert found.source == source


# --- B144.25: a run of the processes scored over its visits only ----------------------------

BASE = "baseline-commerce-demo-v1"


def _episode(log: Log, episode: str, store: str, agent: str, passed: bool) -> Log:
    log = add(
        log,
        EpisodeStarted(
            agent=agent, department=store, task_id=episode, split="evaluation", seed=0,
            episode_id=episode,
        ),
    )  # fmt: skip
    return add(
        log,
        EpisodeCompleted(
            agent=agent, department=store, task_id=episode, passed=passed, reward_basis=(),
            episode_id=episode, seconds=60.0, turns=6, tool_calls=2,
        ),
    )  # fmt: skip


def _journey(run: str, ids: tuple[str, str], failed: bool) -> JourneyRecord:
    turn = LocatedTurn(kind="missing_write", action=4, turn=7)
    return JourneyRecord(
        scenario="shopping_trip", journey="shopping_trip~1", outcome="fail" if failed else "pass",
        visits=(
            VisitRecord(store="retail", task="1", agent="gus", episode=ids[0], run=run,
                        outcome="pass"),
            VisitRecord(store="airline", task="2", agent="dev", episode=ids[1], run=run,
                        outcome="fail" if failed else "pass",
                        failure=VisitFailure(agent="dev", turn=turn) if failed else None),
        ),
    )  # fmt: skip


@given(
    "a baseline run whose two visits' episodes and one other episode are recorded",
    target_fixture="base",
)
def base_run() -> Log:
    log: Log = add((), run_started("local"))
    log = _episode(log, "b1", "retail", "gus", True)
    log = _episode(log, "b2", "airline", "dev", False)
    return _episode(log, "b3", "airline", "dev", True)


@given(
    "a finished loop whose start is copied from it and whose run after its adoption names two "
    "of its own episodes beside an environment search's rollout",
    target_fixture="log",
)
def finished_loop() -> Log:
    log = _start()
    log = add(
        log,
        ScenariosRan(
            purpose="start", layout="scenarios", config=BASELINE, source=BASE,
            journeys=(_journey(BASE, ("b1", "b2"), True),),
        ),
    )  # fmt: skip
    log = _episode(log, "rollout", "airline", "dev", True)
    log = _episode(log, "a1", "retail", "gus", True)
    log = _episode(log, "a2", "airline", "dev", True)
    log = add(
        log,
        ScenariosRan(
            purpose="after", layout="scenarios", config=BASELINE,
            journeys=(_journey(RUN, ("a1", "a2"), False),),
        ),
    )  # fmt: skip
    return add(
        log,
        AgentLoopFinished(
            loop=1, agent="dev", store="airline", adopted=(1,), finding="adopted", minutes=40.0,
            episodes=3, asks=20,
        ),
    )  # fmt: skip


@when("the loop's card is read with the baseline run as a source", target_fixture="card")
def card_with_source(log: Log, base: Log) -> RunCard:
    assert visit_runs(log) == (BASE, RUN)
    return run_card(RUN, log, {}, {BASE: base})


def _processes(card: RunCard, purpose: str) -> ProcessesScorecard:
    assert card.loop is not None
    return next(p for p in card.loop.processes if p.purpose == purpose)


@then("its start is scored over the baseline run's two visits only")
def start_scored(card: RunCard) -> None:
    start = _processes(card, "start")
    assert start.runs == (BASE,)
    assert sum(c.episodes for c in start.scorecards) == 2
    airline = next(c for c in start.scorecards if c.id == "airline")
    assert (airline.episodes, airline.passes) == (1, 0)


@then("its run after the adoption is scored over its two visits only, never the rollout")
def after_scored(card: RunCard) -> None:
    after = _processes(card, "after")
    assert sum(c.episodes for c in after.scorecards) == 2
    assert sum(u.episodes for u in after.units) == 2
    airline = next(u for u in after.units if u.department == "airline")
    assert (airline.turns, airline.tool_calls, airline.counted) == (6, 2, 1)


@then("each store's visits name their located failures by kind")
def failures_by_kind(card: RunCard) -> None:
    start = _processes(card, "start")
    airline = next(s for s in start.stores if s.store == "airline")
    assert (airline.visits, airline.passed, airline.failures) == (1, 0, {"missing_write": 1})
    assert airline.agents == ("dev",)


@then("without the source its start counts its visits but has no scorecard")
def without_source(log: Log) -> None:
    card = run_card(RUN, log, {})
    start = _processes(card, "start")
    assert sum(s.visits for s in start.stores) == 2
    assert start.scorecards == ()


# --- B144.34, B144.35: a seed job the stop ended, the stop's run and the checkpoint's line ---

T = datetime(2026, 10, 26, 20, 53, tzinfo=UTC)
NO_BAND = "refused before its screen: the search found no variant in the band of learnability"


def _at(log: Log, payload: Payload, minute: float) -> Log:
    return append(log, run=RUN, at=T + timedelta(minutes=minute), actor=SYSTEM, payload=payload)


def _visit(store: str, agent: str, episode: str, passed: bool, *seats: str) -> VisitRecord:
    turn = LocatedTurn(kind="missing_write", action=4, turn=7)
    return VisitRecord(
        store=store, task="1", agent=agent, episode=episode, run=RUN, seats=seats,
        outcome="pass" if passed else "fail",
        failure=None if passed else VisitFailure(agent=seats[-1] if seats else agent, turn=turn),
    )  # fmt: skip


def _ran(purpose: ScenariosPurpose, passes: tuple[bool, ...]) -> ScenariosRan:
    """The run of 26 Oct's three journeys and seven visits, passing as `passes` says in visit
    order."""
    shapes = (
        ("shopping_trip", (("retail", "gus", ("gus", "jun")), ("airline", "dev", ()))),
        ("cancelled_trip", (("airline", "dev", ()), ("retail", "gus", ("gus", "lena")),
                            ("banking_knowledge", "fatima", ()))),
        ("travel_abroad", (("airline", "dev", ()), ("telecom", "kai", ()))),
    )  # fmt: skip
    journeys: list[JourneyRecord] = []
    at = iter(passes)
    for scenario, visits in shapes:
        played = tuple(
            _visit(store, agent, f"{purpose}-{scenario}-{i}", next(at), *seats)
            for i, (store, agent, seats) in enumerate(visits)
        )
        journeys.append(
            JourneyRecord(
                scenario=scenario, journey=f"{scenario}~1", visits=played,
                outcome="pass" if all(v.outcome == "pass" for v in played) else "fail",
            )
        )  # fmt: skip
    layout = "evaluation" if purpose == "checkpoint" else "scenarios"
    return ScenariosRan(purpose=purpose, layout=layout, config=BASELINE, journeys=tuple(journeys))


START = (True, True, True, False, False, False, True)


def _search(step: int, agent: str, round_: str) -> LabStepped:
    return LabStepped(
        step=step, layer="environment", phase="planned", incumbent=BASELINE, candidate=None,
        paired=None, outcome="nothing_proposed", reasons=(NO_BAND,), spend=SpendTotal(),
        seconds=600.0, agent=agent, round=round_, label="a reshaped curriculum",
    )  # fmt: skip


def _stop_run(*, ended: bool, airline: bool = True, searches: bool = True) -> Log:
    """The run that recorded the stop of 26 Oct (`-s2`), synthetic: its start, the stop, a
    search of the Shop for Lena (its store named by the search's round) and of the Airline for
    Dev (by Dev's visits), and the final checkpoint, 91 minutes from its first record. Without
    `searches`, a stop's run under §9 (B144.30): the final checkpoint alone."""
    plan = planned("local", ("model", "prompt", "harness", "environment")).model_copy(
        update={
            "subject": "scenarios", "until": "2026-10-27T04:45:00Z",
            "policy": {"loops": 8, "checkpoint_final": True},
        }
    )  # fmt: skip
    log: Log = _at((), run_started("local"), 0)
    log = _at(log, plan, 0)
    log = _at(log, _ran("start", START), 0)
    log = _at(
        log,
        ChainStopped(
            loop=3, reason="no_improvement", loops=2,
            text="the chain stops: learning loops 1 and 2 adopted nothing",
        ),
        0,
    )  # fmt: skip
    if searches:
        log = _at(
            log,
            LabStepStarted(step=0, layer="environment", items=0, agent="lena",
                           label="the environment step: the learners write one change"),
            1,
        )  # fmt: skip
        log = _at(
            log,
            EnvironmentSearched(department="retail", round="lab-s2-0-environment",
                                arm="designer", seed=2000, rollouts=4, designs=9, checks=2,
                                curriculum=()),
            34,
        )  # fmt: skip
        log = _at(log, _search(0, "lena", "lab-s2-0-environment"), 34)
        if not airline:
            return log
        log = _at(log, _search(1, "dev", "lab-s2-1-environment"), 48)
    log = _at(
        log,
        LabStepStarted(step=2, layer="baseline", items=7,
                       label="the final checkpoint: the evaluation layout, once"),
        48,
    )  # fmt: skip
    log = _at(log, _ran("checkpoint", (False, False, False, True, False, False, False)), 91)
    if not ended:
        return log
    return _at(
        log,
        LabStopped(layer=None, reason="done", step=2,
                   text="the chain stops: learning loops 1 and 2 adopted nothing"),
        91,
    )  # fmt: skip


@given(
    "a scenarios seed job that recorded only that the chain stopped before learning loop 3",
    target_fixture="log",
)
def ended_seed() -> Log:
    """The seed jobs after the stop of 26 Oct: `-s3` to `-s7` record this alone."""
    log = _start()
    return add(
        log,
        LabStopped(
            layer=None, reason="done", step=0,
            text="the chain stopped before learning loop 3: learning loops 1 and 2 adopted nothing",
        ),
    )  # fmt: skip


@then(parsers.parse('the record is not played: "{text}"'))
def not_played(report: ScenariosReport, text: str) -> None:
    assert report.not_played == text


@then("the record has no loop number, name, start or steps")
def no_loop(report: ScenariosReport) -> None:
    assert (report.loop, report.name, report.agent, report.start) == (None, None, None, None)
    assert report.steps == ()
    assert report.played == ()


@then("its card has no learning loop and is marked not played")
def card_not_played(log: Log) -> None:
    card = run_card(RUN, log, {})
    assert card.loop is None
    assert card.not_played is not None
    assert card.not_played.startswith("the chain stopped")


@given(
    "a scenarios run that recorded the chain's stop, searched the Shop and the Airline and "
    "played the final checkpoint, over 91 minutes",
    target_fixture="log",
)
def stop_run() -> Log:
    return _stop_run(ended=True)


@then(parsers.parse("the record is played, its minutes first record to last {minutes:d}"))
def stop_minutes(report: ScenariosReport, minutes: int) -> None:
    assert report.not_played is None
    assert report.chain is not None
    assert report.agent is None
    assert round(report.minutes) == minutes


@then(parsers.parse('it played, in order, "{first}", "{second}" and "{third}"'))
def played_three(report: ScenariosReport, first: str, second: str, third: str) -> None:
    assert [p.text for p in report.played] == [first, second, third]
    assert [(p.layer, p.step) for p in report.played] == [
        ("environment", 0), ("environment", 1), (None, None),
    ]  # fmt: skip
    assert [s.store for s in report.steps] == ["retail", "airline"]


@then(
    parsers.parse(
        'its card has finished after {minutes:d} minutes, titled "{title}", with those lines'
    )
)
def stop_card(log: Log, report: ScenariosReport, minutes: int, title: str) -> None:
    card = run_card(RUN, log, {})
    assert card.not_played is None
    assert card.loop is not None
    assert (card.loop.name, card.loop.stop, card.loop.running) == (title, True, False)
    assert card.loop.minutes is not None
    assert round(card.loop.minutes) == minutes
    assert card.loop.played == report.played


@given(
    "a scenarios run that recorded the chain's stop and searched the Shop, its next search not "
    "yet started",
    target_fixture="log",
)
def stop_between() -> Log:
    return _stop_run(ended=False, airline=False)


@given(
    "a scenarios run that recorded the chain's stop and played only the final checkpoint",
    target_fixture="log",
)
def stop_checkpoint_only() -> Log:
    return _stop_run(ended=True, searches=False)


@then("it runs, has not finished, and shows no minutes")
def stop_not_finished(card: RunCard) -> None:
    assert card.loop is not None
    assert (card.loop.stop, card.loop.running) == (True, True)
    assert card.loop.minutes is None
    assert card.loop.adopted is None


@given(
    "a learning loop whose run played the checkpoint on the evaluation layout under a plan "
    "without a final checkpoint",
    target_fixture="log",
)
def loop_with_checkpoint() -> Log:
    log = _start()
    log = add(log, _ran("start", START))
    log = add(log, _ran("checkpoint", (True, True, False, False, False, False, False)))
    return add(
        log,
        AgentLoopFinished(
            loop=4, agent="dev", store="airline", finding="nothing adopted", minutes=30.0,
            nothing_adopted=True,
        ),
    )  # fmt: skip


@then(parsers.parse('it played "{text}"'))
def played_one(log: Log, text: str) -> None:
    assert [p.text for p in scenarios_report(log).played] == [text]


@then(parsers.parse('under a plan with a final checkpoint it played "{text}"'))
def played_final(log: Log, text: str) -> None:
    final = tuple(
        e.model_copy(update={"payload": e.payload.model_copy(update={"policy": {
            "checkpoint_final": True}})})
        if isinstance(e.payload, LabPlanned) else e
        for e in log
    )  # fmt: skip
    assert [p.text for p in scenarios_report(final).played] == [text]
