"""The sealed mark and the meter tag on model calls (design notes 067 and 103). Pure.

The grader adds one HTTP header to every model endpoint it hands out for a sealed episode or
sealed triage. LiteLLM sends a model endpoint's `extra_headers` with every call, so the rollout
(through DSPy) and τ's customer simulator send it unchanged; agentgateway records it on its
spans as `habitat.sealed`, and the collector's advisory pipelines drop spans that carry it.

Design note 103: control adds the meter tag (`<account>/<work>/<episode>`) the same way, so
every model call names who pays and for what; agentgateway records it as `habitat.meter`.
"""

from collections.abc import Mapping
from urllib.parse import quote

from pydantic import JsonValue

from .canonical import sha256_hex
from .domain import ModelEndpoint, Value

SEALED_HEADER = "habitat-sealed"
SEALED_ATTRIBUTE = "habitat.sealed"
METER_HEADER = "habitat-meter"
METER_ATTRIBUTE = "habitat.meter"
# Design note 150 §4: the run, the case and the episode of every call of an open episode, and
# the episode's trace context. agentgateway records the first three as the attributes beside
# them and joins the trace the fourth names.
RUN_HEADER = "habitat-run"
RUN_ATTRIBUTE = "habitat.run"
CASE_HEADER = "habitat-case"
CASE_ATTRIBUTE = "habitat.case"
EPISODE_HEADER = "habitat-episode"
EPISODE_ATTRIBUTE = "habitat.episode"
# Design note 159 §2a (B159.23): the environment a span belongs to. The gateway records it as
# a constant on every span; the collector's record pipeline drops a span without it.
ENVIRONMENT_ATTRIBUTE = "habitat.environment"
TRACEPARENT_HEADER = "traceparent"
# The root span control writes when the episode ends, and its scope.
ROOT_SPAN_NAME = "habitat.episode"
CONTROL_SCOPE = "habitat.control"
AGENT_ATTRIBUTE = "habitat.agent"
DEPARTMENT_ATTRIBUTE = "habitat.department"
ROLE_ATTRIBUTE = "habitat.role"
SESSION_ATTRIBUTE = "habitat.session"
# LiteLLM's parameter for headers sent with every call.
EXTRA_HEADERS = "extra_headers"


def _headers(endpoint: ModelEndpoint) -> dict[str, JsonValue]:
    found = endpoint.params.get(EXTRA_HEADERS)
    return dict(found) if isinstance(found, dict) else {}


def sealed_endpoint(endpoint: ModelEndpoint) -> ModelEndpoint:
    """The endpoint with the sealed header added beside the headers it already sends."""
    headers = {**_headers(endpoint), SEALED_HEADER: "true"}
    return endpoint.model_copy(update={"params": {**endpoint.params, EXTRA_HEADERS: headers}})


def is_sealed(endpoint: ModelEndpoint) -> bool:
    return _headers(endpoint).get(SEALED_HEADER) == "true"


def metered_endpoint(endpoint: ModelEndpoint, tag: str) -> ModelEndpoint:
    """The endpoint with the meter tag added beside the headers it already sends (B103.1)."""
    headers = {**_headers(endpoint), METER_HEADER: tag}
    return endpoint.model_copy(update={"params": {**endpoint.params, EXTRA_HEADERS: headers}})


def meter_tag_of(endpoint: ModelEndpoint) -> str | None:
    found = _headers(endpoint).get(METER_HEADER)
    return found if isinstance(found, str) else None


def trace_ids(run: str, episode: str) -> tuple[str, str]:
    """Design note 150 §4: an episode's trace id and its root span's id: the first 32 hex
    characters of the SHA-256 of `<run>/<episode>`, and the next 16. Anyone holding the run and
    the episode can compute both."""
    digest = sha256_hex(f"{run}/{episode}")
    return digest[:32], digest[32:48]


def traceparent(run: str, episode: str) -> str:
    """The W3C trace context of an episode's calls. The last field says "sampled": the gateway
    records nothing for a request that says otherwise."""
    trace_id, span_id = trace_ids(run, episode)
    return f"00-{trace_id}-{span_id}-01"


def _header_value(text: str) -> str:
    """A header's value: visible ASCII as it is, anything else percent-encoded, so an id with
    another character still sends a header."""
    return quote(text, safe="!#$&'()*+,-./:;<=>?@[]^_`{|}~ ")


def trace_headers(run: str, case: str, episode: str) -> dict[str, str]:
    """Design note 150 §4: the four headers of every model call and every tool-protocol request
    of an open episode. A sealed episode sends none of them (B150.12)."""
    return {
        RUN_HEADER: _header_value(run),
        CASE_HEADER: _header_value(case),
        EPISODE_HEADER: _header_value(episode),
        TRACEPARENT_HEADER: traceparent(run, episode),
    }


def traced_endpoint(endpoint: ModelEndpoint, headers: Mapping[str, str]) -> ModelEndpoint:
    """The endpoint with an episode's trace headers added beside the headers it already sends."""
    merged = {**_headers(endpoint), **headers}
    return endpoint.model_copy(update={"params": {**endpoint.params, EXTRA_HEADERS: merged}})


class EpisodeTrace(Value):
    """Design note 150 §4: the one optional field of the rollout's episode request: the run,
    the case and the episode of an open episode, and its trace context. The rollout copies it
    into the tool client's default headers and does nothing else with it."""

    run: str
    case: str
    episode: str
    traceparent: str


def episode_trace(run: str, case: str, episode: str) -> EpisodeTrace:
    return EpisodeTrace(run=run, case=case, episode=episode, traceparent=traceparent(run, episode))


def headers_of(trace: EpisodeTrace) -> dict[str, str]:
    """The four headers a trace field stands for; equal to `trace_headers` of its keys."""
    return {
        RUN_HEADER: _header_value(trace.run),
        CASE_HEADER: _header_value(trace.case),
        EPISODE_HEADER: _header_value(trace.episode),
        TRACEPARENT_HEADER: trace.traceparent,
    }
