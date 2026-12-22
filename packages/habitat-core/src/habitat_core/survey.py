"""The customer's survey after a visit (design note 175, part A, A3 to A6). Pure.

After the visit the simulated customer answers the two standard questions, satisfaction (CSAT,
1 to 5) and the likelihood to recommend (0 to 10), each with a one-line reason. It is asked
with what the customer knew: its side of the task (its brief) and the conversation as it saw
it, never the agent's tool calls, the verdict, a check, gold or the state (B175.4). The
survey's text is people's (`constitution/survey.yaml`); its digest is its content's and the
prompt frame's version, as a rubric's (B079.9). An answer that cannot be read is a failed
survey with the reason, never a made-up score (B175.3).

The request reuses the judges' frame (`JudgeRequest`), so every host that calls a judge calls
the survey the same way; its `rubric` is `survey` and its `judge` the survey's role.
"""

import json
from collections.abc import Iterable, Sequence
from typing import Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import CustomerBrief, Message, ModelEndpoint, ToolCall, ToolResult, Turn, Value
from .episodes import EpisodeRecord
from .events import CustomerSurveyed
from .judging import JudgeMessage, JudgeRequest, clip, json_object
from .problems import Problem, Problems
from .roles import is_role

SURVEY_FILE = "survey.yaml"
SURVEY = "survey"
# The prompt frame's version: part of the survey's digest, so a change to the frame changes
# the digest of every answer read with it.
PROMPT_VERSION = 1
CSAT: tuple[int, int] = (1, 5)
RECOMMEND: tuple[int, int] = (0, 10)
# A survey is a measurement: asked at temperature 0, whatever the route's (A6). A visit's
# survey is its survey at this temperature; one at another is a repeat (A10, B175.10).
TEMPERATURE = 0.0
# The highest temperature a repeat may ask at (B175.9).
MAX_TEMPERATURE = 2.0


class Question(Value):
    """One question of the survey: its scale and its words."""

    low: int
    high: int
    words: str = Field(min_length=1)


class Survey(Value):
    """`constitution/survey.yaml`: the two standard questions, owned by people (A5)."""

    version: Literal[0]
    role: str
    csat: Question
    recommend: Question
    guidance: str = ""

    @field_validator("role")
    @classmethod
    def _customer_role(cls, role: str) -> str:
        if not (is_role(role) and role.startswith("customer.")):
            raise ValueError(f"{role!r} is not a customer.* model role")
        return role

    @model_validator(mode="after")
    def _standard_scales(self) -> Self:
        for name, question, (low, high) in (
            ("csat", self.csat, CSAT),
            ("recommend", self.recommend, RECOMMEND),
        ):
            if (question.low, question.high) != (low, high):
                raise ValueError(f"{name} is asked from {low} to {high}")
        return self


def survey_problems(data: object, roles: Iterable[str]) -> Survey | Problems:
    """The survey file, parsed and checked against the declared roles (B175.8)."""
    try:
        survey = Survey.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_field",
                message=item["msg"],
                file=SURVEY_FILE,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )
    if survey.role not in set(roles):
        return (
            Problem(
                code="undeclared_role",
                message=f"survey role {survey.role!r} is not declared in models.yaml",
                file=SURVEY_FILE,
                path="role",
            ),
        )
    return survey


def survey_digest(survey: Survey) -> str:
    """The survey's content and the prompt frame's version, hashed."""
    body = {"prompt": PROMPT_VERSION, "survey": survey.model_dump(mode="json")}
    return "sha256:" + sha256_hex(canonical_json(body))


class SurveyView(Value):
    """One visit as the customer saw it: its brief and the conversation's turns it was part
    of. Never the agent's tool calls or their results, a system message, the verdict, a
    check, gold or the state (B175.4)."""

    episode_id: str
    department: str
    task_id: str
    brief: CustomerBrief
    conversation: tuple[Turn, ...]


def survey_view(
    episode_id: str, department: str, task_id: str, brief: CustomerBrief, transcript: Sequence[Turn]
) -> SurveyView:
    """B175.4: the messages between customer and agent, and the customer's own tool calls
    with their results; no system message, no agent call and no agent call's result."""
    mine = {t.id for t in transcript if isinstance(t, ToolCall) and t.side == "customer"}
    seen = tuple(
        turn
        for turn in transcript
        if (isinstance(turn, Message) and turn.role != "system")
        or (isinstance(turn, ToolCall) and turn.side == "customer")
        or (isinstance(turn, ToolResult) and turn.call_id in mine)
    )
    return SurveyView(
        episode_id=episode_id,
        department=department,
        task_id=task_id,
        brief=brief,
        conversation=seen,
    )


def survey_prompt(survey: Survey) -> str:
    """The survey's instructions: the questions in their words. No braces (note 080)."""
    guidance = f"\n\n{survey.guidance.strip()}" if survey.guidance.strip() else ""
    return (
        "You were the customer in the conversation below: you contacted a company for help, "
        "with the reason and what you knew as given. The conversation has ended. You are now "
        "asked two survey questions about it.\n\n"
        f"1. {survey.csat.words.strip()}\n"
        f"2. {survey.recommend.words.strip()}{guidance}\n\n"
        "Answer with one JSON object and nothing else. It has four keys: csat, a whole number "
        f"from {CSAT[0]} to {CSAT[1]}; csat_reason, one sentence; recommend, a whole number "
        f"from {RECOMMEND[0]} to {RECOMMEND[1]}; recommend_reason, one sentence."
    )


def prompt_digest(survey: Survey) -> str:
    return "sha256:" + sha256_hex(survey_prompt(survey))


def survey_text(view: SurveyView) -> str:
    """The visit as the customer's input: its brief, then the conversation."""
    brief = view.brief
    parts = [
        ("Who you are", brief.persona),
        ("Why you contacted the company", brief.goal),
        ("What you knew", brief.known),
        ("What you did not know", brief.unknown),
        ("How you were asked to behave", brief.manner),
    ]
    side = "\n".join(f"{label}: {text.strip()}" for label, text in parts if text.strip())
    names = {t.id: t.name for t in view.conversation if isinstance(t, ToolCall)}
    lines = "\n".join(_line(turn, names) for turn in view.conversation)
    return f"{side}\n\nThe conversation:\n{lines or '(no conversation)'}"


def _line(turn: Turn, names: dict[str, str]) -> str:
    match turn:
        case Message(role=role, content=content):
            return f"{'You' if role == 'customer' else 'Agent'}: {content}"
        case ToolCall(name=name, arguments=arguments):
            return f"You did {name}({clip(json.dumps(arguments, sort_keys=True))})"
        case ToolResult(call_id=call, content=content):
            return f"Your device showed ({names.get(call, 'result')}): {clip(content)}"


def survey_request(survey: Survey, view: SurveyView) -> JudgeRequest:
    return JudgeRequest(
        rubric=SURVEY,
        rubric_digest=survey_digest(survey),
        judge=survey.role,
        messages=(
            JudgeMessage(role="system", content=survey_prompt(survey)),
            JudgeMessage(role="user", content=survey_text(view)),
        ),
    )


def survey_endpoint(endpoint: ModelEndpoint, temperature: float = TEMPERATURE) -> ModelEndpoint:
    """`endpoint` at the survey's temperature (A6), or a repeat's (A10)."""
    return endpoint.model_copy(update={"params": {**endpoint.params, "temperature": temperature}})


def survey_role(survey: Survey, endpoint: ModelEndpoint) -> bool:
    """Whether `endpoint` is the survey's own role (B175.5), as `judge_role` for a rubric."""
    return survey.role.startswith("customer.") and endpoint.role == survey.role


class SurveyAnswer(Value):
    csat: int = Field(ge=CSAT[0], le=CSAT[1])
    csat_reason: str
    recommend: int = Field(ge=RECOMMEND[0], le=RECOMMEND[1])
    recommend_reason: str


def parse_survey(text: str) -> SurveyAnswer | str:
    """The answer, or the reason it holds no score (B175.3)."""
    found = json_object(text)
    if found is None:
        return "the answer holds no JSON object"
    scores: dict[str, int] = {}
    for name, (low, high) in (("csat", CSAT), ("recommend", RECOMMEND)):
        value = found.get(name)
        if value is None:
            return f"the answer holds no {name}"
        if isinstance(value, bool) or not isinstance(value, int | float):
            return f"{name} is not a number"
        if isinstance(value, float) and not value.is_integer():
            return f"{name} {value:g} is not a whole number"
        if not low <= value <= high:
            return f"{name} {value:g} is outside {low} to {high}"
        scores[name] = int(value)
    return SurveyAnswer(
        csat=scores["csat"],
        csat_reason=_reason(found.get("csat_reason")),
        recommend=scores["recommend"],
        recommend_reason=_reason(found.get("recommend_reason")),
    )


def _reason(value: object) -> str:
    return clip(value.strip()) if isinstance(value, str) else ""


class SurveyRequest(Value):
    """Control's ask of the grader for one graded visit (A6): the episode's record and the
    endpoint of the survey's role, which the grader calls and no other. `temperature` is a
    repeat's (A10, B175.9); without it the survey is asked at `TEMPERATURE`."""

    episode_id: str
    record: EpisodeRecord
    endpoint: ModelEndpoint
    temperature: float | None = Field(default=None, ge=0, le=MAX_TEMPERATURE)

    @property
    def asked_at(self) -> float:
        return TEMPERATURE if self.temperature is None else self.temperature


class SurveyResult(Value):
    """The grader's reply for one visit (A6): the answer or why there is none, never both,
    with the model, the temperature and both digests."""

    answer: SurveyAnswer | None = None
    reason: str = ""
    model: str
    temperature: float
    survey_digest: str
    prompt_digest: str

    @model_validator(mode="after")
    def _answer_or_why(self) -> Self:
        if (self.answer is None) == (not self.reason):
            raise ValueError("a survey holds an answer or the reason it has none, not both")
        return self


def measured(event: CustomerSurveyed) -> bool:
    """Whether `event` is its visit's survey, asked at `TEMPERATURE`, rather than a repeat
    (B175.10)."""
    return event.temperature == TEMPERATURE


def surveyable(record: EpisodeRecord) -> bool:
    """B175.8: a visit whose customer was simulated, on an open task."""
    return record.counterpart == "simulator" and record.task.split != "test"


def surveyed(
    episode_id: str,
    department: str,
    task_id: str,
    result: SurveyResult,
    episode_run: str | None = None,
) -> CustomerSurveyed:
    """The survey's event for the grader's answer (A3); in a backfill, naming the visit's run."""
    answer = result.answer
    return CustomerSurveyed(
        episode_id=episode_id,
        department=department,
        task_id=task_id,
        episode_run=episode_run,
        csat=answer.csat if answer else None,
        csat_reason=answer.csat_reason if answer else "",
        recommend=answer.recommend if answer else None,
        recommend_reason=answer.recommend_reason if answer else "",
        reason=result.reason,
        model=result.model,
        temperature=result.temperature,
        survey_digest=result.survey_digest,
        prompt_digest=result.prompt_digest,
    )
