"""Step definitions for features/survey.feature (design note 175, part A, A3, A5, A6). Offline:
fake services."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import CustomerSurveyed, Envelope, EpisodeCompleted, EpisodeGraded
from habitat_core.jsonl import Loaded, load
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.runner import run_episode
from habitat_control.shell.survey import check_lines

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("survey.feature")

RUN = "survey-test"


@dataclass
class Ctx:
    root: Path
    data: Path
    fakes: FakeServices = field(default_factory=FakeServices)
    lines: tuple[str, ...] = ()
    ok: bool | None = None

    def log(self) -> list[Envelope]:
        loaded = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(loaded, Loaded), loaded
        return list(loaded.log)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(root=copy_reference(tmp_path), data=tmp_path / "runs")


def _survey_file(ctx: Ctx) -> Path:
    return ctx.root / "constitution" / "survey.yaml"


@given(parsers.parse('the reference workspace, whose survey asks through the role "{role}"'))
def reference(ctx: Ctx, role: str) -> None:
    assert yaml.safe_load(_survey_file(ctx).read_text("utf-8"))["role"] == role


@given("the workspace has no survey file")
def no_file(ctx: Ctx) -> None:
    _survey_file(ctx).unlink()


@given(parsers.parse('the survey file names the role "{role}"'))
def names_role(ctx: Ctx, role: str) -> None:
    data = yaml.safe_load(_survey_file(ctx).read_text("utf-8"))
    data["role"] = role
    _survey_file(ctx).write_text(yaml.safe_dump(data), encoding="utf-8")


@given("the next record's customer is a replay")
def replayed(ctx: Ctx) -> None:
    ctx.fakes.counterpart = "replay"


@given(parsers.parse("the grader answers the survey with status {status:d}"))
def survey_status(ctx: Ctx, status: int) -> None:
    ctx.fakes.survey_status = status


@given(
    parsers.parse("the grader answers the survey with CSAT {csat:d} and recommend {recommend:d}")
)
def survey_answer(ctx: Ctx, csat: int, recommend: int) -> None:
    ctx.fakes.survey_answer = {
        "answer": {
            "csat": csat, "csat_reason": "Solved.",
            "recommend": recommend, "recommend_reason": "Quick.",
        },
        "reason": "", "model": "openai/survey-model", "temperature": 0,
        "survey_digest": "sha256:survey", "prompt_digest": "sha256:prompt",
    }  # fmt: skip


@when("an episode is played")
def played(ctx: Ctx) -> None:
    run_episode(
        settings_for(ctx.root, ctx.data), REGISTRY, department="retail", task_id="1",
        agent="ava", seed=0, run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@when("the survey is checked")
def checked(ctx: Ctx) -> None:
    loaded = load_workspace(ctx.root)
    assert isinstance(loaded, Workspace)
    ctx.ok, ctx.lines = check_lines(ctx.root, loaded)


def _surveys(ctx: Ctx) -> list[CustomerSurveyed]:
    return [e.payload for e in ctx.log() if isinstance(e.payload, CustomerSurveyed)]


@then("the grader is never asked for a survey")
def never_asked(ctx: Ctx) -> None:
    assert ctx.fakes.surveys == []
    assert not any(call.endswith("/survey") for call in ctx.fakes.calls)


@then("the run records no survey")
def no_survey(ctx: Ctx) -> None:
    assert _surveys(ctx) == []


@then(parsers.parse('the check fails naming "{file}" and "{why}"'))
def check_fails(ctx: Ctx, file: str, why: str) -> None:
    assert ctx.ok is False
    text = "\n".join(ctx.lines)
    assert file in text
    assert why in text
    assert ctx.lines[-1] == "FAIL  survey"


@then(parsers.parse('the check passes naming "{role}"'))
def check_passes(ctx: Ctx, role: str) -> None:
    assert ctx.ok is True
    assert role in ctx.lines[-1]
    assert ctx.lines[-1].startswith("ok    survey")


@then(parsers.parse('the run records a failed survey because "{why}"'))
def failed(ctx: Ctx, why: str) -> None:
    (surveyed,) = _surveys(ctx)
    assert (surveyed.csat, surveyed.recommend) == (None, None)
    assert surveyed.reason == why


@then("the episode's grade is recorded as the grader gave it")
def grade_stands(ctx: Ctx) -> None:
    (graded,) = [e.payload for e in ctx.log() if isinstance(e.payload, EpisodeGraded)]
    assert graded.outcome == "fail"


@then(parsers.parse('the grader is asked once, with an endpoint of role "{role}"'))
def asked_once(ctx: Ctx, role: str) -> None:
    (request,) = ctx.fakes.surveys
    assert request["endpoint"]["role"] == role
    assert request["record"]["task"]["id"] == "1"


@then(
    parsers.parse(
        "the run records CSAT {csat:d} and recommend {recommend:d}, by the grader, after the "
        "episode's grade and its completion"
    )
)
def recorded(ctx: Ctx, csat: int, recommend: int) -> None:
    log = ctx.log()
    kinds: list[Any] = [type(e.payload) for e in log]
    at = kinds.index(CustomerSurveyed)
    assert kinds.index(EpisodeGraded) < at
    assert kinds.index(EpisodeCompleted) < at
    surveyed = log[at]
    assert isinstance(surveyed.payload, CustomerSurveyed)
    assert (surveyed.payload.csat, surveyed.payload.recommend) == (csat, recommend)
    assert surveyed.payload.episode_run is None
    assert surveyed.actor.kind == "grader"
