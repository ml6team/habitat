# pyright: reportMissingTypeStubs=false
"""Judging sealed episodes inside the grader's zone (design note 079; B059.4, B059.13).

The rubrics are the grader's own, read from its constitution like the gate's settings; a
request only says how to reach a judge: the `judge.*` endpoints through agentgateway, or
scripted answers offline. Each sealed episode is judged with the same request and verdict
every host uses; the scores become the gating runs' completion and quality, and nothing but
the arms' means leaves the grader.

Design note 103: a judge's call keeps every header its endpoint sends, the meter tag among
them. The grader retries a throttled call itself (the library makes one attempt), so a call
that meets a key past its gateway budget is made once, gives no score and stops the
episode's judging.
"""

import logging
import random
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import yaml
from habitat_core.domain import ModelEndpoint
from habitat_core.gateway import gateway_budget_spent
from habitat_core.judging import (
    JUDGES_DIR,
    JudgeRequest,
    JudgeRubrics,
    JudgeView,
    Rubric,
    SealedJudges,
    judge_request,
    parse_answer,
    scripted_answer,
)
from habitat_core.pacing import Backoff, wait
from habitat_core.survey import SURVEY_FILE, Survey, survey_problems
from habitat_core.traces import sealed_endpoint
from pydantic import ValidationError

log = logging.getLogger("habitat.grader.judging")

# A judge model's answer to one request, through the grader's model route: one attempt.
Complete = Callable[[ModelEndpoint, JudgeRequest], str]
# A rubric's score on one sealed episode, or the reason it has none, as `parse_answer` says it.
Judged = float | str
# Design note 103: the cause a judge's spent gateway budget gives, at the head of its reason.
GATEWAY_BUDGET = "gateway_budget"
# Design note 069: how a throttled judge waits when its endpoint names no backoff.
THROTTLE_BACKOFF = Backoff()
# What LiteLLM and the OpenAI client raise when a connection fails before any answer.
CONNECTION_ERRORS = frozenset(
    {"APIConnectionError", "APITimeoutError", "ConnectError", "ReadError", "RemoteProtocolError"}
)


class GatewayBudgetError(RuntimeError):
    """A judge's key is past its gateway budget (B103.5): never retried, never a score."""


def read_rubrics(constitution: Path) -> JudgeRubrics | None:
    """The grader's rubrics: every valid file of `constitution/judges/`. An invalid file is
    left out (and logged): `habitat validate` names it; the grader judges with the rest."""
    directory = constitution / JUDGES_DIR
    if not directory.is_dir():
        return None
    found: list[Rubric] = []
    for path in sorted(directory.glob("*.yaml")):
        try:
            rubric = Rubric.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (yaml.YAMLError, ValidationError) as error:
            log.warning("judges/%s left out: %s", path.name, str(error)[:200])
            continue
        if rubric.name == path.stem:
            found.append(rubric)
    return JudgeRubrics(rubrics=tuple(found)) if found else None


def read_survey(constitution: Path, roles: Iterable[str]) -> Survey | None:
    """The workspace's survey (design note 175, A5); none without `survey.yaml`. An invalid
    file is left out (and logged), as a rubric is: `habitat validate` names it (B175.8)."""
    path = constitution / SURVEY_FILE
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        log.warning("%s left out: %s", SURVEY_FILE, str(error)[:200])
        return None
    found = survey_problems(data, roles)
    if isinstance(found, tuple):
        log.warning("%s left out: %s", SURVEY_FILE, "; ".join(p.render() for p in found)[:200])
        return None
    return found


def tau_complete(endpoint: ModelEndpoint, request: JudgeRequest) -> str:
    """The judge model through tau2's LiteLLM route, the grader's route to a judge (note 007);
    through agentgateway when the endpoint is governed."""
    # Imported here: importing the grader's modules must not import tau2 (api.py).
    from tau2.data_model.message import SystemMessage, UserMessage
    from tau2.utils import llm_utils

    system, user = request.messages
    # LiteLLM's keyword arguments: the endpoint's parameters (sampling, and the parameters
    # LiteLLM must let through for a role name it does not know), its address and key.
    extra: dict[str, Any] = dict(endpoint.params)
    # Design note 103: one attempt; `judge_call` retries throttling, never a spent budget.
    extra["num_retries"] = 0
    extra["api_base"] = endpoint.base_url
    if endpoint.api_key:
        extra["api_key"] = endpoint.api_key
    reply = llm_utils.generate(
        endpoint.model,
        [
            SystemMessage(role="system", content=system.content),
            UserMessage(role="user", content=user.content),
        ],
        **extra,
    )
    return reply.content if isinstance(reply.content, str) else ""


def judge_role(rubric: Rubric, endpoint: ModelEndpoint) -> bool:
    """Whether a request's endpoint is the rubric's own judge (note 097): its `judge.*` role,
    so the grader's route to the gateway serves the judges and nothing else."""
    return rubric.judge.startswith("judge.") and endpoint.role == rubric.judge


def _causes(error: BaseException) -> Iterator[BaseException]:
    found: BaseException | None = error
    while found is not None:
        yield found
        found = found.__cause__ or found.__context__


def budget_spent(error: BaseException) -> bool:
    """B103.5: agentgateway's answer to a key past its budget, here or in a cause."""
    return any(
        gateway_budget_spent(getattr(e, "status_code", None), str(e)) for e in _causes(error)
    )


def retried(error: BaseException) -> bool:
    """HTTP 429 without the budget marker (throttling), a gateway or server briefly
    unavailable (502 to 504, design note 130 §6), or a connection that failed before any
    answer, here or in a cause: the infrastructure's, retried (note 069)."""
    return any(
        getattr(e, "status_code", None) in (429, 502, 503, 504)
        or type(e).__name__ in CONNECTION_ERRORS
        or "Connection error" in str(e)
        for e in _causes(error)
    )


def judge_call(
    complete: Complete,
    endpoint: ModelEndpoint,
    request: JudgeRequest,
    *,
    sleep: Callable[[float], None] = time.sleep,
    draw: Callable[[], float] = random.random,
) -> str:
    """The judge's answer. A throttled call or a failed connection is tried again after the
    endpoint's backoff; a call that meets a spent gateway budget is not (B103.5)."""
    backoff = endpoint.retry or THROTTLE_BACKOFF
    for attempt in range(1, backoff.attempts + 1):
        try:
            return complete(endpoint, request)
        except Exception as error:
            if budget_spent(error):
                raise GatewayBudgetError(
                    f"the key of {endpoint.role} is past its gateway budget"
                ) from error
            if not retried(error) or attempt == backoff.attempts:
                raise
            sleep(wait(backoff, attempt, draw()))
    raise AssertionError("unreachable")


def _judged(
    rubric: Rubric,
    judges: SealedJudges,
    view: JudgeView,
    complete: Complete,
    sleep: Callable[[float], None],
    draw: Callable[[], float],
) -> Judged | None:
    """One rubric on one sealed episode; none when the request has no judge for it."""
    if judges.scripted is not None:
        answer = scripted_answer(judges.scripted, rubric.name, view)
    elif rubric.name in judges.endpoints:
        named = judges.endpoints[rubric.name]
        if not judge_role(rubric, named):
            # Note 097: the grader calls only its rubric's own judge role.
            log.warning("judge for %s names role %s: not called", rubric.name, named.role)
            return f"the endpoint names {named.role}, not the rubric's judge"
        try:
            # Note 067: a sealed judge's call carries the sealed mark, like the episode's.
            answer = judge_call(
                complete, sealed_endpoint(named), judge_request(rubric, view),
                sleep=sleep, draw=draw,
            )  # fmt: skip
        except GatewayBudgetError as error:
            log.warning("judge %s: %s", rubric.judge, error)
            return f"{GATEWAY_BUDGET}: {error}"
        except Exception as error:  # a failed judge call scores nothing; the gate runs
            log.warning("judge %s failed: %s", rubric.judge, type(error).__name__)
            return f"the judge call failed: {type(error).__name__}"
    else:
        return None
    parsed = parse_answer(answer) if answer is not None else "no answer"
    if isinstance(parsed, str):
        log.info("sealed episode unscored on %s: %s", rubric.name, parsed)
        return parsed
    return parsed[0]


def judge_sealed(
    rubrics: JudgeRubrics,
    judges: SealedJudges,
    view: JudgeView,
    complete: Complete,
    *,
    sleep: Callable[[float], None] = time.sleep,
    draw: Callable[[], float] = random.random,
) -> dict[str, Judged]:
    """Each of the grader's rubrics on one sealed episode: its score, or the reason it has
    none. Feedback is dropped here: it never leaves the grader (B079.5). A judge's spent
    gateway budget stops the episode's judging there (B103.5): no later rubric is judged."""
    found: dict[str, Judged] = {}
    for rubric in rubrics.rubrics:
        judged = _judged(rubric, judges, view, complete, sleep, draw)
        if judged is None:
            continue
        found[rubric.name] = judged
        if judging_stopped(found) is not None:
            break
    return found


def judging_stopped(judged: Mapping[str, Judged]) -> str | None:
    """Why an episode's judging is incomplete (B103.5): the reason a judge's spent gateway
    budget gave, or none."""
    return next(
        (r for r in judged.values() if isinstance(r, str) and r.startswith(f"{GATEWAY_BUDGET}:")),
        None,
    )


def score_of(judged: Mapping[str, Judged], rubric: str) -> float | None:
    """A rubric's score, or none when it was not judged or gave no score."""
    found = judged.get(rubric)
    return found if isinstance(found, float) else None
