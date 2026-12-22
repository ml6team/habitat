"""Bindings for features/usage_stream.feature (design note 103).

The B103.2 scenarios need no Docker. They read `collector/config.yaml` (with every optional
pipeline file) and `compose.yaml`, evaluate the usage filter's conditions over sample spans
as the sealed-traces check does, read the allow-list from the transform's `keep_keys`, and
read the gateway's tracing policy from `habitat_core`'s source: the checks project does not
install the core, so its constants are evaluated from the syntax tree.

The B103.14 scenarios are marked `docker`. The first drives a running stack on the `test`
profile (`make up PROFILE=test`): it makes the model calls of an episode (an agent role's and
the customer's) and a reflection call with the stack's own keys and meter tags through the
gateway, then reads the stream through control's read-only mount. The second runs the pinned
agentgateway beside the scripted model, both throwaway containers on their own network, with
one key whose token budget is 100 tokens. Each skips, naming what it needs, when that is
missing.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
import warnings
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
import yaml
from pytest_bdd import given, scenarios, then, when

from .test_compose_parity_feature import mounts
from .test_containers_feature import ComposeModel, Service, load_compose
from .test_sealed_traces_feature import EQUALS, PRESENT, Collector, Pipeline, holds, load_collector

scenarios("usage_stream.feature")

PIPELINE = "traces/usage"
FILTER = "filter/usage"
TRANSFORM = "transform/usage"
EXPORTER = "file/usage"
TRACE_EXPORTER = "file/traces"
STORE_DIR = "/var/lib/habitat/usage"
STORE_PATH = f"{STORE_DIR}/usage.jsonl"
USAGE_VOLUME = "usage-store"
TRACE_VOLUME = "trace-store"
COLLECTOR = "otel-collector"
COLLECTOR_USER = "10001:10001"
GATEWAY = "agentgateway"
SCRIPTED = "scripted-model"
METER = "habitat.meter"
ROLE = "habitat.role"
USAGE_COUNTS = (
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.reasoning_tokens",
)
MODELS = ("gen_ai.request.model", "gen_ai.response.model")
STATUSES = ("http.status", "http.response.status_code")
# Note 103 §2: the meter tag, the role, the request's and the response's model, the four
# usage counts and the HTTP status (both names agentgateway v1.5.0 may use, note 088).
ALLOWED = frozenset({METER, ROLE, *MODELS, *USAGE_COUNTS, *STATUSES})
# The tracing policy's payloads as the grader replays them (spike 01, note 077).
KNOWN_PAYLOADS = frozenset(
    {
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.tool.call.arguments",
        "gen_ai.tool.call.result",
    }
)
# A tracing attribute that reads only the key's metadata or a request header records no
# payload; any other expression (a prompt, a completion, a tool's arguments or result, a
# body) counts as one, so an expression this check does not know fails closed.
NOT_PAYLOAD = (
    re.compile(r"apiKey\.[A-Za-z_][A-Za-z0-9_.]*"),
    re.compile(r'request\.headers\["[^"]+"\]'),
)
# The third form of OTTL condition the usage filter may use beside the sealed filter's two;
# a condition is one atom or atoms joined by `and`. Anything else fails the check.
ABSENT = re.compile(r'^attributes\["([^"]+)"\] == nil$')
KEEP_KEYS = re.compile(r"^keep_keys\((?:span\.)?attributes, \[(.*)\]\)$")
KEY = re.compile(r'\s*"([^"]+)"\s*')
CORE = Path("packages") / "habitat-core" / "src" / "habitat_core"

# A model call as the gateway records it, payloads included (spike 01, notes 088 and 103).
MODEL_CALL: Mapping[str, str] = {
    "gen_ai.operation.name": "chat",
    "gen_ai.request.model": "fake-model",
    "gen_ai.response.model": "fake-model",
    "gen_ai.usage.input_tokens": "120",
    "gen_ai.usage.output_tokens": "8",
    "http.status": "200",
    "http.path": "/v1/chat/completions",
    ROLE: "agent.robin.resolve",
    METER: "exp-check/panel/ep-1",
    "gen_ai.input.messages": "[a prompt]",
    "gen_ai.output.messages": "[a completion]",
}
SAMPLE_SPANS: Mapping[str, Mapping[str, str]] = {
    "sealed model": {**MODEL_CALL, "habitat.sealed": "true"},
    # Given a model call's fields, so only the outbound condition can drop it.
    "outbound": {
        "agentgateway.outbound.kind": "Primary",
        "gen_ai.operation.name": "chat",
        "gen_ai.usage.input_tokens": "120",
        "http.path": "/v1/chat/completions",
    },
    # Given an operation name, as the GenAI conventions name tool execution, so only the
    # tool condition can drop it.
    "tool": {
        "mcp.method.name": "tools/call",
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": "find_member",
        "gen_ai.tool.call.arguments": '{"query": "M1005"}',
        "gen_ai.tool.call.result": "ok",
        ROLE: "agent.robin.resolve",
    },
    "not a model call": {"http.path": "/v1/models", "http.status": "200", ROLE: "agent.robin"},
    "unmarked model": MODEL_CALL,
    # Note 088: a span is a model call when it names the operation or counts input tokens.
    "model by its usage": {
        "gen_ai.usage.input_tokens": "300",
        "gen_ai.usage.output_tokens": "40",
        ROLE: "reflect.gepa",
        METER: "exp-check/lab-s0-1-prompt/-",
    },
}


def _mapping(value: object) -> Mapping[str, object]:
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def _items(value: object) -> Sequence[object]:
    return cast("list[object]", value) if isinstance(value, list) else ()


def _strings(value: object) -> list[str]:
    return [str(v) for v in _items(value)]


# --- The collector's configuration -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Config:
    collector: Collector
    exporters: Mapping[str, object]


def load_config(repo: Path) -> Config:
    """The collector's configuration as it merges its files, with the exporters' settings."""
    files = [
        repo / "collector" / "config.yaml",
        *sorted((repo / "collector" / "pipelines").glob("*.yaml")),
    ]
    exporters: dict[str, object] = {}
    for path in files:
        exporters.update(_mapping(_mapping(yaml.safe_load(path.read_text())).get("exporters")))
    return Config(collector=load_collector(repo), exporters=exporters)


def usage_pipeline(config: Config) -> Pipeline:
    found = [p for p in config.collector.pipelines if p.name == PIPELINE]
    assert found, f"the collector has no {PIPELINE} pipeline"
    return found[0]


def filter_conditions(config: Config) -> list[str]:
    found = _mapping(config.collector.processors.get(FILTER))
    # A condition that errors drops the batch instead of letting a span through: the stream
    # fails closed, and the meter's coverage names the records it lost (note 103 §4).
    assert found.get("error_mode") == "propagate", found
    return _strings(_mapping(found.get("traces")).get("span"))


def atoms(condition: str) -> list[str]:
    return condition.split(" and ")


def readable(atom: str) -> bool:
    return any(form.match(atom) for form in (EQUALS, PRESENT, ABSENT))


def holds_all(condition: str, attributes: Mapping[str, str]) -> bool:
    """A conjunction of atoms: equality with a string, presence, or absence."""
    found = True
    for atom in atoms(condition):
        absent = ABSENT.match(atom)
        found = found and (absent.group(1) not in attributes if absent else holds(atom, attributes))
    return found


def dropped(config: Config, span: str) -> bool:
    """The filter drops a span when any of its conditions holds."""
    return any(holds_all(c, SAMPLE_SPANS[span]) for c in filter_conditions(config))


def allow_list(config: Config) -> frozenset[str]:
    """The span attributes the transform keeps: one `keep_keys` over every span, nothing else."""
    transform = _mapping(config.collector.processors.get(TRANSFORM))
    assert transform.get("error_mode") == "propagate", (
        "a statement that errors must not let a span through"
    )
    assert set(transform) <= {"error_mode", "trace_statements"}, sorted(transform)
    statements: list[str] = []
    for group in _items(transform.get("trace_statements")):
        spec = _mapping(group)
        assert spec.get("context") == "span", f"the check cannot read {group!r}"
        assert set(spec) == {"context", "statements"}, "the allow-list applies to every span"
        statements.extend(_strings(spec.get("statements")))
    assert len(statements) == 1, f"nothing but the allow-list may change a span: {statements}"
    found = KEEP_KEYS.match(statements[0].strip())
    assert found is not None, f"the check cannot read {statements[0]!r}"
    keys = [KEY.fullmatch(part) for part in found.group(1).split(",")]
    assert all(keys), f"the check cannot read the keys of {statements[0]!r}"
    return frozenset(key.group(1) for key in keys if key is not None)


# --- The gateway's tracing policy, from the core's source -------------------------------------


class UnreadableError(Exception):
    """An expression the constant reader does not evaluate."""


def _part(node: ast.expr, names: Mapping[str, object]) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.FormattedValue) and node.conversion == -1 and not node.format_spec:
        return str(_evaluate(node.value, names))
    raise UnreadableError(ast.dump(node))


def _evaluate(node: ast.expr, names: Mapping[str, object]) -> object:
    """Strings, numbers, names, f-strings and tuples (with `*` unpacking), nothing else."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str | int):
        return node.value
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    if isinstance(node, ast.Tuple | ast.List):
        found: list[object] = []
        for element in node.elts:
            if not isinstance(element, ast.Starred):
                found.append(_evaluate(element, names))
                continue
            unpacked = _evaluate(element.value, names)
            if not isinstance(unpacked, tuple):
                raise UnreadableError(ast.dump(element))
            found.extend(cast("tuple[object, ...]", unpacked))
        return tuple(found)
    if isinstance(node, ast.JoinedStr):
        return "".join(_part(part, names) for part in node.values)
    raise UnreadableError(ast.dump(node))


def core_constants(
    repo: Path, module: str, within: frozenset[str] = frozenset()
) -> dict[str, object]:
    """A core module's top-level constants, following its imports from sibling modules."""
    if module in within:
        return {}
    tree = ast.parse((repo / CORE / f"{module}.py").read_text(encoding="utf-8"))
    names: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            source = core_constants(repo, node.module, within | {module})
            names.update(
                {a.asname or a.name: source[a.name] for a in node.names if a.name in source}
            )
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name):
            try:
                names[target.id] = _evaluate(value, names)
            except UnreadableError:
                continue
    return names


def tracing_policy(repo: Path) -> Mapping[str, str]:
    """`habitat_core.gateway.TRACE_ATTRIBUTES`: each span attribute and the expression for it."""
    entries = core_constants(repo, "gateway")["TRACE_ATTRIBUTES"]
    pairs = [cast("tuple[object, ...]", entry) for entry in cast("tuple[object, ...]", entries)]
    assert all(len(pair) == 2 and all(isinstance(p, str) for p in pair) for pair in pairs), pairs
    names = [str(pair[0]) for pair in pairs]
    assert len(set(names)) == len(names), f"an attribute is named twice: {names}"
    return {str(pair[0]): str(pair[1]) for pair in pairs}


def is_payload(expression: str) -> bool:
    return not any(form.fullmatch(expression) for form in NOT_PAYLOAD)


def core_function(repo: Path, module: str, name: str) -> Callable[..., object]:
    """One pure function of a core module, compiled from its source with the module's constants."""
    path = repo / CORE / f"{module}.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    (found,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    namespace: dict[str, object] = core_constants(repo, module)
    exec(compile(ast.Module(body=[found], type_ignores=[]), str(path), "exec"), namespace)
    return cast("Callable[..., object]", namespace[name])


# --- B103.2: the usage pipeline ----------------------------------------------------------------


@when("the collector's configuration is read", target_fixture="config")
def read_config(repo: Path) -> Config:
    return load_config(repo)


@then("the usage pipeline runs its filter before any export")
def filter_before_export(config: Config) -> None:
    pipeline = usage_pipeline(config)
    processors = pipeline.processors
    assert pipeline.exporters == (EXPORTER,), pipeline
    for name in (FILTER, TRANSFORM, "batch"):
        assert name in processors, pipeline
    # Nothing changes a span before the filter reads it; the allow-list would cut the marks.
    assert set(processors[: processors.index(FILTER)]) <= {"memory_limiter"}, pipeline
    assert processors.index(FILTER) < processors.index(TRANSFORM) < processors.index("batch")
    writers = [p.name for p in config.collector.pipelines if EXPORTER in p.exporters]
    assert writers == [PIPELINE], f"only the usage pipeline writes the stream: {writers}"
    exporter = _mapping(config.exporters.get(EXPORTER))
    assert exporter.get("path") == STORE_PATH, exporter
    rotation = _mapping(config.exporters.get(TRACE_EXPORTER)).get("rotation")
    assert rotation, f"{TRACE_EXPORTER} sets no rotation"
    assert exporter.get("rotation") == rotation, "rotated like the trace store"


@then("every condition of its filter is one this check can evaluate")
def conditions_known(config: Config) -> None:
    conditions = filter_conditions(config)
    assert conditions
    for condition in conditions:
        assert all(readable(atom) for atom in atoms(condition)), condition


@then(
    "the filter drops a sealed model span, an outbound span, a tool span and a span that is not "
    "a model call"
)
def drops_all_but_model_calls(config: Config) -> None:
    for span in ("sealed model", "outbound", "tool", "not a model call"):
        assert dropped(config, span), span


@then("the filter keeps an unmarked model span")
def keeps_model_calls(config: Config) -> None:
    for span in ("unmarked model", "model by its usage"):
        assert not dropped(config, span), span


@then(
    "the usage pipeline keeps only the meter tag, the role, the request and response models, the "
    "four usage counts and the HTTP status"
)
def keeps_only_allowed(config: Config) -> None:
    assert allow_list(config) == ALLOWED, sorted(allow_list(config) ^ ALLOWED)
    processors = usage_pipeline(config).processors
    after = processors[processors.index(TRANSFORM) + 1 :]
    assert set(after) <= {"batch"}, f"nothing after the allow-list may add an attribute: {after}"


@then("no attribute the gateway's tracing policy records as a payload is among them")
def no_payload_kept(config: Config, repo: Path) -> None:
    policy = tracing_policy(repo)
    payloads = {name for name, expression in policy.items() if is_payload(expression)}
    assert payloads >= KNOWN_PAYLOADS, policy
    kept = allow_list(config)
    assert not kept & payloads, sorted(kept & payloads)
    # The Habitat attributes the stream keeps are the policy's, read from a key or a header.
    own = {name for name in kept if name.startswith("habitat.")}
    assert own <= set(policy) - payloads, sorted(own - set(policy))


# --- B103.2: the usage store in compose -----------------------------------------------------


@when("the compose file is read", target_fixture="model")
def read_compose(repo: Path) -> ComposeModel:
    return load_compose(repo / "compose.yaml")


def mounted(service: Service, volume: str) -> list[tuple[str, str]]:
    """Where a service mounts a named volume, with the mode."""
    return [(target, mode) for source, target, mode in mounts(service) if source == volume]


def environment(service: Service) -> Mapping[str, str]:
    return {str(k): str(v) for k, v in _mapping(service.spec.get("environment")).items()}


def assert_usage_store(model: ComposeModel, repo: Path) -> None:
    """The usage store: a named volume the collector writes the stream into, which volumes-init
    hands to the collector's user (a fresh volume is root's)."""
    document = _mapping(yaml.safe_load((repo / "compose.yaml").read_text()))
    assert USAGE_VOLUME in _mapping(document.get("volumes")), f"no {USAGE_VOLUME} volume"
    assert mounted(model.services[COLLECTOR], USAGE_VOLUME) == [(STORE_DIR, "rw")]
    init = model.services["volumes-init"]
    ((target, _),) = mounted(init, USAGE_VOLUME)
    assert target in chowned(init, COLLECTOR_USER), f"volumes-init does not chown {target}"


def chowned(service: Service, owner: str) -> set[str]:
    """The paths a one-shot service's shell script hands to an owner: `chown <owner> <path>...`
    steps joined by `&&`."""
    command = _strings(service.spec.get("command"))
    assert command[:2] == ["sh", "-c"], command
    found: set[str] = set()
    for step in command[2].split("&&"):
        words = step.split()
        if words[:2] == ["chown", owner]:
            found.update(words[2:])
    return found


@then("control mounts the usage store read-only and does not mount the trace store")
def control_reads_usage(model: ComposeModel, repo: Path) -> None:
    assert_usage_store(model, repo)
    control = model.services["control"]
    found = mounted(control, USAGE_VOLUME)
    assert [mode for _, mode in found] == ["ro"], found
    store = environment(control).get("HABITAT_USAGE_STORE")
    assert store == f"{found[0][0]}/{Path(STORE_PATH).name}", store
    assert not mounted(control, TRACE_VOLUME), "the trace store stays in the grader's zone"


@then("the grader does not mount the usage store")
def grader_without_usage(model: ComposeModel) -> None:
    grader = model.services["grader"]
    assert not mounted(grader, USAGE_VOLUME), mounted(grader, USAGE_VOLUME)
    assert "HABITAT_USAGE_STORE" not in environment(grader)


# --- B103.14 (docker): the stream from a stack on the test profile ----------------------------

PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "habitat")
KEYS_FILE = "/data/dev/gateway/keys.json"
STREAM_WAIT_S = 60.0
CALLS = """
import json, sys, urllib.request
out = []
for call in json.load(sys.stdin):
    body = {"model": call["role"], "max_tokens": 16,
            "messages": [{"role": "user", "content": call["prompt"]}]}
    request = urllib.request.Request(
        "http://agentgateway:4000/v1/chat/completions", data=json.dumps(body).encode(),
        headers={"authorization": "Bearer " + call["key"], "content-type": "application/json",
                 call["header"]: call["tag"]})
    with urllib.request.urlopen(request, timeout=120) as response:
        answer = json.loads(response.read())
        out.append({"status": response.status,
                    "completion": answer["choices"][0]["message"]["content"] or ""})
print(json.dumps(out))
"""


def _run(
    args: Sequence[str], repo: Path, timeout: float = 120, given: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args), cwd=repo, capture_output=True, text=True, timeout=timeout, input=given,
        check=False,
    )  # fmt: skip


def _compose(
    repo: Path, *args: str, timeout: float = 120, given: str | None = None
) -> subprocess.CompletedProcess[str]:
    return _run(("docker", "compose", "-p", PROJECT, *args), repo, timeout, given)


def _need_docker() -> None:
    if shutil.which("docker") is None:
        pytest.skip("no docker command on this host")


@dataclass(frozen=True, slots=True)
class Call:
    role: str
    tag: str
    prompt: str


@dataclass(frozen=True, slots=True)
class Recorded:
    calls: tuple[Call, ...]
    completions: tuple[str, ...]
    secret: str
    account: str
    stream: str
    lag_s: float


def _value(raw: object) -> object:
    value = _mapping(raw)
    if "intValue" in value:
        return int(str(value["intValue"]))
    for kind in ("stringValue", "boolValue", "doubleValue"):
        if kind in value:
            return value[kind]
    return value


def records(stream: str) -> list[dict[str, object]]:
    """Every span's attributes in the stream's complete lines (OTLP JSON, note 094)."""
    lines = stream.split("\n")[:-1]  # the last part is empty or a line still being written
    found: list[dict[str, object]] = []
    for line in lines:
        try:
            data = _mapping(json.loads(line))
        except ValueError:
            continue
        for resource in _items(data.get("resourceSpans")):
            for scope in _items(_mapping(resource).get("scopeSpans")):
                for span in _items(_mapping(scope).get("spans")):
                    found.append(
                        {
                            str(_mapping(a).get("key")): _value(_mapping(a).get("value"))
                            for a in _items(_mapping(span).get("attributes"))
                        }
                    )
    return found


def is_ours(record: Mapping[str, object], account: str) -> bool:
    return str(record.get(METER, "")).startswith(f"{account}/")


@given(
    "the pinned agentgateway and collector, and the scripted model behind a route",
    target_fixture="stack_store",
)
def stack_on_test_profile(repo: Path) -> str:
    _need_docker()
    running = _compose(repo, "ps", "--status", "running", "--services")
    if running.returncode != 0:
        pytest.skip(f"docker compose is not available: {running.stderr.strip()[:200]}")
    missing = {GATEWAY, COLLECTOR, SCRIPTED, "control", "learn"} - set(running.stdout.split())
    if missing:
        pytest.skip(
            f"no stack on the test profile (not running: {', '.join(sorted(missing))}): "
            "make up PROFILE=test"
        )
    pinned = load_compose(repo / "compose.yaml")
    for name in (GATEWAY, COLLECTOR):
        container = _compose(repo, "ps", "-q", name).stdout.strip()
        image = _run(("docker", "inspect", "--format", "{{.Config.Image}}", container), repo)
        if image.stdout.strip() != str(pinned.services[name].spec.get("image")):
            pytest.skip(f"the stack's {name} is not the pinned image: {image.stdout.strip()}")
    store = _compose(repo, "exec", "-T", "control", "printenv", "HABITAT_USAGE_STORE")
    if store.returncode != 0 or not store.stdout.strip():
        pytest.skip("the running stack predates the usage store: make up PROFILE=test")
    return store.stdout.strip()


def stack_keys(repo: Path) -> Mapping[str, str]:
    """The run's virtual keys by role, as gateway-config rendered them into control's mount."""
    found = _compose(repo, "exec", "-T", "control", "cat", KEYS_FILE)
    assert found.returncode == 0, found.stderr
    return {str(k): str(v) for k, v in _mapping(json.loads(found.stdout)).items()}


def first_role(keys: Mapping[str, str], family: str) -> str:
    found = sorted(role for role in keys if role.startswith(family))
    assert found, f"the stack has no {family}* key"
    return found[0]


@when("a governed episode and a reflection call run with meter tags", target_fixture="recorded")
def calls_with_tags(repo: Path, stack_store: str) -> Recorded:
    keys = stack_keys(repo)
    agent, customer, reflect = (first_role(keys, f) for f in ("agent.", "customer.", "reflect."))
    header = str(core_constants(repo, "traces")["METER_HEADER"])
    nonce, secret = uuid.uuid4().hex[:12], uuid.uuid4().hex
    account = f"check-b103-14-{nonce}"
    episode, reflection = f"{account}/panel/ep-{nonce}", f"{account}/lab-check-1-prompt/-"
    calls = tuple(
        Call(role, tag, f"PROMPT-{secret}-{index}: answer the member politely.")
        for index, (role, tag) in enumerate(
            (
                (agent, episode),
                (customer, episode),
                (agent, episode),
                (reflect, reflection),
            )
        )
    )
    payload = [
        {"role": c.role, "key": keys[c.role], "tag": c.tag, "prompt": c.prompt, "header": header}
        for c in calls
    ]
    made = _compose(
        repo, "exec", "-T", "learn", "python", "-c", CALLS, timeout=600, given=json.dumps(payload)
    )
    ended = time.monotonic()
    assert made.returncode == 0, made.stderr[-2000:]
    answers = [_mapping(a) for a in _items(json.loads(made.stdout))]
    assert [a.get("status") for a in answers] == [200] * len(calls), answers
    expected = Counter((c.tag, c.role) for c in calls)
    stream = ""
    while time.monotonic() - ended < STREAM_WAIT_S:
        stream = _compose(repo, "exec", "-T", "control", "cat", stack_store).stdout
        ours = Counter((r.get(METER), r.get(ROLE)) for r in records(stream) if is_ours(r, account))
        if ours >= expected:
            break
        time.sleep(0.5)
    return Recorded(
        calls=calls,
        completions=tuple(str(a.get("completion", "")) for a in answers),
        secret=secret,
        account=account,
        stream=stream,
        lag_s=time.monotonic() - ended,
    )


@then("the usage stream holds one record per model call with its tag, its role and its usage")
def one_record_per_call(recorded: Recorded) -> None:
    ours = [r for r in records(recorded.stream) if is_ours(r, recorded.account)]
    assert Counter((r.get(METER), r.get(ROLE)) for r in ours) == Counter(
        (c.tag, c.role) for c in recorded.calls
    ), ours
    for record in ours:
        for count in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"):
            value = record.get(count)
            assert isinstance(value, int), record
            assert value > 0, record
        assert any(record.get(name) for name in MODELS), record
        assert 200 in [record.get(name) for name in STATUSES], record


@then("it holds no prompt, completion, tool argument or tool result")
def no_payload_in_stream(recorded: Recorded) -> None:
    for record in records(recorded.stream):
        assert set(record) <= ALLOWED, sorted(set(record) - ALLOWED)
    assert recorded.secret not in recorded.stream, "a prompt reached the usage stream"
    # Short completions (the scripted default may be "ok") also occur inside attribute names;
    # the attribute check above is what rules out `gen_ai.output.messages`.
    for completion in recorded.completions:
        if len(completion) >= 12:
            assert completion not in recorded.stream, "a completion reached the usage stream"


@then("the lag from a call's end to its record is reported")
def lag_reported(recorded: Recorded) -> None:
    assert recorded.lag_s < STREAM_WAIT_S, f"no record after {STREAM_WAIT_S:.0f} s"
    warnings.warn(
        f"B103.14: every record was in the usage stream {recorded.lag_s:.1f} s after the last "
        "call ended (the meter's settle time is 15 s, note 103 §4)",
        stacklevel=1,
    )


# --- B103.14 (docker): a key past its token budget ------------------------------------------

BUDGET_ROLE = "agent.check.budget"
BUDGET_TOKENS = 100
MAX_CALLS = 20
UPSTREAM_DOWN = 503


@dataclass(frozen=True, slots=True)
class Gateway:
    port: int
    key: str


@dataclass(frozen=True, slots=True)
class Refusal:
    statuses: tuple[int, ...]
    body: str


def budget_config(key: str) -> dict[str, object]:
    """agentgateway v1.5.0 configuration in the shape `habitat_core.gateway` renders: one key
    with a token budget over a rolling window, one route to the scripted model."""
    return {
        "config": {
            "adminAddr": "127.0.0.1:15000",
            "readinessAddr": "0.0.0.0:15021",
            "statsAddr": "0.0.0.0:15020",
            "database": {"url": "/data/agentgateway.db"},
            "storage": {"mode": "hybrid"},
        },
        "gateways": {"llm": {"port": 4000}},
        "llm": {
            "gateways": "llm",
            "policies": {
                "apiKey": {
                    "mode": "strict",
                    "location": {"header": {"name": "authorization", "prefix": "Bearer "}},
                    "keys": [
                        {
                            "keyHash": "sha256:" + hashlib.sha256(key.encode()).hexdigest(),
                            "metadata": {"name": BUDGET_ROLE, "role": BUDGET_ROLE},
                            "allowedModels": [BUDGET_ROLE],
                            "budgets": [
                                {
                                    "name": "run-tokens",
                                    "limit": {"unit": "Tokens", "amount": BUDGET_TOKENS},
                                    "window": {"rolling": "24h"},
                                    "onBudgetExceeded": "Block",
                                }
                            ],
                        }
                    ],
                }
            },
            "models": [
                {
                    "name": BUDGET_ROLE,
                    "provider": "openAI",
                    "params": {"model": "fake-model", "baseUrl": "http://scripted-model:8000/v1"},
                }
            ],
        },
    }


def _docker(*args: str, repo: Path, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return _run(("docker", *args), repo, timeout)


@given(
    "the pinned agentgateway with a key whose token budget is 100 tokens",
    target_fixture="gateway",
)
def budgeted_gateway(repo: Path) -> Iterator[Gateway]:
    _need_docker()
    pinned = load_compose(repo / "compose.yaml")
    gateway_image = str(pinned.services[GATEWAY].spec.get("image"))
    python_image = str(pinned.services[SCRIPTED].spec.get("image"))
    for image in (gateway_image, python_image):
        if _docker("image", "inspect", image, repo=repo).returncode != 0:
            pytest.skip(f"the image {image} is not pulled")
    key = f"hab-check-{uuid.uuid4().hex}"
    suffix = uuid.uuid4().hex[:8]
    network = f"habitat-check-budget-{suffix}"
    names = (f"habitat-check-gateway-{suffix}", f"habitat-check-scripted-{suffix}")
    assert _docker("network", "create", network, repo=repo).returncode == 0
    try:
        scripted = _docker(
            "run", "-d", "--name", names[1], "--network", network,
            "--network-alias", SCRIPTED, "--user", "10001:10001", "--read-only",
            "-v", f"{repo / 'gateway' / 'scripted'}:/srv/scripted:ro",
            python_image, "python", "-I", "/srv/scripted/server.py",
            "--replies=/nonexistent.json", "--port=8000",
            repo=repo,
        )  # fmt: skip
        assert scripted.returncode == 0, scripted.stderr
        # The configuration goes inline (`-c`): a temporary file may live where the engine's
        # VM cannot mount it. The budget store is a tmpfs, so every run starts unspent.
        gateway = _docker(
            "run", "-d", "--name", names[0], "--network", network, "--read-only",
            "--tmpfs", "/data", "--tmpfs", "/tmp", "-p", "127.0.0.1::4000",
            gateway_image, "-c", json.dumps(budget_config(key)),
            repo=repo,
        )  # fmt: skip
        assert gateway.returncode == 0, gateway.stderr
        mapped = _docker("port", names[0], "4000/tcp", repo=repo).stdout.strip().splitlines()
        assert mapped, _docker("logs", names[0], repo=repo).stderr[-2000:]
        yield Gateway(port=int(mapped[0].rsplit(":", 1)[-1]), key=key)
    finally:
        _docker("rm", "-f", *names, repo=repo)
        _docker("network", "rm", network, repo=repo)


def _call(gateway: Gateway, index: int) -> tuple[int, str] | None:
    """One call's status and body, or None while the gateway does not listen yet."""
    body = {
        "model": BUDGET_ROLE,
        "max_tokens": 16,
        "messages": [{"role": "user", "content": f"Call {index}: " + "count my tokens " * 12}],
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{gateway.port}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"authorization": f"Bearer {gateway.key}", "content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()
    except OSError:
        return None


@when("the key makes calls until the gateway refuses one", target_fixture="refusal")
def calls_until_refused(gateway: Gateway) -> Refusal:
    first = None
    # The gateway and the scripted model take a moment to listen; until the model does, the
    # gateway answers 503 and charges nothing.
    for _ in range(60):
        first = _call(gateway, 0)
        if first is not None and first[0] != UPSTREAM_DOWN:
            break
        time.sleep(0.5)
    assert first is not None, "the gateway never answered"
    assert first[0] != UPSTREAM_DOWN, f"the scripted model never answered: {first[1][:300]}"
    answers = [first]
    while answers[-1][0] == 200 and len(answers) < MAX_CALLS:
        answer = _call(gateway, len(answers))
        assert answer is not None, "the gateway stopped answering"
        answers.append(answer)
    assert answers[-1][0] != 200, f"{MAX_CALLS} calls within a {BUDGET_TOKENS}-token budget"
    return Refusal(statuses=tuple(status for status, _ in answers), body=answers[-1][1])


@then("the refusal is 429 and its body holds the budget marker")
def refused_for_budget(refusal: Refusal, repo: Path) -> None:
    constants = core_constants(repo, "gateway")
    assert set(refusal.statuses[:-1]) == {200}, refusal
    assert refusal.statuses[-1] == constants["GATEWAY_BUDGET_STATUS"], refusal
    assert str(constants["GATEWAY_BUDGET_MARKER"]) in refusal.body.lower(), refusal.body
    spent = core_function(repo, "gateway", "gateway_budget_spent")
    assert spent(refusal.statuses[-1], refusal.body) is True, refusal.body
    warnings.warn(f"B103.14: the gateway's budget refusal: {refusal.body[:300]}", stacklevel=1)
