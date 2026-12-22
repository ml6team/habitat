"""The designer's admission, retries and the gateway's budget answer, below the feature (design
note 103): throttling is still retried as EnvHarness's client retried it, a budget answer never
is, each admission names the call's size and the count so far, and every answer of the job API
maps to the search's stop or its failure."""

from typing import Any

import httpx
import litellm
import pytest
from envharness.infra.llm import ChatResponse, LLMClient, Message, ScriptedClient
from habitat_core.learning import DEFAULT_MAX_OUTPUT, AdmitRequest, estimated_tokens
from litellm.exceptions import BadRequestError, RateLimitError, Timeout

from habitat_envsearch.core.admission import is_transient, max_output, prompt_text, retry_wait
from habitat_envsearch.shell.designer import GatewayBudgetSpent, MeteredClient, RetryingClient
from habitat_envsearch.shell.jobs import AdmissionError, JobsEvaluator, SearchStopped

from .test_search_feature import CONTEXT

BUDGET = '{"error": {"message": "budget_exceeded: the key\'s token budget is exceeded"}}'
ASKED = AdmitRequest(role="design.envsearch", input_tokens=10, max_output_tokens=100)


class Failing(LLMClient):
    """Raises the scripted errors in order, then answers."""

    def __init__(self, errors: list[Exception]) -> None:
        self.model_id = "scripted"
        self.errors = errors
        self.calls = 0

    def chat(self, messages: list[Message], tools: Any = None, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return ChatResponse(content="done")


def limited(body: str) -> Exception:
    return RateLimitError(message=body, llm_provider="openai", model="scripted")


def retrying(inner: LLMClient, waits: list[float]) -> RetryingClient:
    return RetryingClient(inner, "design.envsearch", sleep=waits.append, log=lambda _: None)


def test_a_throttled_call_is_retried_as_envharness_retried_it() -> None:
    waits: list[float] = []
    inner = Failing([limited("slow down"), limited("slow down")])
    assert retrying(inner, waits).chat([]).content == "done"
    assert (inner.calls, waits) == (3, [1.0, 2.0])


def test_a_call_still_throttled_after_its_retries_fails() -> None:
    waits: list[float] = []
    inner = Failing([limited("slow down")] * 3)
    with pytest.raises(RateLimitError):
        retrying(inner, waits).chat([])
    assert inner.calls == 3


def test_a_budget_answer_is_never_retried() -> None:
    waits: list[float] = []
    inner = Failing([limited(BUDGET)])
    with pytest.raises(GatewayBudgetSpent) as stop:
        retrying(inner, waits).chat([])
    assert (inner.calls, waits) == (1, [])
    assert stop.value.refused.cause == "gateway_budget"


def test_an_error_envharness_did_not_retry_is_raised_at_once() -> None:
    inner = Failing([BadRequestError(message="bad", model="m", llm_provider="openai")])
    with pytest.raises(BadRequestError):
        retrying(inner, []).chat([])
    assert inner.calls == 1


def test_transient_errors_are_known_by_their_class() -> None:
    assert is_transient(limited("slow down"))
    assert is_transient(Timeout(message="t", model="m", llm_provider="openai"))
    assert not is_transient(ValueError("x"))
    assert [retry_wait(a) for a in range(7)] == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


def test_a_calls_size_is_its_messages_and_its_tools() -> None:
    tools = [{"type": "function", "function": {"name": "propose_candidate"}}]
    assert prompt_text(["ab", "cd"], None) == "abcd"
    assert prompt_text(["ab"], tools).startswith('ab[{"type"')
    assert max_output({"max_tokens": 300}) == 300
    assert max_output({}) == DEFAULT_MAX_OUTPUT


class Asked:
    def __init__(self) -> None:
        self.requests: list[AdmitRequest] = []

    def admit(self, request: AdmitRequest) -> None:
        self.requests.append(request)


def test_each_admission_names_the_size_and_the_designers_count_so_far() -> None:
    raw = litellm.ModelResponse(
        model="scripted",
        usage=litellm.Usage(prompt_tokens=900, completion_tokens=40, total_tokens=940),
    )
    asked = Asked()
    client = MeteredClient(
        ScriptedClient(responder=lambda m, t: ChatResponse(content="", raw=raw)),
        "design.envsearch",
        asked,
        max_output=1024,
    )
    messages = [Message(role="system", content="x" * 40), Message(role="user", content="y" * 40)]
    client.chat(messages)
    client.chat(messages, max_tokens=256)
    first, second = asked.requests
    assert (first.role, first.input_tokens) == ("design.envsearch", estimated_tokens("x" * 80))
    assert (first.max_output_tokens, second.max_output_tokens) == (1024, 256)
    assert (first.used_input_tokens, second.used_input_tokens) == (0, 900)
    assert second.used_output_tokens == 40


def evaluator(answer: httpx.Response | Exception) -> JobsEvaluator:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/jobs/admit"
        assert AdmitRequest.model_validate_json(request.content) == ASKED
        if isinstance(answer, Exception):
            raise answer
        return answer

    transport = httpx.MockTransport(handle)
    return JobsEvaluator(
        "http://jobs", "t", department="shop", context=CONTEXT, verdict="replay",
        client=httpx.Client(base_url="http://jobs", transport=transport),
    )  # fmt: skip


def test_an_admitted_designer_call_returns() -> None:
    evaluator(httpx.Response(200, json={"admitted": True})).admit(ASKED)


def test_a_refused_designer_call_stops_the_search_with_controls_cause() -> None:
    refused = httpx.Response(409, json={"cause": "meter", "text": "over the cap"})
    with pytest.raises(SearchStopped) as stop:
        evaluator(refused).admit(ASKED)
    assert stop.value.refused.cause == "meter"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(503),
        httpx.Response(200, json={"admitted": False}),
        httpx.ConnectError("refused"),
    ],
)
def test_any_other_answer_fails_the_search(answer: httpx.Response | Exception) -> None:
    with pytest.raises(AdmissionError):
        evaluator(answer).admit(ASKED)
