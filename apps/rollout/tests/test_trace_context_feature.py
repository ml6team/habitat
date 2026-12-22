"""Step definitions for features/trace_context.feature (design note 150 §4). Offline: the
local MCP server and the local model server of the sealed-traces steps, which record every
request's headers."""

from habitat_core.traces import (
    CASE_HEADER,
    EPISODE_HEADER,
    RUN_HEADER,
    SEALED_HEADER,
    TRACEPARENT_HEADER,
    episode_trace,
    trace_headers,
    trace_ids,
    traced_endpoint,
)
from pytest_bdd import given, parsers, scenarios, then

from habitat_rollout.api import EpisodeRequest

from .test_sealed_traces_feature import *  # noqa: F403
from .test_sealed_traces_feature import Ctx, ToolCtx, episode_body, mcp_headers, resolve_endpoint

# The sealed-traces steps are shared; its scenarios run in their own module only.
for _name in [name for name in dir() if name.startswith("test_")]:
    del globals()[_name]

scenarios("trace_context.feature")

TRACE_HEADERS = (RUN_HEADER, CASE_HEADER, EPISODE_HEADER, TRACEPARENT_HEADER)


@given(
    parsers.parse(
        'an episode request on it marked sealed that also names a trace, with the tool key "{key}"'
    )
)
def sealed_with_trace(tool_ctx: ToolCtx, key: str) -> None:
    assert tool_ctx.mcp is not None
    trace = episode_trace("run-a", "case-1", "ep-1").model_dump(mode="json")
    tool_ctx.request = EpisodeRequest.model_validate(
        {**episode_body(tool_ctx.mcp.url, key), "sealed": True, "trace": trace}
    )


@given(
    parsers.parse(
        'an episode request on it for run "{run}", case "{case}" and episode "{episode}", '
        'with the tool key "{key}"'
    )
)
def traced_request(tool_ctx: ToolCtx, run: str, case: str, episode: str, key: str) -> None:
    assert tool_ctx.mcp is not None
    trace = episode_trace(run, case, episode).model_dump(mode="json")
    tool_ctx.request = EpisodeRequest.model_validate(
        {**episode_body(tool_ctx.mcp.url, key), "trace": trace}
    )
    assert tool_ctx.request.trace is not None


@then("no MCP request carried a run, case, episode or trace context header")
def no_trace_headers(tool_ctx: ToolCtx) -> None:
    for headers in mcp_headers(tool_ctx):
        assert not [name for name in TRACE_HEADERS if name in headers], headers


@then(
    parsers.parse(
        'every MCP request carried the run "{run}", the case "{case}", the episode "{episode}" '
        "and the episode's trace context"
    )
)
def every_traced(tool_ctx: ToolCtx, run: str, case: str, episode: str) -> None:
    expected = trace_headers(run, case, episode)
    trace_id, root = trace_ids(run, episode)
    assert expected[TRACEPARENT_HEADER] == f"00-{trace_id}-{root}-01"
    for headers in mcp_headers(tool_ctx):
        assert {name: headers.get(name) for name in TRACE_HEADERS} == expected, headers


@then("the requests that open the tool session are among them, not only the call")
def opening_too(tool_ctx: ToolCtx) -> None:
    # The headers are the tool client's defaults: the protocol's initialisation and any
    # listing or discovery request carry them as the call does.
    assert len(mcp_headers(tool_ctx)) >= 2


@given(
    parsers.parse(
        'a resolve endpoint on it with the trace headers of run "{run}", case "{case}" and '
        'episode "{episode}"'
    )
)
def traced(ctx: Ctx, run: str, case: str, episode: str) -> None:
    ctx.endpoint = traced_endpoint(resolve_endpoint(ctx), trace_headers(run, case, episode))


@then("the model server received no run, case, episode or trace context header")
def model_untraced(ctx: Ctx) -> None:
    assert len(ctx.server.headers) == 1
    assert not [name for name in TRACE_HEADERS if name in ctx.server.headers[0]]


@then(
    parsers.parse(
        'the model server received the run "{run}", the case "{case}", the episode "{episode}" '
        "and the episode's trace context"
    )
)
def model_traced(ctx: Ctx, run: str, case: str, episode: str) -> None:
    assert len(ctx.server.headers) == 1
    found = ctx.server.headers[0]
    assert {name: found.get(name) for name in TRACE_HEADERS} == trace_headers(run, case, episode)
    assert SEALED_HEADER not in found
