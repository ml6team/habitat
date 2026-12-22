"""The customer's survey after the verdict (design note 175, part A, A6).

The grader holds the τ task, so the customer's side of it never leaves the grader's zone; the
reply holds only the scores and reasons, or why there are none. It is asked after `/grade`
at a route of its own, so no verdict can be moved by it. Only an endpoint of the survey's own
role is called (B175.5), at temperature 0 or a repeat's (A10, B175.9); throttling is retried
as a judge's call is, a spent gateway budget is not.
"""

from habitat_core.judging import clip
from habitat_core.splits import split_of
from habitat_core.survey import (
    SURVEY_FILE,
    Survey,
    SurveyAnswer,
    SurveyRequest,
    SurveyResult,
    parse_survey,
    prompt_digest,
    survey_digest,
    survey_endpoint,
    survey_request,
    survey_role,
    survey_view,
)
from habitat_sdk.protocols import Briefed

from habitat_grader.shell.actions import SealedTaskError
from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.judging import Complete, GatewayBudgetError, judge_call
from habitat_grader.shell.replay import RefusedError, serves

# How much of a failed call's message a failed survey keeps.
FAILURE_LIMIT = 200


def _result(
    survey: Survey, request: SurveyRequest, *, answer: SurveyAnswer | None = None, reason: str = ""
) -> SurveyResult:
    return SurveyResult(
        answer=answer,
        reason=reason,
        model=request.endpoint.model,
        temperature=request.asked_at,
        survey_digest=survey_digest(survey),
        prompt_digest=prompt_digest(survey),
    )


def run_survey(context: GraderContext, request: SurveyRequest, complete: Complete) -> SurveyResult:
    """B175.3 to B175.8: the survey of one graded open visit. No survey or an unknown task:
    `RefusedError`; a sealed task: `SealedTaskError`."""
    survey = context.survey
    if survey is None:
        raise RefusedError(f"this workspace surveys nothing: no valid constitution/{SURVEY_FILE}")
    record = request.record
    department_id, task_id = record.task.department, record.task.id
    department = context.departments.get(department_id)
    if department is None or not serves(department.environment, task_id):
        raise RefusedError(f"unknown department or task: {department_id}/{task_id}")
    lock = context.split_lock
    if record.task.split == "test" or (
        lock is not None and split_of(lock, department_id, task_id) == "test"
    ):
        raise SealedTaskError("sealed tasks report only through the gate")
    endpoint = request.endpoint
    if not survey_role(survey, endpoint):
        why = f"the endpoint's role {endpoint.role} is not the survey's role {survey.role}"
        return _result(survey, request, reason=why)
    env = department.environment
    if not isinstance(env, Briefed):
        return _result(survey, request, reason=f"the {department_id} pack has no customer briefs")
    view = survey_view(
        request.episode_id, department_id, task_id, env.brief(task_id), record.transcript
    )
    try:
        asked = survey_endpoint(endpoint, request.asked_at)
        answer = judge_call(complete, asked, survey_request(survey, view))
    except GatewayBudgetError as error:
        return _result(survey, request, reason=str(error))
    except Exception as error:  # any failure of the model's route fails the survey
        why = f"the model did not answer: {clip(str(error), FAILURE_LIMIT)}"
        return _result(survey, request, reason=why)
    parsed = parse_survey(answer)
    if isinstance(parsed, str):
        return _result(survey, request, reason=parsed)
    return _result(survey, request, answer=parsed)
