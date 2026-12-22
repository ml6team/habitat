"""The customer's survey after a visit, control's side (design note 175, part A, A5 to A7).

Control reads `constitution/survey.yaml` for `habitat validate` and to know whether to ask at
all; the grader asks the simulated customer, since it holds the task. Control sends the
episode's record with the endpoint of the survey's own role and records the answer, or why
there is none, as the grader's.
"""

import logging
from pathlib import Path

import httpx
import yaml
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import EpisodeRecord
from habitat_core.events import CustomerSurveyed
from habitat_core.problems import Problem, Problems
from habitat_core.survey import (
    SURVEY_FILE,
    Survey,
    SurveyRequest,
    SurveyResult,
    prompt_digest,
    survey_digest,
    survey_problems,
    surveyable,
    surveyed,
)
from habitat_core.workspace import Workspace
from pydantic import ValidationError

from habitat_control.shell.services import Registry

log = logging.getLogger(__name__)

# The grader's answers that mean it asks no survey for this visit: no survey in its
# workspace, an unknown task (404) or a sealed one (403).
NOT_ASKED = frozenset({403, 404})


def survey_path(root: Path, workspace: Workspace) -> Path:
    return root / workspace.habitat.constitution / SURVEY_FILE


def read_survey(root: Path, workspace: Workspace) -> Survey | Problems | None:
    """The workspace's survey; none without the file (nothing is surveyed)."""
    path = survey_path(root, workspace)
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return (Problem(code="invalid_yaml", message=str(error)[:200], file=SURVEY_FILE),)
    return survey_problems(data, workspace.models.roles)


def check_lines(root: Path, workspace: Workspace) -> tuple[bool, tuple[str, ...]]:
    """The survey's stage in `habitat validate` (B175.8)."""
    found = read_survey(root, workspace)
    if found is None:
        return True, (f"ok    survey (none: no constitution/{SURVEY_FILE}, nothing is surveyed)",)
    if isinstance(found, tuple):
        return False, (*(p.render() for p in found), "FAIL  survey")
    return True, (f"ok    survey ({found.role}, {survey_digest(found)[:19]})",)


def _failed(survey: Survey, request: SurveyRequest, reason: str) -> SurveyResult:
    return SurveyResult(
        reason=reason,
        model=request.endpoint.model,
        temperature=request.asked_at,
        survey_digest=survey_digest(survey),
        prompt_digest=prompt_digest(survey),
    )


def ask(
    client: httpx.Client, registry: Registry, survey: Survey, request: SurveyRequest
) -> SurveyResult | None:
    """The grader's survey (A6): its answer, a failed survey with why when the grader does
    not answer, or none when it asks no survey for this visit."""
    url = f"{registry.services['grader'].url}/survey"
    try:
        response = client.post(
            url,
            content=request.model_dump_json(),
            headers={"content-type": "application/json"},
        )
    except httpx.HTTPError as error:
        why = f"the grader did not answer the survey ({type(error).__name__})"
        return _failed(survey, request, why)
    if response.status_code in NOT_ASKED:
        log.info("no survey of %s: %s", request.episode_id, response.text[:200])
        return None
    if response.status_code != 200:
        why = f"the grader did not answer the survey ({response.status_code})"
        return _failed(survey, request, why)
    try:
        return SurveyResult.model_validate(response.json())
    except (ValueError, ValidationError):
        return _failed(survey, request, "the grader's answer was not a survey")


def survey_episode(
    client: httpx.Client,
    registry: Registry,
    survey: Survey,
    endpoint: ModelEndpoint,
    episode_id: str,
    record: EpisodeRecord,
    episode_run: str | None = None,
    temperature: float | None = None,
) -> CustomerSurveyed | None:
    """The grader's survey of one graded visit as its event; none when the grader surveys
    nothing or the visit is not surveyable (B175.8). `temperature` is a repeat's (A10): a
    visit's own survey, live or backfilled, never sets it."""
    if not surveyable(record):
        return None
    request = SurveyRequest(
        episode_id=episode_id, record=record, endpoint=endpoint, temperature=temperature
    )
    result = ask(client, registry, survey, request)
    if result is None:
        return None
    return surveyed(
        episode_id, record.task.department, record.task.id, result, episode_run=episode_run
    )
