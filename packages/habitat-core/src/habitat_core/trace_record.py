"""The trace record's values and rules (design note 150 §4 and §5). Pure.

A stored span is an OpenTelemetry span with nothing renamed: `Span` holds it as the collector
delivered it (OTLP over HTTP as JSON), and `otlp_span` writes it back, attribute for attribute.
What Habitat asks by is derived once from it (`derive`): the kind of call, its run, work,
episode and case, its role, model, tool, status and token counts. A `Call` is what a page
reads of a model or a tool span. An episode's turns are read from its calls in order of start
and never stored (`turns`).
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Literal, cast

from pydantic import Field, JsonValue

from .domain import Value
from .meter import parse_tag
from .otlp import attributes as plain_attributes
from .traces import (
    AGENT_ATTRIBUTE,
    CASE_ATTRIBUTE,
    CONTROL_SCOPE,
    DEPARTMENT_ATTRIBUTE,
    ENVIRONMENT_ATTRIBUTE,
    EPISODE_ATTRIBUTE,
    METER_ATTRIBUTE,
    ROLE_ATTRIBUTE,
    ROOT_SPAN_NAME,
    RUN_ATTRIBUTE,
    SEALED_ATTRIBUTE,
    SESSION_ATTRIBUTE,
    trace_ids,
)

CallKind = Literal["model", "tool", "other", "episode"]
# OpenTelemetry's status code for an error, and its span kind for an internal span.
STATUS_ERROR = 2
KIND_INTERNAL = 1

OPERATION = "gen_ai.operation.name"
REQUEST_MODEL = "gen_ai.request.model"
RESPONSE_MODEL = "gen_ai.response.model"
INPUT_TOKENS = "gen_ai.usage.input_tokens"
CACHED_INPUT_TOKENS = "gen_ai.usage.cache_read.input_tokens"
OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
# Design note 163 §2: the GenAI conventions v0.1.0 name it `reasoning.output_tokens`; the pinned
# gateway emits the older `reasoning_tokens`. Both are read, the current first; none renamed.
REASONING_TOKENS = "gen_ai.usage.reasoning_tokens"
REASONING_TOKENS_NAMES = ("gen_ai.usage.reasoning.output_tokens", REASONING_TOKENS)
CACHE_WRITE_TOKENS_NAMES = (
    "gen_ai.usage.cache_write.input_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
)
PROVIDER_NAMES = ("gen_ai.provider.name", "gen_ai.system")
# Operations that are no model call (note 163 §2): a tool's, and an agent's or a workflow's.
TOOL_OPERATION = "execute_tool"
OTHER_OPERATIONS = frozenset({"invoke_agent", "invoke_workflow", "create_agent", "plan"})
INPUT_MESSAGES = "gen_ai.input.messages"
OUTPUT_MESSAGES = "gen_ai.output.messages"
MCP_METHOD = "mcp.method.name"
MCP_TARGET = "mcp.target"
TOOL_CALL = "tools/call"
TOOL_NAME = "gen_ai.tool.name"
TOOL_ARGUMENTS = "gen_ai.tool.call.arguments"
TOOL_RESULT = "gen_ai.tool.call.result"
HTTP_STATUS = "http.status"
# What a span must carry (note 150 §4), beside Habitat's own attributes; a contract test
# holds the pinned gateway to it.
MODEL_SPAN_ATTRIBUTES = (
    OPERATION,
    "gen_ai.provider.name",
    REQUEST_MODEL,
    RESPONSE_MODEL,
    INPUT_TOKENS,
    CACHED_INPUT_TOKENS,
    OUTPUT_TOKENS,
    REASONING_TOKENS,
    INPUT_MESSAGES,
    OUTPUT_MESSAGES,
    HTTP_STATUS,
)
TOOL_SPAN_ATTRIBUTES = (
    MCP_METHOD,
    MCP_TARGET,
    TOOL_NAME,
    TOOL_ARGUMENTS,
    TOOL_RESULT,
    HTTP_STATUS,
)


class Span(Value):
    """One OpenTelemetry span as received: the OTLP JSON span's own fields, with its resource
    and scope beside it. `attributes`, `events` and `links` are OTLP's lists, kept whole."""

    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    trace_state: str = ""
    flags: int | None = None
    name: str
    kind: int = 0
    start_time_unix_nano: int
    end_time_unix_nano: int
    status_code: int = 0
    status_message: str = ""
    attributes: tuple[JsonValue, ...] = ()
    events: tuple[JsonValue, ...] = ()
    links: tuple[JsonValue, ...] = ()
    # The resource's `attributes` and, when it has one, `schemaUrl`; the scope's `name`,
    # `version` and `attributes`: each as OTLP JSON.
    resource: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    scope: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])


class SessionKey(Value):
    """Whose env session a recorded tool span names (B150.23)."""

    run: str
    episode: str
    case: str | None = None


Sessions = Callable[[str], SessionKey | None]


class Derived(Value):
    """A span's derived columns (note 150 §4), computed once when its row is written."""

    call: CallKind
    sealed: bool = False
    run: str | None = None
    work: str | None = None
    episode: str | None = None
    case_id: str | None = None
    role: str | None = None
    model: str | None = None
    tool: str | None = None
    http_status: int | None = None
    failed: bool = False
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    # Note 163 §2: read from the current name, else an older one; not stored as columns.
    provider: str | None = None
    cache_write_tokens: int | None = None


class Call(Value):
    """A model call or a tool call of an episode, as a page reads it. `sent` and `answered` are
    the payload as recorded (a model call's input and output messages, a tool call's arguments
    and result); both are None when payloads were not asked for."""

    span: str
    trace: str
    kind: Literal["model", "tool"]
    role: str | None = None
    started_ns: int
    ended_ns: int
    failed: bool = False
    http_status: int | None = None
    model: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    tool: str | None = None
    target: str | None = None
    sent: str | None = None
    answered: str | None = None


class Turn(Value):
    """Note 150 §5: one answered model call, the failed attempts before it and the tool calls
    after it. `failed` marks a turn of failed attempts that no answered call followed."""

    turn: int = Field(ge=1)
    speaker: Literal["agent", "customer"]
    agent: str | None = None
    part: str | None = None
    failed: bool = False
    calls: tuple[Call, ...]


# Reading and writing OTLP JSON


def _text(found: object) -> str:
    return found if isinstance(found, str) else ""


def _nanos(found: object) -> int:
    return int(str(found)) if isinstance(found, int | str) and str(found).isdigit() else 0


def _list(found: object) -> tuple[JsonValue, ...]:
    return tuple(cast(list[JsonValue], found)) if isinstance(found, list) else ()


def _object(found: object) -> dict[str, JsonValue]:
    return dict(cast(dict[str, JsonValue], found)) if isinstance(found, dict) else {}


def span_of(
    record: Mapping[str, object],
    resource: Mapping[str, JsonValue],
    scope: Mapping[str, JsonValue],
) -> Span | None:
    """One OTLP JSON span as a `Span`, or None when it has no ids."""
    trace_id, span_id = _text(record.get("traceId")), _text(record.get("spanId"))
    if not trace_id or not span_id:
        return None
    status = _object(record.get("status"))
    code = status.get("code", 0)
    flags = record.get("flags")
    kind = record.get("kind", 0)
    return Span(
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id=_text(record.get("parentSpanId")) or None,
        trace_state=_text(record.get("traceState")),
        flags=flags if isinstance(flags, int) else None,
        name=_text(record.get("name")),
        kind=kind if isinstance(kind, int) else 0,
        start_time_unix_nano=_nanos(record.get("startTimeUnixNano")),
        end_time_unix_nano=_nanos(record.get("endTimeUnixNano")),
        status_code=code if isinstance(code, int) else 0,
        status_message=_text(status.get("message")),
        attributes=_list(record.get("attributes")),
        events=_list(record.get("events")),
        links=_list(record.get("links")),
        resource=dict(resource),
        scope=dict(scope),
    )


def spans_of(export: object) -> Iterator[Span]:
    """Every span of one OTLP JSON export (`resourceSpans`, `scopeSpans`, `spans`), each with
    its resource and its scope."""
    for resource_spans in _list(_object(export).get("resourceSpans")):
        held = _object(resource_spans)
        resource = _object(held.get("resource"))
        if "schemaUrl" in held:
            resource = {**resource, "schemaUrl": held["schemaUrl"]}
        for scope_spans in _list(held.get("scopeSpans")):
            scoped = _object(scope_spans)
            scope = _object(scoped.get("scope"))
            for record in _list(scoped.get("spans")):
                found = span_of(_object(record), resource, scope)
                if found is not None:
                    yield found


def otlp_span(span: Span) -> dict[str, JsonValue]:
    """The span as OTLP JSON: what `span_of` read, key for key."""
    found: dict[str, JsonValue] = {"traceId": span.trace_id, "spanId": span.span_id}
    if span.parent_span_id:
        found["parentSpanId"] = span.parent_span_id
    if span.trace_state:
        found["traceState"] = span.trace_state
    if span.flags is not None:
        found["flags"] = span.flags
    found["name"] = span.name
    found["kind"] = span.kind
    found["startTimeUnixNano"] = str(span.start_time_unix_nano)
    found["endTimeUnixNano"] = str(span.end_time_unix_nano)
    found["attributes"] = list(span.attributes)
    if span.events:
        found["events"] = list(span.events)
    if span.links:
        found["links"] = list(span.links)
    status: dict[str, JsonValue] = {}
    if span.status_code:
        status["code"] = span.status_code
    if span.status_message:
        status["message"] = span.status_message
    found["status"] = status
    return found


_Object = dict[str, JsonValue]


def otlp_export(spans: Iterable[Span]) -> dict[str, JsonValue]:
    """Spans as one OTLP JSON export, grouped by resource and then by scope, in the order
    given."""
    resources: list[tuple[_Object, list[tuple[_Object, list[Span]]]]] = []
    for span in spans:
        scopes = next((held for resource, held in resources if resource == span.resource), None)
        if scopes is None:
            scopes = list[tuple[_Object, list[Span]]]()
            resources.append((span.resource, scopes))
        batch = next((held for scope, held in scopes if scope == span.scope), None)
        if batch is None:
            batch = list[Span]()
            scopes.append((span.scope, batch))
        batch.append(span)
    exported: list[JsonValue] = []
    for resource, scopes in resources:
        entry: dict[str, JsonValue] = {
            "resource": {k: v for k, v in resource.items() if k != "schemaUrl"},
            "scopeSpans": [
                {"scope": scope, "spans": [otlp_span(s) for s in batch]} for scope, batch in scopes
            ],
        }
        if "schemaUrl" in resource:
            entry["schemaUrl"] = resource["schemaUrl"]
        exported.append(entry)
    return {"resourceSpans": exported}


# The derived columns


def _int(found: object) -> int | None:
    return found if isinstance(found, int) and not isinstance(found, bool) else None


def _str(found: object) -> str | None:
    return found if isinstance(found, str) and found else None


def is_sealed(span: Span) -> bool:
    """Whether the span carries the sealed mark, whatever its value: the record refuses it
    (note 150 §4, the walls)."""
    return SEALED_ATTRIBUTE in plain_attributes(list(span.attributes))


def environment_of(span: Span) -> str | None:
    """The environment the span names (design note 159 §2a, B159.23); none when it names none."""
    return _str(plain_attributes(list(span.attributes)).get(ENVIRONMENT_ATTRIBUTE))


def _first(found: Mapping[str, object], names: Sequence[str]) -> object:
    return next((found[n] for n in names if found.get(n) is not None), None)


def kind_of(span: Span) -> CallKind:
    """The kind's rule (note 150 §4; note 088's rule for a model call; note 163 §2: a tool's
    operation is a tool call, an agent's or a workflow's is neither)."""
    found = plain_attributes(list(span.attributes))
    if span.scope.get("name") == CONTROL_SCOPE:
        return "episode"
    operation = found.get(OPERATION)
    if operation == TOOL_OPERATION:
        return "tool"
    if operation in OTHER_OPERATIONS:
        return "other"
    if OPERATION in found or INPUT_TOKENS in found:
        return "model"
    if found.get(MCP_METHOD) == TOOL_CALL:
        return "tool"
    return "other"


def derive(span: Span, sessions: Sessions | None = None) -> Derived:
    """The span's derived columns. `sessions` answers whose env session a recorded tool span
    names, for spans older than the run, case and episode attributes (B150.23)."""
    found = plain_attributes(list(span.attributes))
    call = kind_of(span)
    tag = parse_tag(_str(found.get(METER_ATTRIBUTE)))
    run = _str(found.get(RUN_ATTRIBUTE)) or (tag.account if tag else None)
    episode = _str(found.get(EPISODE_ATTRIBUTE)) or (tag.episode if tag else None)
    case = _str(found.get(CASE_ATTRIBUTE))
    session = _str(found.get(SESSION_ATTRIBUTE))
    if session and sessions is not None and (episode is None or case is None or run is None):
        key = sessions(session)
        if key is not None and (episode is None or (key.episode == episode and key.run == run)):
            run, episode, case = run or key.run, episode or key.episode, case or key.case
    status = _int(found.get(HTTP_STATUS))
    return Derived(
        call=call,
        sealed=SEALED_ATTRIBUTE in found,
        run=run,
        work=tag.work if tag else None,
        episode=episode,
        case_id=case,
        role=_str(found.get(ROLE_ATTRIBUTE)),
        model=_str(found.get(REQUEST_MODEL)) or _str(found.get(RESPONSE_MODEL)),
        tool=_str(found.get(TOOL_NAME)),
        http_status=status,
        failed=span.status_code == STATUS_ERROR or (call == "model" and status is None),
        input_tokens=_int(found.get(INPUT_TOKENS)),
        cached_input_tokens=_int(found.get(CACHED_INPUT_TOKENS)),
        output_tokens=_int(found.get(OUTPUT_TOKENS)),
        reasoning_tokens=_int(_first(found, REASONING_TOKENS_NAMES)),
        provider=_str(_first(found, PROVIDER_NAMES)),
        cache_write_tokens=_int(_first(found, CACHE_WRITE_TOKENS_NAMES)),
    )


def call_of(span: Span, derived: Derived, payloads: bool = False) -> Call | None:
    """The span as a call a page reads, or None when it is no model or tool call."""
    if derived.call not in ("model", "tool"):
        return None
    found = plain_attributes(list(span.attributes)) if payloads or derived.call == "tool" else {}
    sent = answered = None
    if payloads:
        keys = (
            (INPUT_MESSAGES, OUTPUT_MESSAGES)
            if derived.call == "model"
            else (TOOL_ARGUMENTS, TOOL_RESULT)
        )
        sent, answered = _str(found.get(keys[0])), _str(found.get(keys[1]))
    return Call(
        span=span.span_id,
        trace=span.trace_id,
        kind="model" if derived.call == "model" else "tool",
        role=derived.role,
        started_ns=span.start_time_unix_nano,
        ended_ns=span.end_time_unix_nano,
        failed=derived.failed,
        http_status=derived.http_status,
        model=derived.model,
        input_tokens=derived.input_tokens,
        cached_input_tokens=derived.cached_input_tokens,
        output_tokens=derived.output_tokens,
        reasoning_tokens=derived.reasoning_tokens,
        tool=derived.tool,
        target=_str(found.get(MCP_TARGET)),
        sent=sent,
        answered=answered,
    )


def _attribute(key: str, value: str) -> JsonValue:
    return {"key": key, "value": {"stringValue": value}}


def root_span(
    *,
    run: str,
    case: str,
    episode: str,
    agent: str,
    department: str,
    started: datetime,
    ended: datetime,
) -> Span:
    """Note 150 §4: the episode's root span, control's: named `habitat.episode`, the computed
    ids, no parent, start and end from the episode's events."""
    trace_id, span_id = trace_ids(run, episode)
    return Span(
        trace_id=trace_id,
        span_id=span_id,
        flags=1,
        name=ROOT_SPAN_NAME,
        kind=KIND_INTERNAL,
        start_time_unix_nano=_unix_nano(started),
        end_time_unix_nano=_unix_nano(ended),
        attributes=(
            _attribute(RUN_ATTRIBUTE, run),
            _attribute(CASE_ATTRIBUTE, case),
            _attribute(EPISODE_ATTRIBUTE, episode),
            _attribute(AGENT_ATTRIBUTE, agent),
            _attribute(DEPARTMENT_ATTRIBUTE, department),
        ),
        resource={"attributes": [_attribute("service.name", "habitat-control")]},
        scope={"name": CONTROL_SCOPE},
    )


def _unix_nano(at: datetime) -> int:
    return int(at.replace(microsecond=0).timestamp()) * 1_000_000_000 + at.microsecond * 1000


# A turn


def speaker_of(role: str | None) -> tuple[Literal["agent", "customer"], str | None, str | None]:
    """A role's speaker, agent and part: the customer when it begins `customer.`; else the
    agent named in `agent.<name>.<part>`, its part the role's last field (a tool call's role,
    `agent.<name>`, has none)."""
    fields = (role or "").split(".")
    if fields[0] == "customer":
        return "customer", None, None
    if fields[0] == "agent" and len(fields) >= 2:
        return "agent", fields[1], fields[-1] if len(fields) >= 3 else None
    return "agent", None, None


def ordered(calls: Iterable[Call]) -> tuple[Call, ...]:
    """Calls in order of start; ties, which do not occur in the record, by span id."""
    return tuple(sorted(calls, key=lambda c: (c.started_ns, c.span)))


def turns(calls: Sequence[Call]) -> tuple[Turn, ...]:
    """Note 150 §5: an episode's turns from its model and tool calls. An answered model call
    opens a turn; a failed one is an attempt of the next turn of the same role, or, with no
    such turn after it, a turn of its own, marked failed; a tool call belongs to the open turn
    of its agent, or opens one. Numbered from 1."""
    inorder = ordered(calls)
    last_answered: dict[str | None, int] = {}
    for index, call in enumerate(inorder):
        if call.kind == "model" and not call.failed:
            last_answered[call.role] = index
    opened: list[tuple[Literal["agent", "customer"], str | None, str | None, bool, list[Call]]] = []
    attempts: dict[str | None, list[Call]] = {}
    open_turn: dict[str | None, int] = {}
    for index, call in enumerate(inorder):
        speaker, agent, part = speaker_of(call.role)
        if call.kind == "tool":
            at = open_turn.get(agent)
            if at is None:
                opened.append(("agent", agent, None, False, [call]))
                open_turn[agent] = len(opened) - 1
            else:
                opened[at][4].append(call)
        elif not call.failed:
            opened.append((speaker, agent, part, False, [*attempts.pop(call.role, []), call]))
            if speaker == "agent":
                open_turn[agent] = len(opened) - 1
        elif last_answered.get(call.role, -1) > index:
            attempts.setdefault(call.role, []).append(call)
        else:
            opened.append((speaker, agent, part, True, [call]))
    return tuple(
        Turn(turn=n, speaker=speaker, agent=agent, part=part, failed=failed, calls=tuple(held))
        for n, (speaker, agent, part, failed, held) in enumerate(opened, start=1)
    )
