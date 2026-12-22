"""The stub's calibration recorder (design note 088). Pure.

Call records in, from a contract run (note 087) or the gateway's trace store (note 077); a
calibration out: per role, paired samples of a call's latency with its output and thinking
tokens, and the role's characters per token. `apply` gives each stub model the samples of
the roles the `stub` profile routes to it. Sealed calls (note 067) are never read.
"""

import json
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Final, Literal, Self, cast

from pydantic import Field, ValidationError, model_validator

from habitat_stub.core.script import Sample, StubScript, Value

LIMIT: Final = 512
SEALED_ATTRIBUTE: Final = "habitat.sealed"
ROLE_ATTRIBUTE: Final = "habitat.role"
OUTBOUND_ATTRIBUTE: Final = "agentgateway.outbound.kind"
TOOL_ATTRIBUTES: Final = ("mcp.method.name", "gen_ai.tool.call.arguments", "gen_ai.tool.name")

# The `stub` profile's routes in both workspaces' models.yaml: stub model -> role families.
# Design note 099: the stub profile's `flash-*` options name `stub-agent-flash`, the agent
# persona under another name, which replays the agent roles' samples like `stub-agent`.
STUB_ROUTES: Final[Mapping[str, tuple[str, ...]]] = {
    "stub-agent": ("agent.",),
    "stub-agent-flash": ("agent.",),
    "stub-customer": ("customer.",),
    "stub-text": ("judge.", "reflect.", "design."),
    "stub-person": ("person.",),
}

# Where a model call's server span keeps each field: agentgateway v1.5.0's names
# (`crates/agentgateway/src/telemetry/log.rs`, read 10 Oct 2026; unchanged in v1.6.0), and
# `habitat.role`, which Habitat's rendered configuration adds from the key (note 003). Its
# input tokens include the cached ones and its output tokens the thinking ones, as OpenAI's
# usage counts them. The first name present wins; M2b checks them on a real trace store.
SPAN_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "input_tokens": ("gen_ai.usage.input_tokens",),
    "output_tokens": ("gen_ai.usage.output_tokens",),
    "cached_input_tokens": ("gen_ai.usage.cache_read.input_tokens",),
    "reasoning_tokens": ("gen_ai.usage.reasoning_tokens",),
    "status": ("http.status", "http.response.status_code"),
    "model": ("gen_ai.response.model", "gen_ai.request.model"),
    "prompt": ("gen_ai.input.messages",),
    "operation": ("gen_ai.operation.name",),
}
# Whether the span's output tokens already count the thinking tokens (v1.5.0: they do,
# `UsageMetadata::counts`). If a later version stops, the reader adds them.
SPAN_OUTPUT_INCLUDES_REASONING: Final = True


class CallRecord(Value):
    """One model call as recorded (note 088), format version 0."""

    version: Literal[0] = 0
    role: str = Field(min_length=1)
    model: str | None = None
    status: int = Field(ge=100, le=599)
    seconds: float = Field(ge=0, allow_inf_nan=False)
    input_tokens: int | None = Field(default=None, ge=0)
    cached_input_tokens: int | None = Field(default=None, ge=0)
    # Every billed output token, thinking included; `reasoning_tokens` is the thinking part.
    output_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    prompt_chars: int | None = Field(default=None, ge=0)
    source: Literal["contract", "trace_store"] = "contract"

    @model_validator(mode="after")
    def _parts_within_wholes(self) -> Self:
        if (
            self.cached_input_tokens is not None
            and self.input_tokens is not None
            and self.cached_input_tokens > self.input_tokens
        ):
            raise ValueError("cached input tokens are part of the input tokens")
        if (
            self.reasoning_tokens is not None
            and self.output_tokens is not None
            and self.reasoning_tokens > self.output_tokens
        ):
            raise ValueError("reasoning tokens are part of the output tokens")
        return self

    @property
    def measured(self) -> bool:
        """A successful call with its output counted: the only kind that becomes a sample."""
        return self.status == 200 and self.output_tokens is not None


class Read(Value):
    """What a reader found: the records, and the lines or spans it skipped."""

    records: tuple[CallRecord, ...] = ()
    unreadable: int = 0
    sealed: int = 0

    def __add__(self, other: "Read") -> "Read":
        return Read(
            records=(*self.records, *other.records),
            unreadable=self.unreadable + other.unreadable,
            sealed=self.sealed + other.sealed,
        )


def call_records(lines: Iterable[str]) -> Read:
    """A contract run's `calls.jsonl`: one record per line; blank lines are ignored."""
    records: list[CallRecord] = []
    unreadable = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            records.append(CallRecord.model_validate_json(line))
        except ValidationError:
            unreadable += 1
    return Read(records=tuple(records), unreadable=unreadable)


# --- The trace store (OTLP JSON lines, note 077) ----------------------------------------------


def _value(value: Mapping[str, object]) -> object:
    for kind in ("stringValue", "boolValue", "doubleValue"):
        if kind in value:
            return value[kind]
    if "intValue" in value:
        try:
            return int(str(value["intValue"]))
        except ValueError:
            return None
    return None


def _attributes(raw: object) -> dict[str, object]:
    found: dict[str, object] = {}
    for item in cast(list[object], raw) if isinstance(raw, list) else []:
        if isinstance(item, dict):
            entry = cast(dict[str, object], item)
            value = entry.get("value")
            if isinstance(value, dict):
                found[str(entry.get("key"))] = _value(cast(dict[str, object], value))
    return found


def _spans(line: str) -> Iterator[dict[str, object]] | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None

    def walk() -> Iterator[dict[str, object]]:
        for resource in _list(cast(dict[str, object], data).get("resourceSpans")):
            for scope in _list(resource.get("scopeSpans")):
                yield from _list(scope.get("spans"))

    return walk()


def _list(raw: object) -> list[dict[str, object]]:
    items = cast(list[object], raw) if isinstance(raw, list) else []
    return [cast(dict[str, object], i) for i in items if isinstance(i, dict)]


def _field(attributes: Mapping[str, object], name: str) -> object:
    return next((attributes[k] for k in SPAN_FIELDS[name] if k in attributes), None)


def _count(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _nanos(value: object) -> int | None:
    return _count(value)


def prompt_chars(messages: object) -> int | None:
    """Characters in the message contents of a recorded prompt (`gen_ai.input.messages`):
    a JSON list of messages whose content is text or a list of text parts."""
    if isinstance(messages, str):
        try:
            messages = json.loads(messages)
        except ValueError:
            return None
    if not isinstance(messages, list):
        return None
    total = 0
    for message in cast(list[object], messages):
        if not isinstance(message, dict):
            continue
        entry = cast(dict[str, object], message)
        for key in ("content", "parts"):
            total += _text_length(entry.get(key))
    return total


def _text_length(content: object) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(
            _text_length(cast(dict[str, object], part).get("text"))
            + _text_length(cast(dict[str, object], part).get("content"))
            for part in cast(list[object], content)
            if isinstance(part, dict)
        )
    return 0


def _is_model_call(attributes: Mapping[str, object]) -> bool:
    if OUTBOUND_ATTRIBUTE in attributes or any(k in attributes for k in TOOL_ATTRIBUTES):
        return False
    if not isinstance(attributes.get(ROLE_ATTRIBUTE), str):
        return False
    return any(_field(attributes, name) is not None for name in ("operation", "input_tokens"))


def _span_record(span: Mapping[str, object]) -> CallRecord | None:
    attributes = _attributes(span.get("attributes"))
    start, end = _nanos(span.get("startTimeUnixNano")), _nanos(span.get("endTimeUnixNano"))
    status = _count(_field(attributes, "status"))
    output = _count(_field(attributes, "output_tokens"))
    reasoning = _count(_field(attributes, "reasoning_tokens"))
    if start is None or end is None or end < start:
        return None
    if status is None:
        if output is None:
            return None
        status = 200
    if output is not None and reasoning is not None and not SPAN_OUTPUT_INCLUDES_REASONING:
        output += reasoning
    model = _field(attributes, "model")
    try:
        return CallRecord(
            role=str(attributes[ROLE_ATTRIBUTE]),
            model=model if isinstance(model, str) else None,
            status=status,
            seconds=(end - start) / 1e9,
            input_tokens=_count(_field(attributes, "input_tokens")),
            cached_input_tokens=_count(_field(attributes, "cached_input_tokens")),
            output_tokens=output,
            reasoning_tokens=reasoning,
            prompt_chars=prompt_chars(_field(attributes, "prompt")),
            source="trace_store",
        )
    except ValidationError:
        return None


def span_records(lines: Iterable[str]) -> Read:
    """The trace store's lines: one record per model call's server span. Sealed spans are
    counted and skipped first; outbound and tool spans are skipped; a model call's span
    that does not give a record counts as unreadable, and so does a line that is not JSON."""
    records: list[CallRecord] = []
    unreadable = sealed = 0
    for line in lines:
        if not line.strip():
            continue
        spans = _spans(line)
        if spans is None:
            unreadable += 1
            continue
        for span in spans:
            attributes = _attributes(span.get("attributes"))
            if attributes.get(SEALED_ATTRIBUTE) == "true":
                sealed += 1
                continue
            if not _is_model_call(attributes):
                continue
            record = _span_record(span)
            if record is None:
                unreadable += 1
            else:
                records.append(record)
    return Read(records=tuple(records), unreadable=unreadable, sealed=sealed)


# --- The calibration -------------------------------------------------------------------------


class Summary(Value):
    """What the recorded calls looked like, for people: the stub does not replay it."""

    latency_p10: float
    latency_p50: float
    latency_p90: float
    latency_mean: float
    latency_max: float
    input_tokens: float
    cached_input_tokens: float
    output_tokens: float
    reasoning_tokens: float
    cached_share: float | None


class RoleCalibration(Value):
    models: tuple[str, ...] = ()
    # Successful calls with their output counted (each one a sample before thinning).
    calls: int = Field(default=0, ge=0)
    unmeasured: int = Field(default=0, ge=0)
    throttled: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    samples: tuple[Sample, ...] = ()
    chars_per_token: float | None = Field(default=None, gt=0)
    summary: Summary | None = None


class StubCalibration(Value):
    version: Literal[0] = 0
    recorded: str = Field(min_length=1)
    profile: str = Field(min_length=1)
    sources: tuple[str, ...] = ()
    unreadable: int = Field(default=0, ge=0)
    sealed: int = Field(default=0, ge=0)
    roles: dict[str, RoleCalibration] = Field(default_factory=dict[str, RoleCalibration])


def spread[T](items: Sequence[T], k: int) -> tuple[T, ...]:
    """At most k items evenly spaced by rank, the first and the last included."""
    n = len(items)
    if k <= 0 or n == 0:
        return ()
    if n <= k:
        return tuple(items)
    if k == 1:
        return (items[(n - 1) // 2],)
    return tuple(items[round(i * (n - 1) / (k - 1))] for i in range(k))


def percentile(ordered: Sequence[float], p: float) -> float:
    """Nearest rank on sorted values."""
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def _mean(values: Sequence[float]) -> float:
    return round(sum(values) / len(values), 6) if values else 0.0


def _summary(measured: Sequence[CallRecord]) -> Summary | None:
    if not measured:
        return None
    latencies = sorted(r.seconds for r in measured)
    inputs = [r.input_tokens for r in measured if r.input_tokens is not None]
    cached = [r.cached_input_tokens for r in measured if r.cached_input_tokens is not None]
    both = [r for r in measured if r.input_tokens and r.cached_input_tokens is not None]
    share = (
        round(
            sum(r.cached_input_tokens or 0 for r in both) / sum(r.input_tokens or 0 for r in both),
            4,
        )
        if both
        else None
    )
    return Summary(
        latency_p10=percentile(latencies, 10),
        latency_p50=percentile(latencies, 50),
        latency_p90=percentile(latencies, 90),
        latency_mean=_mean(latencies),
        latency_max=latencies[-1],
        input_tokens=_mean([float(v) for v in inputs]),
        cached_input_tokens=_mean([float(v) for v in cached]),
        output_tokens=_mean([float(r.output_tokens or 0) for r in measured]),
        reasoning_tokens=_mean([float(r.reasoning_tokens or 0) for r in measured]),
        cached_share=share,
    )


def _chars_per_token(records: Sequence[CallRecord]) -> float | None:
    paired = [r for r in records if r.prompt_chars and r.input_tokens]
    if not paired:
        return None
    ratio = round(
        sum(r.prompt_chars or 0 for r in paired) / sum(r.input_tokens or 0 for r in paired), 4
    )
    return ratio if ratio > 0 else None


def _sample(record: CallRecord) -> Sample:
    output = record.output_tokens or 0
    return Sample(
        latency=round(record.seconds, 6),
        output_tokens=output,
        reasoning_tokens=min(record.reasoning_tokens or 0, output),
    )


def _role(records: Sequence[CallRecord], limit: int) -> RoleCalibration:
    measured = [r for r in records if r.measured]
    samples = sorted(
        (_sample(r) for r in measured),
        key=lambda s: (s.latency, s.output_tokens, s.reasoning_tokens),
    )
    return RoleCalibration(
        models=tuple(sorted({r.model for r in records if r.model})),
        calls=len(measured),
        unmeasured=sum(1 for r in records if r.status == 200 and r.output_tokens is None),
        throttled=sum(1 for r in records if r.status == 429),
        failed=sum(1 for r in records if r.status not in (200, 429)),
        samples=spread(samples, limit),
        chars_per_token=_chars_per_token([r for r in records if r.status == 200]),
        summary=_summary(measured),
    )


def calibrate(
    read: Read,
    *,
    recorded: str,
    profile: str,
    sources: Sequence[str] = (),
    limit: int = LIMIT,
) -> StubCalibration:
    """Every role's calibration from the records; the same records in any order give the
    same calibration."""
    by_role: dict[str, list[CallRecord]] = {}
    for record in read.records:
        by_role.setdefault(record.role, []).append(record)
    return StubCalibration(
        recorded=recorded,
        profile=profile,
        sources=tuple(sources),
        unreadable=read.unreadable,
        sealed=read.sealed,
        roles={role: _role(by_role[role], limit) for role in sorted(by_role)},
    )


def _pooled(
    calibration: StubCalibration, roles: Sequence[str], limit: int
) -> tuple[tuple[Sample, ...], float | None]:
    """The roles' samples in proportion to their calls, and their weighted characters per
    token."""
    total = sum(calibration.roles[r].calls for r in roles)
    pooled: list[Sample] = []
    for role in roles:
        found = calibration.roles[role]
        share = max(1, round(limit * found.calls / total)) if total else 1
        pooled.extend(spread(found.samples, min(len(found.samples), share)))
    weighted = [
        (calibration.roles[r].chars_per_token, calibration.roles[r].calls)
        for r in roles
        if calibration.roles[r].chars_per_token is not None
    ]
    weight = sum(w for _, w in weighted)
    ratio = round(sum((c or 0) * w for c, w in weighted) / weight, 4) if weight else None
    return tuple(pooled), ratio if ratio else None


def calibrated_roles(calibration: StubCalibration, families: Sequence[str]) -> tuple[str, ...]:
    return tuple(
        role
        for role in sorted(calibration.roles)
        if role.startswith(tuple(families)) and calibration.roles[role].samples
    )


def apply(
    script: StubScript,
    calibration: StubCalibration,
    routes: Mapping[str, Sequence[str]] = STUB_ROUTES,
    limit: int = LIMIT,
) -> StubScript:
    """The script with each routed stub model's persona replaying its roles' samples. A
    model whose roles have no samples, or that the script does not have, is unchanged."""
    models = dict(script.models)
    for model, families in routes.items():
        persona = models.get(model)
        roles = calibrated_roles(calibration, families)
        if persona is None or not roles:
            continue
        samples, ratio = _pooled(calibration, roles, limit)
        models[model] = persona.model_copy(
            update={
                "samples": samples,
                "chars_per_token": ratio if ratio is not None else persona.chars_per_token,
            }
        )
    return script.model_copy(update={"models": models})


def uncalibrated(
    script: StubScript,
    calibration: StubCalibration,
    routes: Mapping[str, Sequence[str]] = STUB_ROUTES,
) -> tuple[str, ...]:
    """The routed stub models the calibration leaves at their configured timing."""
    return tuple(
        model
        for model, families in routes.items()
        if model in script.models and not calibrated_roles(calibration, families)
    )
