"""The job API as the search's evaluator (design note 027): episodes and solvability checks,
all run and recorded by control; and, since design note 103, the admission of every call of
the designer's model."""

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from habitat_core.context import AgentContext
from habitat_core.environment import EnvVariant
from habitat_core.learning import (
    AdmitRequest,
    Admitted,
    JobRefused,
    JobRequest,
    JobResult,
    VariantCheck,
    VariantVerdict,
)

from habitat_envsearch.core.search import RolloutDigest, Rollouts, Verdict, digest

EPISODE_TIMEOUT = httpx.Timeout(connect=10, read=3600, write=60, pool=10)
# Design note 103: control prices a call from the meter's reading; it never runs anything.
ADMIT_TIMEOUT = httpx.Timeout(connect=10, read=60, write=60, pool=10)
STOPPED = 409
# Design note 156 §4 (D1, B156.16): an episode the job API answers with a server error (a
# session lost by a restarted environment) is played again once, this many seconds later.
RETRY_SECONDS = 30.0


class JobError(Exception):
    def __init__(self, text: str, status: int | None = None) -> None:
        super().__init__(text)
        self.status = status


class SearchStopped(BaseException):
    """Control refused a designer call with 409 (design note 103), or the gateway refused one for
    its key's budget (`GatewayBudgetSpent`). It derives from BaseException, so neither
    EnvHarness's agent nor the designer takes it for a bad reply; the search ends with what it
    found so far."""

    def __init__(self, refused: JobRefused) -> None:
        super().__init__(refused.text)
        self.refused = refused


class AdmissionError(BaseException):
    """The job API answered an admission with neither 200 nor 409, or not at all (design note
    103). The search cannot know whether the call fits, so it fails, as a failed episode
    request fails it: never a bad reply of the designer's, which would cost the call."""


class JobsEvaluator:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        department: str,
        context: AgentContext,
        verdict: Verdict,
        client: httpx.Client | None = None,
        retry_seconds: float = RETRY_SECONDS,
    ) -> None:
        self._client = client or httpx.Client(base_url=url, timeout=EPISODE_TIMEOUT)
        self._headers = {"authorization": f"Bearer {token}", "content-type": "application/json"}
        self.department = department
        self.context = context
        self.verdict: Verdict = verdict
        self.retry_seconds = retry_seconds

    def _post(self, path: str, body: str) -> httpx.Response:
        response = self._client.post(path, content=body, headers=self._headers)
        if response.status_code >= 400:
            raise JobError(
                f"{path} failed ({response.status_code}): {response.text[:300]}",
                response.status_code,
            )
        return response

    def admit(self, request: AdmitRequest) -> None:
        """Ask control before a designer call (design note 103, B103.4). Returns when the call
        is admitted; a refusal raises `SearchStopped` and the call is never made."""
        try:
            response = self._client.post(
                "/jobs/admit",
                content=request.model_dump_json(),
                headers=self._headers,
                timeout=ADMIT_TIMEOUT,
            )
        except httpx.HTTPError as error:
            raise AdmissionError(f"the job API does not answer: {type(error).__name__}") from error
        if response.status_code == STOPPED:
            raise SearchStopped(JobRefused.model_validate(response.json()))
        if response.status_code >= 400:
            raise AdmissionError(
                f"admission failed ({response.status_code}): {response.text[:300]}"
            )
        try:
            Admitted.model_validate(response.json())
        except ValueError as error:
            raise AdmissionError(
                f"admission answered {response.status_code}: {response.text[:300]}"
            ) from error

    def check(self, variant: EnvVariant, tag: str) -> VariantVerdict:
        body = VariantCheck(variant=variant, tag=tag).model_dump_json()
        return VariantVerdict.model_validate(self._post("/jobs/variants/check", body).json())

    def rollouts(
        self, task_id: str, variant: EnvVariant | None, k: int, tag: str, start: int = 0
    ) -> Rollouts:
        """B137.14: the k rollouts at once, read in seed order."""

        def one(seed: int) -> RolloutDigest:
            request = JobRequest(
                department=self.department,
                task_id=task_id,
                seed=seed,
                context=self.context,
                variant=variant,
                tag=tag,
            )
            body = request.model_dump_json()
            try:
                answered = self._post("/jobs/episodes", body)
            except JobError as error:
                # B156.16: a server error is played again once; a second one fails the search.
                if error.status is None or error.status < 500:
                    raise
                time.sleep(self.retry_seconds)
                answered = self._post("/jobs/episodes", body)
            return digest(JobResult.model_validate(answered.json()), seed, self.verdict)

        seeds = range(start, start + k)
        with ThreadPoolExecutor(max_workers=max(1, k), thread_name_prefix="rollout") as pool:
            return Rollouts(digests=tuple(pool.map(one, seeds)))

    def close(self) -> None:
        self._client.close()
