"""A reflection call's admission and the gateway's budget answer, below the feature (design note
103): the request's size and count, the maximum output when an endpoint sets none, a budget
answer told apart from throttling through an error's causes, and every answer of the job API
mapped to the round's stop, its retry or a defect."""

import httpx
import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import Usage
from habitat_core.learning import DEFAULT_MAX_OUTPUT, AdmitRequest, estimated_tokens
from litellm.exceptions import RateLimitError

from habitat_learn.core.admission import admit_request, budget_refusal, max_output, prompt_text
from habitat_learn.shell.jobs import JobClient, JobDefectError, JobsUnavailableError, RoundStopped
from habitat_learn.shell.models import GatewayBudgetSpent, Models

BUDGET = '{"error": {"message": "budget_exceeded: the key\'s token budget is exceeded"}}'
ASKED = AdmitRequest(role="reflect.gepa", input_tokens=10, max_output_tokens=100)
ENDPOINT = ModelEndpoint(role="reflect.gepa", model="m", base_url="http://x", governed=True)


def rate_limited(body: str) -> Exception:
    """What DSPy raises for a 429: its own error, caused by LiteLLM's, which carries status and
    body."""
    cause = RateLimitError(message=body, llm_provider="openai", model="scripted")
    try:
        raise RuntimeError("[scripted] rate limited") from cause
    except RuntimeError as error:
        return error


def test_a_prompt_is_its_text_or_its_messages_contents_in_order() -> None:
    assert prompt_text("abc") == "abc"
    messages = [
        {"role": "system", "content": "ab"},
        {"role": "user", "content": [{"type": "text", "text": "cd"}, {"type": "image"}]},
    ]
    assert prompt_text(messages) == "abcd"


def test_the_maximum_output_is_the_endpoints_else_the_default() -> None:
    assert max_output({"max_tokens": 512}) == 512
    assert max_output({}) == DEFAULT_MAX_OUTPUT
    assert max_output({"max_tokens": "512"}) == DEFAULT_MAX_OUTPUT
    assert max_output({"max_tokens": True}) == DEFAULT_MAX_OUTPUT


def test_an_admission_request_carries_the_size_and_the_count_so_far() -> None:
    used = Usage(role="reflect.gepa", calls=2, input_tokens=90, cached_input_tokens=40,
                 output_tokens=7)  # fmt: skip
    asked = admit_request("reflect.gepa", "x" * 400, 512, used)
    assert asked == AdmitRequest(
        role="reflect.gepa", input_tokens=estimated_tokens("x" * 400), max_output_tokens=512,
        used_input_tokens=90, used_cached_input_tokens=40, used_output_tokens=7,
    )  # fmt: skip
    assert admit_request("reflect.gepa", "x", 512, None).used_input_tokens == 0


def test_a_budget_answer_is_read_through_the_errors_causes() -> None:
    found = budget_refusal(rate_limited(BUDGET))
    assert found is not None
    assert "budget_exceeded" in found


def test_throttling_and_other_failures_are_not_a_spent_budget() -> None:
    assert budget_refusal(rate_limited('{"error": {"message": "slow down"}}')) is None
    assert budget_refusal(RuntimeError("budget exceeded, but no status")) is None


def test_a_reflection_call_the_gateway_refused_for_its_budget_stops_the_round() -> None:
    calls: list[object] = []

    def refused(prompt: object) -> str:
        calls.append(prompt)
        raise rate_limited(BUDGET)

    built = Models(build=lambda endpoint: object())
    reflect = built.reflection(ENDPOINT, lambda lm: refused)
    with pytest.raises(GatewayBudgetSpent) as stop:
        reflect("prompt")
    assert stop.value.refused.cause == "gateway_budget"
    assert calls == ["prompt"]


def test_a_throttled_reflection_call_is_raised_as_before() -> None:
    def throttled(prompt: object) -> str:
        raise rate_limited('{"error": {"message": "slow down"}}')

    reflect = Models(build=lambda endpoint: object()).reflection(ENDPOINT, lambda lm: throttled)
    with pytest.raises(RuntimeError):
        reflect("prompt")


def client(status: int, body: object = None) -> JobClient:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/admit"
        assert AdmitRequest.model_validate_json(request.content) == ASKED
        return httpx.Response(status, json=body)

    transport = httpx.MockTransport(handle)
    return JobClient("http://jobs", "t", httpx.Client(base_url="http://jobs", transport=transport))


def test_an_admitted_call_returns() -> None:
    client(200, {"admitted": True}).admit(ASKED)


def test_a_refused_call_stops_the_round_with_controls_cause() -> None:
    with pytest.raises(RoundStopped) as stop:
        client(409, {"cause": "meter", "text": "over the cap"}).admit(ASKED)
    assert stop.value.refused.cause == "meter"


def test_a_job_api_going_away_is_unavailable() -> None:
    with pytest.raises(JobsUnavailableError):
        client(503).admit(ASKED)


@pytest.mark.parametrize(("status", "body"), [(500, None), (404, None), (200, {"admitted": False})])
def test_any_other_answer_is_a_defect(status: int, body: object) -> None:
    with pytest.raises(JobDefectError):
        client(status, body).admit(ASKED)
