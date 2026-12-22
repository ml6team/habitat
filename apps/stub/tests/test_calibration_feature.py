"""Step definitions for features/calibration.feature (design note 088). Offline.

The fixtures are recorded formats, not recordings of hosted models: `contract_calls.jsonl`
is in the format the contract run writes (note 087), `trace_store.jsonl` in the collector's
OTLP JSON lines with agentgateway v1.5.0's attribute names. Their numbers are illustrative.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_stub.__main__ import main
from habitat_stub.core.calibration import (
    CallRecord,
    Read,
    StubCalibration,
    apply,
    calibrate,
    call_records,
    span_records,
)
from habitat_stub.core.script import Sample, StubScript, Timing, default_script
from habitat_stub.shell.ledger import load_calibration, load_script

from .conftest import FIXTURES, prompts
from .stubs import Sleeper, app_for, post, post_all

scenarios("calibration.feature")

DSPY = prompts("dspy_prompts.json")
TAU = prompts("tau_customer.json")


class Ctx:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.read = Read()
        self.records: list[CallRecord] = []
        self.calibration: StubCalibration | None = None
        self.script: StubScript = default_script()
        self.sleeper = Sleeper()
        self.response: httpx.Response | None = None
        self.limit = 512
        self.out: Path | None = None
        self.printed = ""
        self.first: list[tuple[float, int]] = []
        self.second: list[tuple[float, int]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def key(sample: Sample) -> tuple[float, int, int]:
    return (sample.latency, sample.output_tokens, sample.reasoning_tokens)


def record(role: str, status: int = 200, seconds: float = 1.0, **fields: Any) -> CallRecord:
    defaults: dict[str, Any] = (
        {"input_tokens": 1000, "cached_input_tokens": 0, "output_tokens": 100}
        if status == 200
        else {}
    )
    return CallRecord(role=role, status=status, seconds=seconds, **{**defaults, **fields})


def found(ctx: Ctx) -> StubCalibration:
    assert ctx.calibration is not None
    return ctx.calibration


def span_line(attributes: dict[str, Any], seconds: float = 1.0) -> str:
    def attribute(key: str, value: Any) -> dict[str, Any]:
        if isinstance(value, int):
            return {"key": key, "value": {"intValue": str(value)}}
        return {"key": key, "value": {"stringValue": value}}

    span = {
        "traceId": "1" * 32,
        "spanId": "1" * 16,
        "startTimeUnixNano": "1000000000",
        "endTimeUnixNano": str(1_000_000_000 + int(seconds * 1e9)),
        "attributes": [attribute(k, v) for k, v in attributes.items()],
    }
    return json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]})


def calibration_of(samples: dict[str, list[Sample]], ratio: float | None = None) -> StubCalibration:
    roles = {
        role: {"calls": len(found), "samples": [s.model_dump() for s in found]}
        | ({"chars_per_token": ratio} if ratio is not None else {})
        for role, found in samples.items()
    }
    return StubCalibration.model_validate(
        {"recorded": "2026-10-10", "profile": "fast", "roles": roles}
    )


# --- Given ----------------------------------------------------------------------------------


@given(parsers.parse('a trace store line holding a sealed model call\'s span for "{role}"'))
def sealed_span(ctx: Ctx, role: str) -> None:
    ctx.lines = [
        span_line(
            {
                "habitat.role": role,
                "habitat.sealed": "true",
                "gen_ai.operation.name": "chat",
                "gen_ai.usage.input_tokens": 5000,
                "gen_ai.usage.output_tokens": 300,
                "http.status": 200,
            }
        )
    ]


@given(
    "call records with a line that is not JSON, a negative output count, more cached than "
    "input tokens and more reasoning than output tokens"
)
def bad_records(ctx: Ctx) -> None:
    base = {"version": 0, "role": "agent.ava.resolve", "status": 200, "seconds": 1.0}
    ctx.lines = [
        "{not json",
        json.dumps({**base, "input_tokens": 10, "output_tokens": -1}),
        json.dumps({**base, "input_tokens": 10, "cached_input_tokens": 11, "output_tokens": 5}),
        json.dumps({**base, "input_tokens": 10, "output_tokens": 5, "reasoning_tokens": 6}),
    ]


@given(parsers.parse('one good record for "{role}"'))
def good_record(ctx: Ctx, role: str) -> None:
    ctx.lines.append(record(role).model_dump_json())


@given(parsers.parse('{n:d} throttled calls for "{role}"'))
def throttled_calls(ctx: Ctx, n: int, role: str) -> None:
    ctx.records.extend(record(role, status=429, seconds=0.2) for _ in range(n))


@given(
    parsers.parse(
        "{ok:d} successful calls, {throttled:d} throttled calls and 1 call answered 400 for "
        '"{role}"'
    )
)
def mixed_calls(ctx: Ctx, ok: int, throttled: int, role: str) -> None:
    ctx.records.extend(record(role, seconds=1.0 + i) for i in range(ok))
    ctx.records.extend(record(role, status=429, seconds=0.1) for _ in range(throttled))
    ctx.records.append(record(role, status=400, seconds=0.1))


@given("the recorded trace store fixture")
def trace_fixture(ctx: Ctx) -> None:
    ctx.lines = (FIXTURES / "trace_store.jsonl").read_text().splitlines()


@given(
    parsers.parse(
        '{n:d} successful calls for "{role}" with latencies from {low:g} to {high:g} seconds'
    )
)
def many_calls(ctx: Ctx, n: int, role: str, low: float, high: float) -> None:
    step = (high - low) / (n - 1)
    # Recorded out of order, so the limit's choice cannot follow the arrival order.
    order = sorted(range(n), key=lambda i: (i * 7919) % n)
    ctx.records.extend(
        record(role, seconds=round(low + i * step, 6), output_tokens=100 + i % 50) for i in order
    )


@given(
    parsers.parse(
        'successful calls for "{role}" of 1.0, 2.0, 3.0 and 4.0 seconds with {chars:d} prompt '
        "characters and {tokens:d} input tokens each"
    )
)
def judge_calls(ctx: Ctx, role: str, chars: int, tokens: int) -> None:
    ctx.records.extend(
        record(role, seconds=s, prompt_chars=chars, input_tokens=tokens)
        for s in (4.0, 2.0, 1.0, 3.0)
    )


@given(
    parsers.parse(
        '{a:d} successful calls for "{first}" and {b:d} for "{second}", and {c:d} for "{third}"'
    )
)
def three_roles(ctx: Ctx, a: int, first: str, b: int, second: str, c: int, third: str) -> None:
    # Each role's latencies are its own, so a pooled sample names the role it came from.
    for base, (n, role) in enumerate(((a, first), (b, second), (c, third)), start=1):
        ctx.records.extend(record(role, seconds=base + i / 100) for i in range(n))


@given(
    parsers.parse(
        'a calibration where every "agent.*" call took {ms:d} milliseconds with {out:d} output '
        "tokens, {reasoning:d} of them reasoning, at {ratio:g} characters per token"
    )
)
def one_sample(ctx: Ctx, ms: int, out: int, reasoning: int, ratio: float) -> None:
    sample = Sample(latency=ms / 1000, output_tokens=out, reasoning_tokens=reasoning)
    ctx.calibration = calibration_of({"agent.ava.resolve": [sample]}, ratio)


@given(parsers.parse('a calibration with {n:d} different "agent.*" calls'))
def many_samples(ctx: Ctx, n: int) -> None:
    samples = [
        Sample(latency=(i + 1) / 1000, output_tokens=100 + 10 * i, reasoning_tokens=i)
        for i in range(n)
    ]
    ctx.calibration = calibration_of({"agent.ava.resolve": samples})


@given(parsers.parse('a calibration for "customer.*" calls of {ms:d} milliseconds only'))
def customer_only(ctx: Ctx, ms: int) -> None:
    sample = Sample(latency=ms / 1000, output_tokens=40)
    ctx.calibration = calibration_of({"customer.retail": [sample]})


@given("the recorded call records and trace store fixtures")
def both_fixtures(ctx: Ctx) -> None:
    assert (FIXTURES / "contract_calls.jsonl").is_file()
    assert (FIXTURES / "trace_store.jsonl").is_file()


# --- When -----------------------------------------------------------------------------------


@when("the trace store is read")
def read_spans(ctx: Ctx) -> None:
    ctx.read = span_records(ctx.lines)


@when("the call records are read")
def read_calls(ctx: Ctx) -> None:
    ctx.read = call_records(ctx.lines)


@when("the records are calibrated")
def calibrated(ctx: Ctx) -> None:
    ctx.calibration = calibrate(
        Read(records=tuple(ctx.records)), recorded="2026-10-10", profile="fast", limit=ctx.limit
    )


@when(parsers.parse("the records are calibrated with a limit of {n:d}"))
def calibrated_limit(ctx: Ctx, n: int) -> None:
    ctx.limit = n
    calibrated(ctx)


@when("the calibration is applied to the default script")
def applied(ctx: Ctx) -> None:
    ctx.script = apply(default_script(), found(ctx))


@when(parsers.parse("the calibration is applied to the default script with a limit of {n:d}"))
def applied_limit(ctx: Ctx, n: int) -> None:
    ctx.script = apply(default_script(), found(ctx), limit=n)


@when(
    parsers.parse(
        'it is applied and a resolve request of {chars:d} characters is posted for model "{model}"'
    )
)
def post_sized(ctx: Ctx, chars: int, model: str) -> None:
    ctx.script = apply(default_script(), found(ctx))
    messages = [{"role": "user", "content": "x" * chars}]
    ctx.response = post(app_for(ctx.script, ctx.sleeper), {"model": model, "messages": messages})


@when(
    parsers.parse(
        "{n:d} different resolve requests are answered by two fresh stubs with the same seed"
    )
)
def two_stubs(ctx: Ctx, n: int) -> None:
    import asyncio

    script = apply(default_script(), found(ctx)).model_copy(update={"seed": 11})
    bodies = [
        {"model": "stub-agent", "messages": [{"role": "user", "content": f"request {i}"}]}
        for i in range(n)
    ]

    def answered(order: list[dict[str, Any]]) -> dict[str, tuple[float, int]]:
        responses = asyncio.run(post_all(app_for(script, Sleeper()), order))
        return {
            b["messages"][0]["content"]: (
                float(r.headers["x-stub-latency"]),
                int(r.json()["usage"]["completion_tokens"]),
            )
            for b, r in zip(order, responses, strict=True)
        }

    first = answered(bodies)
    second = answered(list(reversed(bodies)))
    ctx.first = [first[k] for k in sorted(first)]
    ctx.second = [second[k] for k in sorted(first)]


@when(parsers.parse("the stub serves it with a latency range of {low:d} to {high:d} milliseconds"))
def served_with_range(ctx: Ctx, low: int, high: int, tmp_path: Path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(found(ctx).model_dump_json())
    ctx.script = load_script(
        None, latency=f"{low / 1000}:{high / 1000}", calibration=load_calibration(path)
    )


@when("habitat-stub calibrate writes a calibration from both")
def run_calibrate(ctx: Ctx, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ctx.out = tmp_path / "calibration" / "fast.json"
    code = main(
        [
            "calibrate",
            "--calls",
            str(FIXTURES / "contract_calls.jsonl"),
            "--spans",
            str(FIXTURES / "trace_store.jsonl"),
            "--out",
            str(ctx.out),
            "--recorded",
            "2026-10-12",
        ]
    )
    assert code == 0
    ctx.printed = capsys.readouterr().out


# --- Then -----------------------------------------------------------------------------------


@then("it gives no call record")
def no_record(ctx: Ctx) -> None:
    assert ctx.read.records == ()


@then(parsers.parse("{n:d} span is counted as sealed"))
def counted_sealed(ctx: Ctx, n: int) -> None:
    assert ctx.read.sealed == n


@then(parsers.parse("{n:d} record is read and {bad:d} lines are counted as unreadable"))
def read_counts(ctx: Ctx, n: int, bad: int) -> None:
    assert len(ctx.read.records) == n
    assert ctx.read.unreadable == bad


@then(
    parsers.parse('"{role}" has {samples:d} samples, {calls:d} calls and {throttled:d} throttled')
)
def role_counts(ctx: Ctx, role: str, samples: int, calls: int, throttled: int) -> None:
    found_role = found(ctx).roles[role]
    assert (len(found_role.samples), found_role.calls, found_role.throttled) == (
        samples,
        calls,
        throttled,
    )


@then(parsers.parse('"{model}" keeps its timing and has no samples'))
def keeps_timing(ctx: Ctx, model: str) -> None:
    assert ctx.script.models[model] == default_script().models[model]
    assert ctx.script.models[model].samples == ()


@then(
    parsers.parse(
        '"{role}" has {samples:d} samples, {calls:d} calls, {throttled:d} throttled and '
        "{failed:d} failed"
    )
)
def role_failures(
    ctx: Ctx, role: str, samples: int, calls: int, throttled: int, failed: int
) -> None:
    found_role = found(ctx).roles[role]
    assert (len(found_role.samples), found_role.calls, found_role.throttled, found_role.failed) == (
        samples,
        calls,
        throttled,
        failed,
    )
    assert all(s.latency >= 1.0 for s in found_role.samples)


@then(parsers.parse('it gives {n:d} call records, for "{first}", "{second}" and "{third}"'))
def three_records(ctx: Ctx, n: int, first: str, second: str, third: str) -> None:
    assert len(ctx.read.records) == n
    assert sorted(r.role for r in ctx.read.records) == sorted([first, second, third])
    assert ctx.read.sealed == 1
    assert ctx.read.unreadable == 0


@then(
    parsers.parse(
        'the record for "{role}" has {seconds:g} seconds, {inp:d} input tokens, {cached:d} '
        "cached, {out:d} output and {reasoning:d} reasoning"
    )
)
def record_values(
    ctx: Ctx, role: str, seconds: float, inp: int, cached: int, out: int, reasoning: int
) -> None:
    found_record = next(r for r in ctx.read.records if r.role == role)
    assert found_record.seconds == pytest.approx(seconds)
    assert (
        found_record.input_tokens,
        found_record.cached_input_tokens,
        found_record.output_tokens,
        found_record.reasoning_tokens,
    ) == (inp, cached, out, reasoning)
    assert found_record.status == 200
    assert found_record.model == "gemini-3.5-flash-lite"
    assert found_record.prompt_chars == 1500 + 620
    assert found_record.source == "trace_store"


@then("no record comes from an outbound span or a tool span")
def no_outbound(ctx: Ctx) -> None:
    assert all(r.role != "agent.ava" for r in ctx.read.records)
    assert len([r for r in ctx.read.records if r.role == "agent.ava.resolve"]) == 1


@then(parsers.parse('"{role}" has {samples:d} samples and {calls:d} calls'))
def limited(ctx: Ctx, role: str, samples: int, calls: int) -> None:
    found_role = found(ctx).roles[role]
    assert (len(found_role.samples), found_role.calls) == (samples, calls)


@then("its samples include the shortest and the longest latency")
def extremes(ctx: Ctx) -> None:
    latencies = [s.latency for s in found(ctx).roles["agent.ava.resolve"].samples]
    assert min(latencies) == pytest.approx(0.5)
    assert max(latencies) == pytest.approx(9.5)


@then(parsers.parse('"{role}" has {ratio:g} characters per token'))
def ratio(ctx: Ctx, role: str, ratio: float) -> None:
    assert found(ctx).roles[role].chars_per_token == ratio


@then(parsers.parse("its summary's median latency is {median:g} seconds and its mean {mean:g}"))
def summary(ctx: Ctx, median: float, mean: float) -> None:
    found_summary = found(ctx).roles["judge.completion"].summary
    assert found_summary is not None
    assert (found_summary.latency_p50, found_summary.latency_mean) == (median, mean)
    assert found_summary.latency_max == 4.0


@then(parsers.parse('"{model}" has {a:d} samples from "{first}" and {b:d} from "{second}"'))
def pooled(ctx: Ctx, model: str, a: int, first: str, b: int, second: str) -> None:
    samples = ctx.script.models[model].samples
    first_samples = {key(s) for s in found(ctx).roles[first].samples}
    second_samples = {key(s) for s in found(ctx).roles[second].samples}
    assert len(samples) == a + b
    assert sum(1 for s in samples if key(s) in first_samples) == a
    assert sum(1 for s in samples if key(s) in second_samples) == b


@then(parsers.parse('"{model}" has {n:d} samples'))
def model_samples(ctx: Ctx, model: str, n: int) -> None:
    assert len(ctx.script.models[model].samples) == n


@then(parsers.parse('"{model}" has no samples'))
def model_no_samples(ctx: Ctx, model: str) -> None:
    assert ctx.script.models[model].samples == ()


@then(parsers.parse("the call waited {ms:d} milliseconds"))
def waited(ctx: Ctx, ms: int) -> None:
    assert ctx.sleeper.waits == [ms / 1000]


@then(
    parsers.parse(
        "the usage reports {out:d} output tokens with {reasoning:d} reasoning and {inp:d} input "
        "tokens"
    )
)
def usage_sample(ctx: Ctx, out: int, reasoning: int, inp: int) -> None:
    assert ctx.response is not None
    assert ctx.response.status_code == 200
    usage = ctx.response.json()["usage"]
    assert usage["completion_tokens"] == out
    assert usage["completion_tokens_details"]["reasoning_tokens"] == reasoning
    # The stub's text of a message counts its role too (note 068's `text_of`).
    assert usage["prompt_tokens"] in range(inp, inp + 10)
    assert usage["prompt_tokens_details"]["cached_tokens"] == 0


@then("each request got the same latency and the same output tokens from both")
def same_samples(ctx: Ctx) -> None:
    assert ctx.first == ctx.second
    assert len(set(ctx.first)) > 1


@then("every latency and output count is one of the recorded calls'")
def recorded_pairs(ctx: Ctx) -> None:
    recorded = {(s.latency, s.output_tokens) for s in found(ctx).roles["agent.ava.resolve"].samples}
    assert set(ctx.first) <= recorded


@then(parsers.parse("a customer call waits {ms:d} milliseconds"))
def customer_waits(ctx: Ctx, ms: int) -> None:
    sleeper = Sleeper()
    response = post(
        app_for(ctx.script, sleeper),
        {"model": "stub-customer", "messages": TAU["first_turn"]["messages"]},
    )
    assert response.status_code == 200
    assert sleeper.waits == [ms / 1000]


@then(parsers.parse("a text call waits between {low:d} and {high:d} milliseconds"))
def text_waits(ctx: Ctx, low: int, high: int) -> None:
    assert ctx.script.models["stub-text"].timing == Timing(low=low / 1000, high=high / 1000)
    sleeper = Sleeper()
    messages = [{"role": "user", "content": "Summarise."}]
    post(app_for(ctx.script, sleeper), {"model": "stub-text", "messages": messages})
    assert len(sleeper.waits) == 1
    assert low / 1000 <= sleeper.waits[0] <= high / 1000


@then("the file loads as a calibration with roles from both sources")
def loads(ctx: Ctx) -> None:
    assert ctx.out is not None
    loaded = load_calibration(ctx.out)
    assert loaded.recorded == "2026-10-12"
    assert loaded.profile == "fast"
    assert len(loaded.sources) == 2
    assert loaded.sealed == 1
    resolve = loaded.roles["agent.ava.resolve"]
    # Three successful calls from the contract run and one from the trace store.
    assert (resolve.calls, resolve.throttled) == (4, 1)
    assert loaded.roles["customer.retail"].calls == 3
    assert loaded.roles["person.reviewer"].failed == 1


@then(parsers.parse('it names "{model}" as left uncalibrated'))
def names_left(ctx: Ctx, model: str) -> None:
    left = [line for line in ctx.printed.splitlines() if line.startswith("left uncalibrated")]
    assert left == [f"left uncalibrated (no successful call recorded): {model}"]


@then("habitat-stub serve loads it")
def serve_loads(ctx: Ctx) -> None:
    assert ctx.out is not None
    script = load_script(None, calibration=load_calibration(ctx.out))
    assert script.models["stub-agent"].samples
    assert script.models["stub-customer"].samples
    assert script.models["stub-text"].samples
    assert script.models["stub-person"].samples == ()
    messages = DSPY["resolve_step0"]
    response = post(app_for(script, Sleeper()), {"model": "stub-agent", "messages": messages})
    assert response.status_code == 200
