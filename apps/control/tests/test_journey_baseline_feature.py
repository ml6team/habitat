"""Step definitions for features/journey_baseline.feature (note 119 amendment of 21 Oct 2026).
Offline: the journey fakes, one request at a time."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import ConditionItemRecorded, Envelope, Payload
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.baselines import Measured, adopt, baselines_log, measure_condition
from habitat_control.shell.runner import Actor, event_store

from .fake_services import REGISTRY, copy_reference, settings_for
from .journey_fakes import JOURNEYS, STEPS, JourneyServices

scenarios("journey_baseline.feature")

PERSON = Actor(kind="human", id="jonas")
LINEAGES: dict[str, dict[str, Any]] = {
    "airline-steps": {
        "department": "airline", "agent": "dev", "selection": False,
        "held_out": {"journeys": {"company": "airline", "form": "base"}},
        "draw": {"seed": 1, "size": 1, "block": 1},
    },
    "commerce-demo": {
        "department": "commerce", "selection": False,
        "held_out": {"journeys": {}},
        "draw": {"seed": 1, "size": 2, "block": 2},
        "journey": {"companies": {"retail": "gus", "airline": "dev"}},
    },
}  # fmt: skip


def no_wait(seconds: float) -> None:
    del seconds


class Ctx:
    def __init__(self, tmp: Path) -> None:
        root = copy_reference(tmp)
        self.settings = settings_for(root, tmp / "runs")
        self.fakes = JourneyServices()
        self.name = ""
        self.measured: list[Measured] = []
        path = root / "constitution" / "baseline-conditions.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["baselines"] = LINEAGES
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        self.settings = settings_for(root, tmp / "runs")

    def items(self) -> list[ConditionItemRecorded]:
        return [
            e.payload for e in baselines_log(self.settings)
            if isinstance(e.payload, ConditionItemRecorded)
        ]  # fmt: skip

    def run_log(self) -> list[Envelope]:
        account = self.measured[0].account
        return list(event_store(self.settings, account).read())


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse("the workspace's lineages {name} over the journeys' airline steps"))
@given(parsers.parse("the workspace's lineage {name} over the journeys"))
def lineage(ctx: Ctx, name: str) -> None:
    ctx.name = name


@when(parsers.parse("a person adopts {name} and its condition is measured"))
def adopt_and_measure(ctx: Ctx, name: str) -> None:
    adopt(ctx.settings, REGISTRY, name, "new_scan", actor=PERSON, client=ctx.fakes.client)
    ctx.measured.append(
        measure_condition(
            ctx.settings, REGISTRY, name, budget_eur=5.0, client=ctx.fakes.client, sleep=no_wait
        )
    )


def started(ctx: Ctx) -> list[Payload]:
    return [e.payload for e in ctx.run_log() if e.payload.type == "EpisodeStarted"]


@then("the airline's agent played the step's base task, never a journey")
def played_base(ctx: Ctx) -> None:
    starts = started(ctx)
    assert {(s.agent, s.department, s.task_id) for s in starts} == {  # type: ignore[union-attr]
        ("dev", "airline", STEPS["airline"].split("~")[0])
    }
    assert len(ctx.items()) == 2  # two repeats of the one step


@then("each journey was played twice, each a visit to the shop and one to the airline")
def journeys_played(ctx: Ctx) -> None:
    kinds = [e.payload.type for e in ctx.run_log()]
    assert kinds.count("JourneyStarted") == 2 * len(JOURNEYS)
    assert kinds.count("JourneyCompleted") == 2 * len(JOURNEYS)
    starts = started(ctx)
    assert len(starts) == 2 * 2 * len(JOURNEYS)
    assert {(s.department, s.agent) for s in starts} == {("retail", "gus"), ("airline", "dev")}  # type: ignore[union-attr]
    assert {s.journey for s in starts} == set(JOURNEYS)  # type: ignore[union-attr]


@then("each item records the journey's outcome and every visit's tokens")
def items_recorded(ctx: Ctx) -> None:
    items = ctx.items()
    assert len(items) == 2 * len(JOURNEYS)
    assert {i.task_id for i in items} == set(JOURNEYS)
    for item in items:
        assert item.outcome == "pass"  # the fakes' visits pass
        roles = {t.role for t in item.tokens}
        assert {"agent.gus.resolve", "agent.dev.resolve"} <= roles


@then("measuring it again plays nothing")
def again_nothing(ctx: Ctx) -> None:
    again = measure_condition(ctx.settings, REGISTRY, ctx.name, budget_eur=5.0,
                              client=ctx.fakes.client, sleep=no_wait)  # fmt: skip
    assert again.played == 0
