"""Rubric judges: rubrics, what a judge reads, its request and its verdict, scripted answers,
calibration against people's reviews, and what learners read of both (design notes 079 to
082). Pure.

A rubric is a constitution file people own. A judge reads the department's policy and the
episode's conversation as a reviewer reads it, never the grader's verdict, and answers with
a score in [0, 1] and feedback. An answer that is not such a score gives no score, with the
reason: a judge's score is never made up. Where the judge runs (scripted, Langfuse, the Gen
AI evaluation service, or the grader for sealed episodes) is the host; every host sends the
same prompt and parses the same way.
"""

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Literal, Self, cast

from pydantic import Field, ValidationError, field_validator, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Message, ModelEndpoint, Split, ToolCall, ToolResult, Value
from .episodes import EpisodeArchive, Outcome
from .events import (
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    JudgeHost,
    Log,
    PersonKind,
    ReviewVerdict,
)
from .gate import Fraction, JudgeCalibration
from .problems import Problem, Problems
from .roles import is_role

JUDGES_DIR = "judges"
COMPLETION = "completion"
QUALITY = "quality"
REQUIRED: tuple[str, ...] = (COMPLETION, QUALITY)
# The prompt frame's version: part of every rubric's digest, so a change to the frame
# changes the digest of every score made with it (note 079).
PROMPT_VERSION = 1
CLIP_LIMIT = 1000
CLIPPED = " [clipped]"
# Where a host puts the episode's view into the prompt; Langfuse's own variable syntax.
INPUT_SLOT = "{{input}}"
# Terminations by which the harness, not the customer or the agent, ended the conversation.
CUT_OFF: frozenset[str] = frozenset({"max_steps", "loop_guard", "harness_error"})
# Note 059's calibration floor, until `gate.yaml` version 1 carries its own.
MIN_AGREEMENT = 0.8
MIN_LABELS = 50

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


# --- Rubrics ------------------------------------------------------------------------------


class Rubric(Value):
    """`constitution/judges/<name>.yaml`: what a judge checks, owned by people."""

    version: Literal[0]
    name: Identifier
    title: str = Field(min_length=1)
    judge: str
    threshold: float = Field(default=0.5, gt=0, lt=1)
    criteria: tuple[str, ...] = Field(min_length=1)
    guidance: str = ""

    @field_validator("judge")
    @classmethod
    def _judge_role(cls, judge: str) -> str:
        if not (is_role(judge) and judge.startswith("judge.")):
            raise ValueError(f"{judge!r} is not a judge.* model role")
        return judge

    @field_validator("criteria")
    @classmethod
    def _criteria(cls, criteria: tuple[str, ...]) -> tuple[str, ...]:
        if any(not c.strip() for c in criteria):
            raise ValueError("a criterion is a sentence, not empty")
        return criteria


class JudgeRubrics(Value):
    rubrics: tuple[Rubric, ...]

    def get(self, name: str) -> Rubric | None:
        return next((r for r in self.rubrics if r.name == name), None)


def rubric_digest(rubric: Rubric) -> str:
    """The rubric's content and the prompt frame's version, hashed (B079.9)."""
    body = {"prompt": PROMPT_VERSION, "rubric": rubric.model_dump(mode="json")}
    return "sha256:" + sha256_hex(canonical_json(body))


def _invalid(file: str, error: ValidationError) -> Problems:
    return tuple(
        Problem(
            code="invalid_field",
            message=item["msg"],
            file=file,
            path=".".join(str(part) for part in item["loc"]) or None,
        )
        for item in error.errors(include_input=False, include_url=False)
    )


def rubric_problems(file: str, data: object, roles: Iterable[str]) -> Rubric | Problems:
    """One rubric file, `judges/<stem>.yaml`, parsed and checked against the declared roles."""
    where = f"{JUDGES_DIR}/{file}"
    try:
        rubric = Rubric.model_validate(data)
    except ValidationError as error:
        return _invalid(where, error)
    stem = file.rsplit(".", 1)[0]
    problems: list[Problem] = []
    if rubric.name != stem:
        problems.append(
            Problem(
                code="rubric_name",
                message=f"the rubric is named {rubric.name!r}; its file says {stem!r}",
                file=where,
                path="name",
            )
        )
    if rubric.judge not in set(roles):
        problems.append(
            Problem(
                code="undeclared_role",
                message=f"judge role {rubric.judge!r} is not declared in models.yaml",
                file=where,
                path="judge",
            )
        )
    return tuple(problems) if problems else rubric


def load_rubrics(files: Mapping[str, object], roles: Iterable[str]) -> JudgeRubrics | Problems:
    """Every rubric file of a judges directory (name to parsed data); both `completion` and
    `quality` are required (B079.2)."""
    declared = tuple(roles)
    found: list[Rubric] = []
    problems: list[Problem] = []
    for file in sorted(files):
        parsed = rubric_problems(file, files[file], declared)
        if isinstance(parsed, Rubric):
            found.append(parsed)
        else:
            problems.extend(parsed)
    stems = {file.rsplit(".", 1)[0] for file in files}
    problems.extend(
        Problem(code="missing_rubric", message=f"no {name} rubric", file=f"{JUDGES_DIR}/")
        for name in REQUIRED
        if name not in stems
    )
    return tuple(problems) if problems else JudgeRubrics(rubrics=tuple(found))


# --- What a judge reads --------------------------------------------------------------------


class JudgeView(Value):
    """One episode as a reviewer reads it: the policy and the conversation. Never the
    grader's verdict, its checks, gold or the state diff (B079.3)."""

    episode_id: str
    agent: str
    department: str
    task_id: str
    split: Split
    policy: str
    conversation: tuple[str, ...]
    termination: str


def clip(text: str, limit: int = CLIP_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - len(CLIPPED)] + CLIPPED


def _line(turn: Message | ToolCall | ToolResult) -> str:
    match turn:
        case Message(role=role, content=content):
            return f"{role.capitalize()}: {content}"
        case ToolCall(side=side, name=name, arguments=arguments):
            who = "Agent" if side == "agent" else "Customer"
            return f"{who} called {name}({clip(json.dumps(arguments, sort_keys=True))})"
        case ToolResult(content=content, error=error):
            return f"{'Tool error' if error else 'Tool result'}: {clip(content)}"


def judge_view(archive: EpisodeArchive, policy: str, split: Split) -> JudgeView:
    record = archive.record
    return JudgeView(
        episode_id=archive.episode_id,
        agent=archive.agent,
        department=record.task.department,
        task_id=record.task.id,
        split=split,
        policy=policy,
        conversation=tuple(_line(turn) for turn in record.transcript),
        termination=record.termination,
    )


def view_text(view: JudgeView) -> str:
    """The episode as the judge's input: the same text on every host."""
    conversation = "\n".join(view.conversation) or "(no conversation)"
    return (
        f"Department: {view.department}\n\n"
        f"Policy:\n{view.policy or '(no policy)'}\n\n"
        f"Conversation:\n{conversation}\n\n"
        f"The conversation ended: {view.termination}."
    )


# --- The request and the verdict ---------------------------------------------------------


def judge_prompt(rubric: Rubric) -> str:
    """The judge's instructions for a rubric. No braces: every host's template syntax can
    hold it unchanged (note 080)."""
    criteria = "\n".join(f"{i}. {c.strip()}" for i, c in enumerate(rubric.criteria, start=1))
    guidance = f"\n\n{rubric.guidance.strip()}" if rubric.guidance.strip() else ""
    return (
        "You judge the work of a customer service agent. You read the department's policy "
        "and one conversation between a customer and the agent, with every tool the agent "
        f"called and what it returned. You judge it on one rubric: {rubric.title}.\n\n"
        f"Criteria:\n{criteria}{guidance}\n\n"
        "Score from 0 to 1: 1 when every criterion holds, 0 when none does, and a value "
        "between for partial work. Judge only from what the conversation shows; you are not "
        "told whether the task was graded as passed.\n\n"
        "Answer with one JSON object and nothing else. It has two keys: score, a number from "
        "0 to 1, and feedback, one to three sentences on what was done or missed, citing the "
        "conversation."
    )


def judge_template(rubric: Rubric, slot: str = INPUT_SLOT) -> str:
    """The prompt with the episode's place marked, for hosts that hold one template."""
    return f"{judge_prompt(rubric)}\n\nThe episode:\n\n{slot}"


class JudgeMessage(Value):
    role: Literal["system", "user"]
    content: str


class JudgeRequest(Value):
    rubric: str
    rubric_digest: str
    judge: str
    messages: tuple[JudgeMessage, ...]


def judge_request(rubric: Rubric, view: JudgeView) -> JudgeRequest:
    return JudgeRequest(
        rubric=rubric.name,
        rubric_digest=rubric_digest(rubric),
        judge=rubric.judge,
        messages=(
            JudgeMessage(role="system", content=judge_prompt(rubric)),
            JudgeMessage(role="user", content=view_text(view)),
        ),
    )


class JudgeScore(Value):
    """A judge's verdict on one episode and rubric: a score in [0, 1] with feedback, or no
    score with the reason. Never both, never neither."""

    rubric: str
    rubric_digest: str
    judge: str
    host: JudgeHost
    score: Fraction | None = None
    feedback: str = ""
    reason: str = ""

    @model_validator(mode="after")
    def _scored_or_why(self) -> Self:
        if (self.score is None) == (not self.reason):
            raise ValueError("a verdict holds a score or the reason it has none, not both")
        return self


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def json_object(text: str) -> dict[str, object] | None:
    """The first JSON object in a model's answer: fenced, or between the outer braces."""
    candidates = [m.group(1) for m in _FENCE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            found: object = json.loads(candidate.strip())
        except ValueError:
            continue
        if isinstance(found, dict):
            # JSON object keys are strings.
            return cast(dict[str, object], found)
    return None


def parse_answer(text: str) -> tuple[float, str] | str:
    """(score, feedback) from a judge's answer, or the reason it holds no score (B079.1)."""
    found = json_object(text)
    if found is None:
        return "the answer holds no JSON object"
    score = found.get("score")
    if isinstance(score, bool) or not isinstance(score, int | float):
        return "the answer holds no numeric score"
    value = float(score)
    if not math.isfinite(value):
        return "the score is not finite"
    if not 0 <= value <= 1:
        return f"the score {value:g} is outside [0, 1]"
    feedback = found.get("feedback")
    return value, clip(feedback.strip()) if isinstance(feedback, str) else ""


def unscored(rubric: Rubric, host: JudgeHost, reason: str) -> JudgeScore:
    return JudgeScore(
        rubric=rubric.name,
        rubric_digest=rubric_digest(rubric),
        judge=rubric.judge,
        host=host,
        reason=reason,
    )


def verdict(rubric: Rubric, host: JudgeHost, answer: str) -> JudgeScore:
    parsed = parse_answer(answer)
    if isinstance(parsed, str):
        return unscored(rubric, host, parsed)
    score, feedback = parsed
    return JudgeScore(
        rubric=rubric.name,
        rubric_digest=rubric_digest(rubric),
        judge=rubric.judge,
        host=host,
        score=score,
        feedback=feedback,
    )


def scored_event(view: JudgeView, score: JudgeScore) -> EvaluationScored | None:
    """The event a scored verdict becomes; none for an unscored one (B079.1)."""
    if score.score is None:
        return None
    return EvaluationScored(
        episode_id=view.episode_id,
        agent=view.agent,
        department=view.department,
        task_id=view.task_id,
        rubric=score.rubric,
        rubric_digest=score.rubric_digest,
        judge=score.judge,
        host=score.host,
        score=score.score,
        feedback=score.feedback,
    )


# --- Scripted judges -----------------------------------------------------------------------


class ScriptedAnswer(Value):
    """One scripted answer: for a rubric and, when given, a department, a task and a phrase
    the conversation contains. The answer is raw text, parsed like a model's."""

    rubric: str
    department: str | None = None
    task: str | None = None
    contains: str | None = None
    answer: str


class ScriptedAnswers(Value):
    """A fixture file of scripted judges' answers (host `scripted`): tests and offline runs
    only, never a constitution file."""

    version: Literal[0]
    answers: tuple[ScriptedAnswer, ...] = ()


def scripted_answer(answers: ScriptedAnswers, rubric: str, view: JudgeView) -> str | None:
    """The first entry that matches, or none (B079.4)."""
    text = view_text(view).lower()
    for entry in answers.answers:
        if entry.rubric != rubric:
            continue
        if entry.department is not None and entry.department != view.department:
            continue
        if entry.task is not None and entry.task != view.task_id:
            continue
        if entry.contains is not None and entry.contains.lower() not in text:
            continue
        return entry.answer
    return None


def scripted_scores(
    answers: ScriptedAnswers, rubrics: JudgeRubrics, view: JudgeView
) -> tuple[JudgeScore, ...]:
    found: list[JudgeScore] = []
    for rubric in rubrics.rubrics:
        answer = scripted_answer(answers, rubric.name, view)
        found.append(
            unscored(rubric, "scripted", "no scripted answer matches this episode")
            if answer is None
            else verdict(rubric, "scripted", answer)
        )
    return tuple(found)


# --- What other zones ask of a host (notes 079 and 080) ------------------------------------


class SealedJudges(Value):
    """Judges for the grader's sealed runs: the `judge.*` endpoints per rubric (through
    agentgateway), or scripted answers offline. The rubrics are the grader's own."""

    endpoints: dict[str, ModelEndpoint] = Field(default_factory=dict[str, ModelEndpoint])
    scripted: ScriptedAnswers | None = None


class LangfuseTarget(Value):
    """Where `evalsync` reaches Langfuse, and what Langfuse's worker calls for judge models:
    the gateway and each judge role's virtual key (push only)."""

    url: str
    public_key: str = Field(repr=False)
    secret_key: str = Field(repr=False)
    gateway_url: str = "http://agentgateway:4000/v1"
    judge_keys: dict[str, str] = Field(default_factory=dict[str, str], repr=False)
    wait_seconds: float = Field(default=120, ge=0)
    poll_seconds: float = Field(default=5, gt=0)


class GenAITarget(Value):
    """The Gen AI evaluation service: the project, its location and, per rubric, the judge
    model named explicitly (its default retires on 20 Oct 2026, note 080)."""

    project: str
    location: str
    models: dict[str, str] = Field(default_factory=dict[str, str])


class JudgeBatch(Value):
    """What control asks of a judge host's process: these episodes, these rubrics."""

    rubrics: JudgeRubrics
    views: tuple[JudgeView, ...]
    langfuse: LangfuseTarget | None = None
    genai: GenAITarget | None = None


class EpisodeScores(Value):
    episode_id: str
    scores: tuple[JudgeScore, ...]


class JudgeAnswers(Value):
    episodes: tuple[EpisodeScores, ...]

    def of(self, episode_id: str) -> tuple[JudgeScore, ...]:
        return next((e.scores for e in self.episodes if e.episode_id == episode_id), ())


class PushResult(Value):
    """What `evalsync push` made in Langfuse, and what it found there already."""

    connections: tuple[str, ...]
    created: tuple[str, ...]
    reused: tuple[str, ...]


# --- Calibration against people's reviews (note 081) --------------------------------------


def judge_done(rubric: Rubric, score: float) -> bool:
    return score >= rubric.threshold


def review_done(rubric: Rubric, verdict: ReviewVerdict, outcome: Outcome | None) -> bool | None:
    """A review as a label for the rubric, or none (note 081's mapping)."""
    if verdict == "ok":
        return True
    if verdict == "rework":
        return False
    if rubric.name != COMPLETION or outcome not in ("pass", "fail"):
        return None
    return outcome == "fail"


def latest_scores(log: Log, rubric: str) -> dict[str, float]:
    """Each episode's latest score for the rubric."""
    found: dict[str, float] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, EvaluationScored) and payload.rubric == rubric:
            found[payload.episode_id] = payload.score
    return found


def latest_reviews(log: Log, kind: PersonKind) -> dict[str, EpisodeReviewed]:
    """Each episode's latest review by a real or a simulated person (B081.4)."""
    found: dict[str, EpisodeReviewed] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, EpisodeReviewed) and envelope.actor.kind == kind:
            found[payload.episode_id] = payload
    return found


def graded_outcomes(log: Log) -> dict[str, Outcome]:
    return {
        e.payload.episode_id: e.payload.outcome for e in log if isinstance(e.payload, EpisodeGraded)
    }


class Agreement(Value):
    labels: int = Field(ge=0)
    agreement: Fraction | None


def _agreement(pairs: Sequence[tuple[bool, bool]]) -> Agreement:
    if not pairs:
        return Agreement(labels=0, agreement=None)
    return Agreement(labels=len(pairs), agreement=sum(a == b for a, b in pairs) / len(pairs))


def _against(log: Log, rubric: Rubric, kind: PersonKind) -> Agreement:
    scores = latest_scores(log, rubric.name)
    outcomes = graded_outcomes(log)
    pairs: list[tuple[bool, bool]] = []
    for episode, review in latest_reviews(log, kind).items():
        score = scores.get(episode)
        label = review_done(rubric, review.verdict, outcomes.get(episode))
        if score is not None and label is not None:
            pairs.append((judge_done(rubric, score), label))
    return _agreement(pairs)


def calibration(log: Log, rubric: Rubric) -> JudgeCalibration:
    """The judge's agreement with real people's reviews: what the gate's guard reads."""
    found = _against(log, rubric, "human")
    return JudgeCalibration(rubric=rubric.name, labels=found.labels, agreement=found.agreement)


class CalibrationRow(Value):
    rubric: str
    real: Agreement
    simulated: Agreement
    floor_met: bool


class CalibrationReport(Value):
    rows: tuple[CalibrationRow, ...]
    min_agreement: Fraction
    min_labels: int = Field(ge=1)
    # The simulated person's verdicts against real people's, on episodes both reviewed.
    simulated_with_real: Agreement


def calibration_report(
    log: Log,
    rubrics: JudgeRubrics,
    *,
    min_agreement: float = MIN_AGREEMENT,
    min_labels: int = MIN_LABELS,
) -> CalibrationReport:
    rows: list[CalibrationRow] = []
    for rubric in rubrics.rubrics:
        real = _against(log, rubric, "human")
        rows.append(
            CalibrationRow(
                rubric=rubric.name,
                real=real,
                simulated=_against(log, rubric, "simulated_person"),
                floor_met=real.labels >= min_labels
                and real.agreement is not None
                and real.agreement >= min_agreement,
            )
        )
    real_reviews = latest_reviews(log, "human")
    simulated_reviews = latest_reviews(log, "simulated_person")
    both = sorted(real_reviews.keys() & simulated_reviews.keys())
    agreed = [(real_reviews[e].verdict == simulated_reviews[e].verdict, True) for e in both]
    return CalibrationReport(
        rows=tuple(rows),
        min_agreement=min_agreement,
        min_labels=min_labels,
        simulated_with_real=_agreement(agreed),
    )


# --- What learners read (note 082) ----------------------------------------------------------


class ReviewNote(Value):
    """A person's review of an episode as a learner reads it, marked real or simulated."""

    episode_id: str
    verdict: ReviewVerdict
    note: str
    by: PersonKind


def closed(termination: str) -> bool:
    """Whether the customer or the agent closed the conversation, not the harness."""
    return termination not in CUT_OFF


def task_splits(log: Log) -> dict[tuple[str, str], Split]:
    """Each task's split, from the episodes started on it (a task's split is fixed)."""
    return {
        (e.payload.department, e.payload.task_id): e.payload.split
        for e in log
        if isinstance(e.payload, EpisodeStarted)
    }


def episode_reviews(log: Log, episode_id: str) -> tuple[ReviewNote, ...]:
    return tuple(
        ReviewNote(
            episode_id=e.payload.episode_id,
            verdict=e.payload.verdict,
            note=clip(e.payload.note),
            by="human" if e.actor.kind == "human" else "simulated_person",
        )
        for e in log
        if isinstance(e.payload, EpisodeReviewed)
        and e.payload.episode_id == episode_id
        and e.actor.kind in ("human", "simulated_person")
    )


def review_notes(
    log: Log, agent: str, department: str, task_id: str, *, limit: int = 3
) -> tuple[ReviewNote, ...]:
    """People's latest reviews of the agent's train episodes on this task (B082.1): never a
    validation task's, which would teach a reflection model the validation set."""
    if task_splits(log).get((department, task_id)) != "train":
        return ()
    found = [
        ReviewNote(
            episode_id=e.payload.episode_id,
            verdict=e.payload.verdict,
            note=clip(e.payload.note),
            by="human" if e.actor.kind == "human" else "simulated_person",
        )
        for e in log
        if isinstance(e.payload, EpisodeReviewed)
        and (e.payload.agent, e.payload.department, e.payload.task_id)
        == (agent, department, task_id)
        and e.actor.kind in ("human", "simulated_person")
    ]
    return tuple(found[-limit:]) if limit > 0 else ()


def episode_scores(log: Log, episode_id: str) -> tuple[JudgeScore, ...]:
    """The latest recorded score per rubric for an episode."""
    found: dict[str, JudgeScore] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, EvaluationScored) and payload.episode_id == episode_id:
            found[payload.rubric] = JudgeScore(
                rubric=payload.rubric,
                rubric_digest=payload.rubric_digest,
                judge=payload.judge,
                host=payload.host,
                score=payload.score,
                feedback=payload.feedback,
            )
    return tuple(found[name] for name in sorted(found))


def unjudged(log: Log, rubrics: JudgeRubrics) -> tuple[EpisodeGraded, ...]:
    """Graded train and validation episodes with no score for some rubric's current digest
    (B079.12), in the order they were graded."""
    splits = task_splits(log)
    digests = {r.name: rubric_digest(r) for r in rubrics.rubrics}
    scored = {
        (e.payload.episode_id, e.payload.rubric)
        for e in log
        if isinstance(e.payload, EvaluationScored)
        and digests.get(e.payload.rubric) == e.payload.rubric_digest
    }
    return tuple(
        e.payload
        for e in log
        if isinstance(e.payload, EpisodeGraded)
        and splits.get((e.payload.department, e.payload.task_id)) in ("train", "validation")
        and any((e.payload.episode_id, name) not in scored for name in digests)
    )
