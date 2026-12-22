"""Step definitions for features/record_identity.feature (design note 150 §1 and §9). The
recorded logs are the commerce demo's baseline condition and its first learning loop."""

import json
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    Adopter,
    AgentLoopFinished,
    Envelope,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentStarted,
    JourneyStarted,
    LocatedFailure,
    Log,
    ScenariosRan,
    computed_hash,
    envelope_json,
)
from habitat_core.jsonl import Loaded, load, parse_jsonl
from habitat_core.record import (
    EpisodeKey,
    ExperimentRun,
    RunFacts,
    episode_keys,
    experiment_runs,
    followed,
)

from .factories import SYSTEM, T0, add

scenarios("record_identity.feature")

RECORD = Path(__file__).parent / "fixtures" / "record"
BASELINE_RUN = "baseline-commerce-demo-v1"


def _text(name: str) -> str:
    return (RECORD / name).read_text(encoding="utf-8")


def _log(name: str) -> Log:
    loaded = load(_text(name))
    assert isinstance(loaded, Loaded)
    return loaded.log


class Ctx:
    def __init__(self) -> None:
        self.text = ""
        self.log: Log = ()
        self.keys: tuple[EpisodeKey, ...] = ()
        self.logs: dict[str, Log] = {}
        self.rows: tuple[ExperimentRun, ...] = ()
        self.envelopes: list[Envelope] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the recorded log of a learning loop that played three journeys after an adoption")
def _loop(ctx: Ctx) -> None:
    ctx.text = _text("loop-1.events.jsonl")
    ctx.log = _log("loop-1.events.jsonl")
    assert sum(isinstance(e.payload, JourneyStarted) for e in ctx.log) == 3


@when("its episodes' cases are read")
def _read(ctx: Ctx) -> None:
    ctx.keys = episode_keys(ctx.log)


@then("every episode has a case and a step")
def _every(ctx: Ctx) -> None:
    started = [e for e in ctx.log if isinstance(e.payload, EpisodeStarted)]
    assert len(ctx.keys) == len(started)
    assert all(key.case and key.step >= 0 for key in ctx.keys)
    assert len({key.episode for key in ctx.keys}) == len(ctx.keys)


@then(
    "the visits of one journey share a case named by the journey's id and its start's "
    "sequence number"
)
def _shared(ctx: Ctx) -> None:
    starts = {e.payload.journey: e.seq for e in ctx.log if isinstance(e.payload, JourneyStarted)}
    visits = [key for key in ctx.keys if key.journey is not None]
    assert len(visits) == 7
    for key in visits:
        assert key.journey is not None
        assert key.case == f"{key.journey}#{starts[key.journey]}"
    assert len({key.case for key in visits}) == 3


@then("their steps count from 0 in the order they started")
def _steps(ctx: Ctx) -> None:
    by_case: dict[str, list[EpisodeKey]] = {}
    for key in ctx.keys:
        by_case.setdefault(key.case, []).append(key)
    for held in by_case.values():
        assert [k.step for k in held] == list(range(len(held)))
        assert [k.seq for k in held] == sorted(k.seq for k in held)
    journeys = [e.payload for e in ctx.log if isinstance(e.payload, JourneyStarted)]
    for journey in journeys:
        held = [k for k in ctx.keys if k.journey == journey.journey]
        assert [k.department for k in held] == [str(s["company"]) for s in journey.steps]


@then("an episode of no journey is its own case at step 0")
def _lone(ctx: Ctx) -> None:
    lone = [key for key in ctx.keys if key.journey is None]
    assert lone
    assert all(key.case == key.episode and key.step == 0 for key in lone)


def _replayed(log: Log, run: str, seed: int | None = None) -> Log:
    """The log's payloads appended again as another run, with the experiment's seed changed."""
    made: Log = ()
    for envelope in log:
        payload = envelope.payload
        if seed is not None and isinstance(payload, ExperimentStarted):
            payload = payload.model_copy(update={"seed": seed})
        made = add(made, payload, envelope.actor) if run == "run-test" else _as(made, run, payload)
    return made


def _as(log: Log, run: str, payload: object) -> Log:
    from habitat_core.events import append

    return append(log, run=run, at=T0, actor=SYSTEM, payload=payload)  # type: ignore[arg-type]


@given("a log in which the same journey is started twice, each with two visits")
def _twice(ctx: Ctx) -> None:
    source = _log("loop-1.events.jsonl")
    journey = next(e.payload for e in source if isinstance(e.payload, JourneyStarted))
    visits = [
        e.payload
        for e in source
        if isinstance(e.payload, EpisodeStarted) and e.payload.journey == journey.journey
    ]
    assert len(visits) == 2
    log: Log = ()
    for round_ in range(2):
        log = _as(log, "twice", journey)
        for visit in visits:
            renamed = visit.model_copy(update={"episode_id": f"{visit.episode_id}-{round_}"})
            log = _as(log, "twice", renamed)
    ctx.log = log


@then("there are two cases, each with two steps")
def _two_cases(ctx: Ctx) -> None:
    cases: dict[str, list[int]] = {}
    for key in ctx.keys:
        cases.setdefault(key.case, []).append(key.step)
    assert list(cases.values()) == [[0, 1], [0, 1]]


@given(parsers.parse('a log with an episode whose start names the case "{case}"'))
def _named_case(ctx: Ctx, case: str) -> None:
    source = _log("loop-1.events.jsonl")
    start = next(e.payload for e in source if isinstance(e.payload, EpisodeStarted))
    ctx.log = _as((), "floor", start.model_copy(update={"case": case, "journey": None}))


@then(parsers.parse('that episode\'s case is "{case}"'))
def _kept(ctx: Ctx, case: str) -> None:
    assert [(k.case, k.step) for k in ctx.keys] == [(case, 0)]


@given("the recorded logs of a baseline condition and four learning loops, and a dev run")
def _experiment(ctx: Ctx) -> None:
    loop = _log("loop-1.events.jsonl")
    ctx.logs[BASELINE_RUN] = _log("baseline.events.jsonl")
    previous = BASELINE_RUN
    for seed in range(4):
        run = f"exp-demo-layers-s{seed}"
        made: Log = ()
        for envelope in loop:
            payload = envelope.payload
            if isinstance(payload, ExperimentStarted):
                payload = payload.model_copy(update={"seed": seed})
            if isinstance(payload, ScenariosRan) and payload.source is not None:
                payload = payload.model_copy(update={"source": previous})
            made = _as(made, run, payload)
        ctx.logs[run] = made
        previous = run
    dev = next(e.payload for e in loop if isinstance(e.payload, EpisodeStarted))
    ctx.logs["dev-1"] = _as((), "dev-1", dev)


@when("the experiments' runs are read")
def _runs(ctx: Ctx) -> None:
    ctx.rows = experiment_runs(ctx.logs)


@then("the experiment has the baseline condition at position 0 and loops 1 to 4 in order")
def _ordered(ctx: Ctx) -> None:
    assert len({row.experiment for row in ctx.rows}) == 1
    assert [(row.run, row.part, row.position) for row in ctx.rows] == [
        (BASELINE_RUN, "baseline", 0),
        *[(f"exp-demo-layers-s{seed}", "loop", seed + 1) for seed in range(4)],
    ]


@then("the dev run belongs to no experiment")
def _no_dev(ctx: Ctx) -> None:
    assert "dev-1" not in {row.run for row in ctx.rows}


@when("every envelope is read and its hash recomputed")
def _recompute(ctx: Ctx) -> None:
    ctx.envelopes = [Envelope.model_validate_json(line) for line in ctx.text.splitlines()]


@then("every hash equals the recorded one")
def _hashes(ctx: Ctx) -> None:
    assert ctx.envelopes
    assert all(computed_hash(e) == e.hash for e in ctx.envelopes)


@then("every envelope written back is the recorded line, byte for byte")
def _bytes(ctx: Ctx) -> None:
    assert [envelope_json(e) for e in ctx.envelopes] == ctx.text.splitlines()


@when(
    "a loop's end names its adopter, a journey and an episode a title, and a grade its "
    "located failure"
)
def _new_fields(ctx: Ctx) -> None:
    source = _log("loop-1.events.jsonl")

    def first[T](kind: type[T]) -> T:
        return next(e.payload for e in source if isinstance(e.payload, kind))

    log: Log = ()
    for payload in (
        first(AgentLoopFinished),
        first(JourneyStarted),
        first(EpisodeStarted),
        first(EpisodeGraded),
    ):
        log = _as(log, "new", payload)
    log = _as(
        log,
        "new",
        first(AgentLoopFinished).model_copy(
            update={"adopted_by": Adopter(by="rule", name="screen")}
        ),
    )
    log = _as(log, "new", first(JourneyStarted).model_copy(update={"title": "The shopping trip"}))
    log = _as(log, "new", first(EpisodeStarted).model_copy(update={"title": "Change an order"}))
    located = LocatedFailure(kind="wrong_write", tool="cancel_reservation", action=8)
    log = _as(log, "new", first(EpisodeGraded).model_copy(update={"located": located}))
    ctx.log = log


@then("each is on its envelope, and an envelope without them has none of the keys")
def _recorded_fields(ctx: Ctx) -> None:
    lines = [json.loads(envelope_json(e))["payload"] for e in ctx.log]
    keys = ("adopted_by", "title", "title", "located")
    for index, key in enumerate(keys):
        assert key not in lines[index]
        assert key in lines[index + 4]
    assert lines[4]["adopted_by"] == {"by": "rule", "name": "screen"}
    assert lines[7]["located"] == {"action": 8, "kind": "wrong_write", "tool": "cancel_reservation"}
    reloaded = parse_jsonl("".join(envelope_json(e) + "\n" for e in ctx.log))
    assert reloaded == ctx.log


FACTS = {
    "an empty running run": RunFacts(run="an empty running run", running=True),
    "an empty experiment run": RunFacts(run="an empty experiment run", experiment=True),
    "a dev run with an episode": RunFacts(run="a dev run with an episode", episodes=True),
    "an experiment run with an episode": RunFacts(
        run="an experiment run with an episode", experiment=True, episodes=True
    ),
    "a running run with an episode": RunFacts(
        run="a running run with an episode", running=True, episodes=True
    ),
}


@given(parsers.parse("the runs, newest first: {listed}"), target_fixture="facts")
def _facts(listed: str) -> list[RunFacts]:
    names = [n.strip() for part in listed.split(" and ") for n in part.split(",") if n.strip()]
    return [FACTS[name] for name in names]


@given("no runs", target_fixture="facts")
def _no_runs() -> list[RunFacts]:
    return []


@then(parsers.parse("the followed run is the {name}"))
def _followed(facts: list[RunFacts], name: str) -> None:
    assert followed(facts) == next(n for n in FACTS if n.endswith(name))


@then("no run is followed")
def _none_followed(facts: list[RunFacts]) -> None:
    assert followed(facts) is None
