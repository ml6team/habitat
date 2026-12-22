"""A client for control's job API (design note 023): episodes in, archives and rewards out.

Design note 109 §6: a bundle proposal climbs the testing ladder's offline rungs through the
same API (`POST /jobs/plugins/ladder`); its 409, 422, 500 and 503 mean what an episode's do.
"""

from collections.abc import Callable

import httpx
from habitat_core.context import AgentContext
from habitat_core.harness import HarnessProfile
from habitat_core.improvers import ImproverConfig
from habitat_core.learning import (
    AdmitRequest,
    Admitted,
    JobRefused,
    JobRequest,
    JobResult,
    LadderRequest,
    LadderResult,
    LearnTask,
    MetaEvaluationRequest,
    MetaEvaluationResult,
    PluginTestRequest,
    PluginTestResult,
    TaskList,
)
from habitat_core.plugins import Plugin

EPISODE_TIMEOUT = httpx.Timeout(connect=10, read=3600, write=60, pool=10)
# A probe round is a whole learning round, and a level-2 probe a whole meta round (note 049).
PROBE_TIMEOUT = httpx.Timeout(connect=10, read=24 * 3600, write=60, pool=10)
# Design note 103: control prices a call from the meter's reading; it never runs anything.
ADMIT_TIMEOUT = httpx.Timeout(connect=10, read=60, write=60, pool=10)
# Design note 109 §6: a climb runs a suite, sealed properties and replays in the sandbox.
LADDER_TIMEOUT = httpx.Timeout(connect=10, read=1800, write=60, pool=10)


class JobError(Exception):
    pass


class JobsUnavailableError(BaseException):
    """The round's job API stopped answering (design note 072): control stopped or restarted,
    or another attempt took the round over. It is not an episode's failure, so it derives from
    BaseException: GEPA catches `Exception` per iteration and would score it, and the learner
    exits 75 instead, to resume from its checkpoint."""


class RoundStopped(BaseException):
    """Control refused an episode with 409 (design note 102): the round's allowance is spent,
    or the run's meter or a gateway budget refuses it (note 103); or control refused a
    reflection call, or the gateway did for its key's budget (note 103, `GatewayBudgetSpent`).
    Like `JobsUnavailableError` it derives from BaseException, so GEPA cannot score it; the
    round returns what its finished iterations found."""

    def __init__(self, refused: JobRefused) -> None:
        super().__init__(refused.text)
        self.refused = refused


class JobDefectError(BaseException):
    """Control answered an episode with an error that is neither the candidate's nor the
    infrastructure's (design note 102): a defect. The learner exits 70 without scoring it."""


# 401: the round's token belongs to another attempt; 502 to 504: control is going away.
UNAVAILABLE = frozenset({401, 502, 503, 504})
# Design note 102: an invalid candidate is the candidate's own fault, and scored.
INVALID = 422
STOPPED = 409


def _episode_answer(response: httpx.Response, what: str = "episode") -> httpx.Response:
    """An episode's answer, or the stop, the invalid candidate or the defect it says
    (design note 102's five outcomes; infrastructure is `_sent`'s)."""
    status = response.status_code
    if status < 400:
        return response
    if status == STOPPED:
        raise RoundStopped(JobRefused.model_validate(response.json()))
    if status == INVALID:
        raise JobError(f"{what} refused ({status}): {response.text[:300]}")
    raise JobDefectError(f"{what} failed ({status}): {response.text[:300]}")


def _admission_answer(response: httpx.Response) -> None:
    """A reflection call's admission (design note 103): admitted, or the stop control names;
    any other answer is a defect, never a reason to call unadmitted."""
    status = response.status_code
    if status == STOPPED:
        raise RoundStopped(JobRefused.model_validate(response.json()))
    if status >= 400:
        raise JobDefectError(f"admission failed ({status}): {response.text[:300]}")
    try:
        Admitted.model_validate(response.json())
    except ValueError as error:
        raise JobDefectError(f"admission answered {status}: {response.text[:300]}") from error


def _sent(send: Callable[[], httpx.Response]) -> httpx.Response:
    try:
        response = send()
    except httpx.TransportError as error:
        raise JobsUnavailableError(
            f"the job API does not answer: {type(error).__name__}"
        ) from error
    if response.status_code in UNAVAILABLE:
        raise JobsUnavailableError(f"the job API answered {response.status_code}")
    return response


class JobClient:
    def __init__(self, url: str, token: str, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(base_url=url, timeout=EPISODE_TIMEOUT)
        self._headers = {"authorization": f"Bearer {token}"}

    def tasks(self) -> TaskList:
        response = _sent(lambda: self._client.get("/jobs/tasks", headers=self._headers))
        if response.status_code >= 400:
            raise JobError(f"listing tasks failed ({response.status_code}): {response.text[:200]}")
        return TaskList.model_validate(response.json())

    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        """One episode. No context runs the agent's active one; a profile runs that harness
        candidate (design note 040)."""
        request = JobRequest(
            department=task.department,
            task_id=task.task_id,
            seed=seed,
            context=context,
            variant=task.variant,
            profile=profile,
        )
        response = _sent(
            lambda: self._client.post(
                "/jobs/episodes",
                content=request.model_dump_json(),
                headers={**self._headers, "content-type": "application/json"},
            )
        )
        return JobResult.model_validate(_episode_answer(response).json())

    def admit(self, request: AdmitRequest) -> None:
        """Ask control before a reflection call (design note 103, B103.4). Returns when the
        call is admitted; a refusal raises `RoundStopped` and the call is never made."""
        response = _sent(
            lambda: self._client.post(
                "/jobs/admit",
                content=request.model_dump_json(),
                headers={**self._headers, "content-type": "application/json"},
                timeout=ADMIT_TIMEOUT,
            )
        )
        _admission_answer(response)

    def ladder(self, request: LadderRequest) -> LadderResult:
        """A bundle proposal up the testing ladder's offline rungs, climbed and recorded by
        control (design note 109 §6). A 422 is the candidate's own fault (`JobError`); 409,
        500 and the unavailable codes mean what they mean for an episode (note 102)."""
        response = _sent(
            lambda: self._client.post(
                "/jobs/plugins/ladder",
                content=request.model_dump_json(),
                headers={**self._headers, "content-type": "application/json"},
                timeout=LADDER_TIMEOUT,
            )
        )
        return LadderResult.model_validate(_episode_answer(response, "ladder").json())

    def run_suite(self, plugin: Plugin) -> PluginTestResult:
        """The plugin's constitution suite in the sandbox, run and recorded by control (note
        052); the learner only reads the result."""
        response = _sent(
            lambda: self._client.post(
                "/jobs/plugins/test",
                content=PluginTestRequest(plugin=plugin).model_dump_json(),
                headers={**self._headers, "content-type": "application/json"},
            )
        )
        if response.status_code >= 400:
            raise JobError(f"plugin test failed ({response.status_code}): {response.text[:300]}")
        return PluginTestResult.model_validate(response.json())

    def meta_evaluation(self, config: ImproverConfig, seed: int) -> MetaEvaluationResult:
        """One probe round under `config` on `seed`, run by control (design note 049)."""
        request = MetaEvaluationRequest(config=config, seed=seed)
        response = _sent(
            lambda: self._client.post(
                "/jobs/meta-evaluations",
                content=request.model_dump_json(),
                headers={**self._headers, "content-type": "application/json"},
                timeout=PROBE_TIMEOUT,
            )
        )
        if response.status_code >= 400:
            raise JobError(f"probe failed ({response.status_code}): {response.text[:300]}")
        return MetaEvaluationResult.model_validate(response.json())

    def close(self) -> None:
        self._client.close()
