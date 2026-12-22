"""Step definitions for features/workbench_named_run.feature (design note 150 §6)."""

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.events import EpisodeStarted, ExperimentStarted, Payload, TaskQueued
from habitat_core.organisation import Organisation
from habitat_core.verification_types import VerificationMap
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.store import JsonlEventStore, followed_run, mark_writer

from .workbench_world import (
    CONTROL,
    LOOPS,
    RUN_A,
    RUN_B,
    SEALED_EPISODE,
    SHARED_EPISODE,
    TRACED,
    World,
    started,
    world,
)

scenarios("workbench_named_run.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

NO_RUN = "no-such-run"


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.client: TestClient | None = None
        self.answers: list[Any] = []
        self.data = Path()
        self.stored: VerificationMap | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _world(ctx: Ctx) -> World:
    assert ctx.world is not None
    return ctx.world


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = _world(ctx).client()
    return ctx.client


def _ask(ctx: Ctx, *paths: str) -> None:
    ctx.answers = [_client(ctx).get(path) for path in paths]


@given("a record in which a run holds an episode on the sealed split")
@given("the recorded experiment and two small runs")
def _record(ctx: Ctx) -> None:
    ctx.world = world()


@when("the sealed episode's turns are asked of its run")
def _sealed_turns(ctx: Ctx) -> None:
    _ask(ctx, f"/api/episodes/{SEALED_EPISODE}/turns?run={RUN_A}")


@when("the archive its grade names is asked")
def _sealed_archive(ctx: Ctx) -> None:
    digest = _world(ctx).digests[(RUN_A, SEALED_EPISODE)]
    _ask(ctx, f"/api/trajectories/{digest}")


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [404]


@then("every answer is 404")
def _all_refused(ctx: Ctx) -> None:
    assert ctx.answers
    assert {a.status_code for a in ctx.answers} == {404}


@then("no archive and no call was read")
def _nothing_asked(ctx: Ctx) -> None:
    asked = _world(ctx).asked
    assert asked.archives == []
    assert asked.traces == []


@when("the run, the events, the episodes and an episode's turns are asked of a name that is no run")
def _no_run(ctx: Ctx) -> None:
    _ask(
        ctx,
        f"/api/run?run={NO_RUN}",
        f"/api/events?run={NO_RUN}",
        f"/api/episodes?run={NO_RUN}",
        f"/api/episodes/{SHARED_EPISODE}/turns?run={NO_RUN}",
        f"/api/runs/{NO_RUN}/verification-map",
    )


@when("an episode of one run is asked of another run")
def _other_run(ctx: Ctx) -> None:
    _ask(ctx, f"/api/episodes/{TRACED}/turns?run={RUN_A}")


@when("the shared episode's turns are asked of each small run")
def _shared(ctx: Ctx) -> None:
    _ask(
        ctx,
        f"/api/episodes/{SHARED_EPISODE}/turns?run={RUN_A}",
        f"/api/episodes/{SHARED_EPISODE}/turns?run={RUN_B}",
    )


@then("each answer is that run's own grade and archive")
def _own(ctx: Ctx) -> None:
    digests = _world(ctx).digests
    first, second = (a.json() for a in ctx.answers)
    assert (first["outcome"], first["trajectory"]) == ("pass", digests[(RUN_A, SHARED_EPISODE)])
    assert (second["outcome"], second["trajectory"]) == ("fail", digests[(RUN_B, SHARED_EPISODE)])
    assert first["turns"] != second["turns"]
    assert first["ended"]
    assert second["ended"]


@then("each run's events and episodes are its own")
def _own_events(ctx: Ctx) -> None:
    client = _client(ctx)
    for run, outcome in ((RUN_A, "pass"), (RUN_B, "fail")):
        events = client.get(f"/api/events?run={run}").json()["events"]
        assert {e["run"] for e in events} == {run}
        info = client.get(f"/api/run?run={run}").json()
        assert info["run"]["run_id"] == run
        assert info["events"] == len(events)
        rows = client.get(f"/api/episodes?run={run}").json()["episodes"]
        shared = [r for r in rows if r["episode_id"] == SHARED_EPISODE]
        assert [r["outcome"] for r in shared] == [outcome]
    # The sealed episode is listed by neither.
    listed = client.get(f"/api/episodes?run={RUN_A}").json()["episodes"]
    assert SEALED_EPISODE not in {r["episode_id"] for r in listed}


@when("the run, the events and the episodes are asked without a name")
def _unnamed(ctx: Ctx) -> None:
    _ask(ctx, "/api/run", "/api/events?limit=5", "/api/episodes")


@then("each answer is the followed run's, the newest learning loop with an episode")
def _followed(ctx: Ctx) -> None:
    info, events, rows = (a.json() for a in ctx.answers)
    assert info["run"]["run_id"] == LOOPS[3]
    assert {e["run"] for e in events["events"]} == {LOOPS[3]}
    named = _client(ctx).get(f"/api/episodes?run={LOOPS[3]}").json()
    assert rows == named
    assert rows["episodes"]


@when("an archive that a run other than the followed one graded is asked")
def _any_archive(ctx: Ctx) -> None:
    _ask(ctx, f"/api/trajectories/{_world(ctx).digests[(RUN_B, SHARED_EPISODE)]}")


@then("it is served")
def _served(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [200]
    assert ctx.answers[0].json()["record"]["transcript"]


@when("a digest no grade names is asked")
def _no_digest(ctx: Ctx) -> None:
    _ask(ctx, "/api/trajectories/sha256:" + "0" * 64)


@when("a run without a verification map is asked for one")
def _no_map(ctx: Ctx) -> None:
    _ask(ctx, f"/api/runs/{LOOPS[0]}/verification-map")


@given("a verification map stored for a run through the reports")
def _store_map(ctx: Ctx) -> None:
    ctx.stored = VerificationMap(
        run=LOOPS[0], confidence=0.95, episodes=0, policy_digest="p", episodes_digest="e"
    )
    _world(ctx).stores.reports.put(
        LOOPS[0], "verification-map", "json", ctx.stored.model_dump_json()
    )


@when("that run's verification map is asked")
def _ask_map(ctx: Ctx) -> None:
    _ask(ctx, f"/api/runs/{LOOPS[0]}/verification-map")


@then("it is the map stored")
def _the_map(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [200]
    assert VerificationMap.model_validate(ctx.answers[0].json()) == ctx.stored


@when("the organisation is asked")
def _organisation(ctx: Ctx) -> None:
    ctx.client = None
    _ask(ctx, "/api/organisation")


@then("no agent asks anyone")
def _no_asks(ctx: Ctx) -> None:
    assert ctx.answers[0].json()["asks"] == {}


@given("an organisation document with a control on refunds above 200 euros")
def _control(ctx: Ctx) -> None:
    _world(ctx).controls = Organisation.model_validate(
        {
            "units": {
                "airline": {
                    "roles": {
                        "reservations": {
                            "charter": "Changes and cancels reservations.",
                            "agents": ["dev"],
                        },
                        "lookup": {
                            "charter": "Answers questions.",
                            "agents": ["hana"],
                            "tools": ["get_user_details"],
                        },
                        "controller": {"person": True},
                    },
                    "steps": [{"id": "serve", "role": "reservations"}],
                    "controls": [
                        {
                            "actions": ["cancel_reservation"],
                            "above_eur": 200,
                            "requires": "controller",
                        }
                    ],
                }
            }
        }
    )


@then("the agent whose role may refund asks the controller above 200 euros")
def _asks(ctx: Ctx) -> None:
    asks = ctx.answers[0].json()["asks"]
    assert asks == {
        "dev": [
            {
                "role": "controller",
                "actions": ["cancel_reservation"],
                "above": 200.0,
                "unit": "EUR",
            }
        ]
    }


@then("the answer names the role and no person")
def _role_only(ctx: Ctx) -> None:
    assert [a["role"] for a in ctx.answers[0].json()["asks"]["dev"]] == ["controller"]


@when("the telemetry links are asked")
def _telemetry(ctx: Ctx) -> None:
    _ask(ctx, "/api/telemetry")


@then("there is none")
def _no_links(ctx: Ctx) -> None:
    assert ctx.answers[0].json() == {"links": None}


# --- The followed run on the file store (B150.37) --------------------------------------------

AT = datetime(2026, 10, 7, tzinfo=UTC)
EXPERIMENT = ExperimentStarted(experiment="x", arm="layers", seed=0, spec="sha256:0", overrides={})
QUEUED = TaskQueued(department="airline", task_id="7")
EPISODE = EpisodeStarted(
    agent="dev", department="airline", task_id="7", split="train", seed=0, episode_id="e"
)


def _write(ctx: Ctx, runs: tuple[tuple[str, tuple[Payload, ...], bool], ...]) -> None:
    """Runs written oldest first, so the first named is the newest."""
    for index, (name, payloads, running) in enumerate(reversed(runs)):
        store = JsonlEventStore(ctx.data / name / "events.jsonl", name)
        store.append(started(name), CONTROL, AT)
        if payloads:
            store.append_due(lambda _, held=payloads: held, CONTROL, AT)
        stamp = 1_700_000_000 + index
        os.utime(store.path, (stamp, stamp))
        if running:
            mark_writer(ctx.data / name)


@given(
    "a data volume with an empty running run, an empty experiment run, a dev run with an "
    "episode and an experiment run with an episode"
)
def _four(ctx: Ctx, tmp_path: Path) -> None:
    ctx.data = tmp_path / "four"
    _write(
        ctx,
        (
            ("dev-running", (), True),
            ("exp-empty-layers-s1", (EXPERIMENT,), False),
            ("dev-played", (QUEUED, EPISODE), False),
            ("exp-played-layers-s0", (EXPERIMENT, QUEUED, EPISODE), False),
        ),
    )


@then("the followed run is the experiment run with an episode")
def _follows_played(ctx: Ctx) -> None:
    found = followed_run(ctx.data)
    assert found is not None
    assert found.name == "exp-played-layers-s0"


@given("a data volume with an empty running run and an empty experiment run")
def _two(ctx: Ctx, tmp_path: Path) -> None:
    ctx.data = tmp_path / "two"
    _write(ctx, (("dev-running", (), True), ("exp-empty-layers-s1", (EXPERIMENT,), False)))


@then("the followed run is the empty running run")
def _follows_running(ctx: Ctx) -> None:
    found = followed_run(ctx.data)
    assert found is not None
    assert found.name == "dev-running"
