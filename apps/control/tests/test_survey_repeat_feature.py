"""Step definitions for features/survey_repeat.feature (design note 175, part A, A10).
Offline: fake services on the file store."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import CustomerSurveyed, EpisodeGraded, Log
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.backfill import RepeatReport, backfill, repeat
from habitat_control.shell.runner import Settings, run_episode, stores_of
from habitat_control.shell.stores import read_log

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("survey_repeat.feature")

RUN = "exp-1-layers-s1"
BACKFILL = "backfill-2026-12-18-1"
DAY = date(2026, 12, 18)
SAMPLE = (
    r"the sample of (?P<size>\d+) (?:is|was) asked (?P<times>\d+) times? at temperature "
    r"(?P<temperature>[\d.]+) with seed (?P<seed>\d+) on 18 Dec 2026"
)


@dataclass
class Ctx:
    root: Path
    data: Path
    fakes: FakeServices = field(default_factory=FakeServices)
    graded: list[EpisodeGraded] = field(default_factory=list)
    before: dict[str, bytes] = field(default_factory=dict)
    asked_from: int = 0
    reports: list[RepeatReport] = field(default_factory=list)

    def settings(self) -> Settings:
        return settings_for(self.root, self.data)

    def log(self, run: str) -> Log:
        return read_log(stores_of(self.settings()), run)

    def ids(self, *indexes: int) -> list[str]:
        return [self.graded[i].episode_id for i in indexes]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(root=copy_reference(tmp_path), data=tmp_path / "runs")


def _answer(body: dict[str, Any], failing: str) -> dict[str, Any]:
    temperature = body.get("temperature") or 0
    frame = {
        "model": "openai/survey-model", "temperature": temperature,
        "survey_digest": "sha256:survey", "prompt_digest": "sha256:prompt",
    }  # fmt: skip
    if body["episode_id"] == failing:
        return {**frame, "reason": "the answer holds no JSON object"}
    answer = {"csat": 4, "csat_reason": "Solved.", "recommend": 8, "recommend_reason": "Quick."}
    return {**frame, "answer": answer, "reason": ""}


@given(parsers.parse('a run "{run}" with four graded episodes, each with its archive'))
def four(ctx: Ctx, run: str) -> None:
    for task in ("1", "2", "3", "4"):
        run_episode(
            ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
            run_id=run, client=ctx.fakes.client,
        )  # fmt: skip
    ctx.graded = [e.payload for e in ctx.log(run) if isinstance(e.payload, EpisodeGraded)]
    assert len(ctx.graded) == 4


@given(parsers.parse("the backfill surveyed them on 18 Dec 2026, the third's survey failing"))
def backfilled(ctx: Ctx) -> None:
    failing = ctx.graded[2].episode_id
    ctx.fakes.survey_reply = lambda body: _answer(body, failing)
    report = backfill(
        ctx.settings(), REGISTRY, ctx.fakes.client, counts=False, survey=True, day=DAY
    )
    assert (report.run, report.surveyed, report.stopped) == (BACKFILL, 4, None)
    for run in (RUN, BACKFILL):
        ctx.before[run] = (ctx.data / run / "events.jsonl").read_bytes()
    ctx.asked_from = len(ctx.fakes.surveys)


def _sample(ctx: Ctx, size: str, times: str, temperature: str, seed: str) -> None:
    ctx.reports.append(
        repeat(
            ctx.settings(),
            REGISTRY,
            ctx.fakes.client,
            size=int(size),
            times=int(times),
            temperature=float(temperature),
            seed=int(seed),
            day=DAY,
        )
    )


@given(parsers.re(SAMPLE))
def sampled(ctx: Ctx, size: str, times: str, temperature: str, seed: str) -> None:
    _sample(ctx, size, times, temperature, seed)


@when(parsers.re(SAMPLE))
def samples(ctx: Ctx, size: str, times: str, temperature: str, seed: str) -> None:
    _sample(ctx, size, times, temperature, seed)


def _last(ctx: Ctx) -> RepeatReport:
    assert ctx.reports
    return ctx.reports[-1]


def _surveys(ctx: Ctx, run: str) -> list[CustomerSurveyed]:
    return [e.payload for e in ctx.log(run) if isinstance(e.payload, CustomerSurveyed)]


@then("it draws the first, second and fourth episodes, each once")
def draws(ctx: Ctx) -> None:
    drawn = [episode for _, episode in _last(ctx).drawn]
    assert sorted(drawn) == sorted(ctx.ids(0, 1, 3))
    assert len(set(drawn)) == len(drawn)


@then(parsers.parse("it says {available:d} of the {size:d} asked could be drawn"))
def says(ctx: Ctx, available: int, size: int) -> None:
    report = _last(ctx)
    assert (report.available, report.size) == (available, size)


@then(parsers.parse('the runs "{first}" and "{second}" hold the same events as before'))
def unchanged(ctx: Ctx, first: str, second: str) -> None:
    for run in (first, second):
        assert (ctx.data / run / "events.jsonl").read_bytes() == ctx.before[run], run


@then(parsers.parse('the run "{run}" holds {count:d} surveys'))
def holds(ctx: Ctx, run: str, count: int) -> None:
    assert len(_surveys(ctx, run)) == count


@then("both samples drew the same two episodes")
def same(ctx: Ctx) -> None:
    first, second = ctx.reports
    assert first.drawn == second.drawn
    assert len(first.drawn) == 2
    assert (first.run, second.run) == ("survey-repeat-2026-12-18-1", "survey-repeat-2026-12-18-2")


@then(
    parsers.parse(
        "the grader was asked {times:d} surveys at temperature {temperature:f} for each drawn "
        "episode"
    )
)
def asked(ctx: Ctx, times: int, temperature: float) -> None:
    requests = ctx.fakes.surveys[ctx.asked_from :]
    assert all(r["temperature"] == temperature for r in requests)
    drawn = [episode for _, episode in _last(ctx).drawn]
    assert Counter(r["episode_id"] for r in requests) == dict.fromkeys(drawn, times)


@then(
    parsers.parse(
        'the run "{run}" holds {count:d} surveys at temperature {temperature:f}, each naming '
        'the run "{episode_run}"'
    )
)
def recorded(ctx: Ctx, run: str, count: int, temperature: float, episode_run: str) -> None:
    surveys = _surveys(ctx, run)
    assert len(surveys) == count
    assert all(s.temperature == temperature for s in surveys)
    assert all(s.episode_run == episode_run for s in surveys)
