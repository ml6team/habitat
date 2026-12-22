"""Step definitions for features/backfill.feature (design note 175, part A, A7). Offline: fake
services on the file store."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from habitat_core.domain import Check, Verdict
from habitat_core.episodes import GradeReport
from habitat_core.events import CustomerSurveyed, EpisodeGraded, EpisodeRecounted, Log
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.backfill import BackfillReport, backfill
from habitat_control.shell.runner import GRADER, Settings, ensure_run, run_episode, stores_of
from habitat_control.shell.stores import read_log, run_archives

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("backfill.feature")

RUN = "exp-1-layers-s1"
DAY = date(2026, 12, 18)
UNCOUNTED = (Check(name="DB", passed=False), Check(name="ACTION", passed=False))
COUNTED = (Check(name="DB", passed=False), Check(name="ACTION", passed=False, met=1, total=3))


@dataclass
class Ctx:
    root: Path
    data: Path
    fakes: FakeServices = field(default_factory=FakeServices)
    graded: list[EpisodeGraded] = field(default_factory=list)
    differs: dict[str, str] = field(default_factory=dict)
    db_passes: set[str] = field(default_factory=set)
    counted: bool = False
    before: bytes = b""
    report: BackfillReport | None = None

    def settings(self) -> Settings:
        return settings_for(self.root, self.data)

    def log(self, run: str) -> Log:
        return read_log(stores_of(self.settings()), run)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(root=copy_reference(tmp_path), data=tmp_path / "runs")


def _grader(ctx: Ctx) -> Any:
    """The grader's answer: the recorded grades without counts, the re-grades with them."""

    def answer(body: dict[str, Any]) -> GradeReport:
        outcome = ctx.differs.get(body["session_id"], "fail")
        checks = COUNTED if ctx.counted else UNCOUNTED
        if body["session_id"] in ctx.db_passes:
            checks = (Check(name="DB", passed=True), *checks[1:])
        return GradeReport(
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB", "ACTION"),
            verdict=Verdict(passed=outcome == "pass", basis=("DB", "ACTION"), checks=checks),
            initial="d0", reported_final="d0",
        )  # fmt: skip

    return answer


@given(parsers.parse('a run "{run}" with three graded episodes, each with its archive'))
def three(ctx: Ctx, run: str) -> None:
    ctx.fakes.grade_answer = _grader(ctx)
    for task in ("1", "2", "3"):
        run_episode(
            ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
            run_id=run, client=ctx.fakes.client,
        )  # fmt: skip
    ctx.graded = [e.payload for e in ctx.log(run) if isinstance(e.payload, EpisodeGraded)]
    assert [g.outcome for g in ctx.graded] == ["fail", "fail", "fail"]
    ctx.before = (ctx.data / run / "events.jsonl").read_bytes()


@given(
    parsers.parse(
        "the grader re-grades with counts and answers the survey with CSAT {csat:d} and "
        "recommend {recommend:d}"
    )
)
def regrades(ctx: Ctx, csat: int, recommend: int) -> None:
    ctx.counted = True
    ctx.fakes.survey_answer = {
        "answer": {
            "csat": csat, "csat_reason": "Solved.",
            "recommend": recommend, "recommend_reason": "Quick.",
        },
        "reason": "", "model": "openai/survey-model", "temperature": 0,
        "survey_digest": "sha256:survey", "prompt_digest": "sha256:prompt",
    }  # fmt: skip


def _archive(ctx: Ctx, index: int) -> Any:
    found = run_archives(stores_of(ctx.settings()), RUN).read(ctx.graded[index].trajectory)
    assert found is not None
    return found


@given(
    parsers.parse(
        'the grader re-grades the second episode as "{regraded}" where its run recorded '
        '"{recorded}"'
    )
)
def differs(ctx: Ctx, regraded: str, recorded: str) -> None:
    assert ctx.graded[1].outcome == recorded
    ctx.differs[_archive(ctx, 1).record.session_id] = regraded


@given(
    "the grader re-grades the second episode with its DB check passed where its run recorded "
    "it failed"
)
def db_differs(ctx: Ctx) -> None:
    assert not ctx.graded[1].checks[0].passed
    ctx.db_passes.add(_archive(ctx, 1).record.session_id)


@given("the second episode's archive is missing")
def missing(ctx: Ctx) -> None:
    digest = ctx.graded[1].trajectory.removeprefix("sha256:")
    (found,) = [p for p in (ctx.data / RUN / "trajectories").iterdir() if digest in p.name]
    found.unlink()


def _run(ctx: Ctx, counts: bool, survey: bool) -> None:
    ctx.report = backfill(
        ctx.settings(), REGISTRY, ctx.fakes.client, counts=counts, survey=survey, day=DAY
    )


@given(parsers.parse("the backfill ran with counts and survey on 18 Dec 2026"))
def ran_both(ctx: Ctx) -> None:
    _run(ctx, counts=True, survey=True)


@given(parsers.parse("the backfill ran with counts only on 18 Dec 2026"))
def ran_counts(ctx: Ctx) -> None:
    _run(ctx, counts=True, survey=False)


@when(parsers.parse("the backfill runs with counts and survey on 18 Dec 2026"))
def runs_both(ctx: Ctx) -> None:
    _run(ctx, counts=True, survey=True)


@when(parsers.parse("the backfill runs with survey only on 18 Dec 2026"))
def runs_survey(ctx: Ctx) -> None:
    _run(ctx, counts=False, survey=True)


def _report(ctx: Ctx) -> BackfillReport:
    assert ctx.report is not None
    return ctx.report


def _backfilled(ctx: Ctx, run: str) -> tuple[list[EpisodeRecounted], list[CustomerSurveyed]]:
    log = ctx.log(run)
    recounts = [e.payload for e in log if isinstance(e.payload, EpisodeRecounted)]
    surveys = [e.payload for e in log if isinstance(e.payload, CustomerSurveyed)]
    return recounts, surveys


@then(
    parsers.parse(
        'it stops at the second episode, naming its run, its id, "{recorded}" and "{regraded}"'
    )
)
def stopped(ctx: Ctx, recorded: str, regraded: str) -> None:
    report = _report(ctx)
    assert report.stopped is not None
    text = report.stopped
    for part in (RUN, ctx.graded[1].episode_id, recorded, regraded):
        assert part in text


def _episodes(ctx: Ctx, run: str) -> tuple[list[str], list[str]]:
    recounts, surveys = _backfilled(ctx, run)
    return [r.episode_id for r in recounts], [s.episode_id for s in surveys]


@then("the backfill run holds the first episode's counts and survey only")
def first_only(ctx: Ctx) -> None:
    first = ctx.graded[0].episode_id
    assert _episodes(ctx, "backfill-2026-12-18-1") == ([first], [first])


@then("it reports the second episode as skipped for no archive")
def skipped(ctx: Ctx) -> None:
    (line,) = _report(ctx).skipped
    assert ctx.graded[1].episode_id in line
    assert "no archive" in line


@then("the backfill run holds the first and third episodes' counts and surveys")
def first_and_third(ctx: Ctx) -> None:
    kept = [ctx.graded[0].episode_id, ctx.graded[2].episode_id]
    assert _episodes(ctx, "backfill-2026-12-18-1") == (kept, kept)


@then(parsers.parse('the run "{run}" holds the same events as before, byte for byte'))
def unchanged(ctx: Ctx, run: str) -> None:
    assert (ctx.data / run / "events.jsonl").read_bytes() == ctx.before


@then("it reports nothing to backfill")
def nothing(ctx: Ctx) -> None:
    report = _report(ctx)
    assert report.run is None
    assert (report.recounted, report.surveyed) == (0, 0)


@then("the record holds one backfill run")
def one_run(ctx: Ctx) -> None:
    names = stores_of(ctx.settings()).runs.names()
    assert [n for n in names if n.startswith("backfill-")] == ["backfill-2026-12-18-1"]


@then(parsers.parse('the run "{run}" holds three recounts and three surveys'))
def three_each(ctx: Ctx, run: str) -> None:
    recounts, surveys = _backfilled(ctx, run)
    assert (len(recounts), len(surveys)) == (3, 3)


@then(parsers.parse('each names the run "{run}" and its episode'))
def names(ctx: Ctx, run: str) -> None:
    recounts, surveys = _backfilled(ctx, "backfill-2026-12-18-1")
    episodes = [g.episode_id for g in ctx.graded]
    assert [(r.episode_run, r.episode_id) for r in recounts] == [(run, e) for e in episodes]
    assert [(s.episode_run, s.episode_id) for s in surveys] == [(run, e) for e in episodes]


@then("each recount holds the re-grade's counts")
def counts(ctx: Ctx) -> None:
    recounts, _ = _backfilled(ctx, "backfill-2026-12-18-1")
    assert all(r.checks == COUNTED for r in recounts)


@then(parsers.parse('the run "{run}" holds three surveys and no recounts'))
def surveys_only(ctx: Ctx, run: str) -> None:
    assert _episodes(ctx, run)[0] == []
    assert len(_backfilled(ctx, run)[1]) == 3


@given(parsers.parse('the first episode was asked again at temperature 0.7 in the run "{run}"'))
def repeated(ctx: Ctx, run: str) -> None:
    first = ctx.graded[0]
    ensure_run(ctx.settings(), run).append(
        CustomerSurveyed(
            episode_id=first.episode_id,
            department=first.department,
            task_id=first.task_id,
            episode_run=RUN,
            csat=5,
            csat_reason="Fine.",
            recommend=9,
            recommend_reason="Fine.",
            model="openai/survey-model",
            temperature=0.7,
            survey_digest="sha256:survey",
            prompt_digest="sha256:prompt",
        ),
        GRADER,
        datetime.now(UTC),
    )
