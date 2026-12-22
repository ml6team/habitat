"""A plugin's suite from the constitution, judged from another process (design note 052).
Standard library only; it runs in the sandbox, in the test container's first process.

The suite is Gherkin in a fixed step vocabulary, written by people and mounted read-only at
`/opt/habitat/suites/<plugin>/`. The runner reads it, checks the candidate with the shared
rules, collects every hook input the scenarios and properties need, and has a child
interpreter (the worker's `plugin` entry point, operation `batch`) load the candidate and
answer them. It judges the answers itself, in this process, with the protocol's own decision
rules: the candidate never shares a process with its judge.

A version 2 plugin's suite (design note 108 §8) runs in `plugin_suite_v2`, with this module's
Gherkin parser: steps keep their keyword (`And` takes the one before it) and their data table.
"""

import importlib
import importlib.util
import json
import random
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast


def _rules() -> Any:
    """The shared rules: installed (tests) or the file mounted beside this one (the sandbox)."""
    try:
        return importlib.import_module("habitat_core.plugin_rules")
    except ImportError:
        pass
    path = Path(__file__).with_name("plugin_rules.py")
    spec = importlib.util.spec_from_file_location("habitat_sandbox_plugin_rules", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"plugin_rules is neither installed nor beside {Path(__file__).name}")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


rules: Any = _rules()


def _sibling(module: str, installed: str) -> Any:
    """`installed` when it imports (tests, the pool's image); else the file beside this one."""
    try:
        return importlib.import_module(installed)
    except ImportError:
        pass
    path = Path(__file__).with_name(f"{module}.py")
    spec = importlib.util.spec_from_file_location(f"habitat_sandbox_{module}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{module} is neither installed nor beside {Path(__file__).name}")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


SUITES = Path("/opt/habitat/suites")
CHILD_LIMIT_S = 8.0
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
DETAIL = 200

# The step vocabulary (note 052). JSON stays on one line; TEXT is a JSON string.
TOOL = re.compile(r'^the tool "([^"]+)" takes (\{.*\})$')
WRITES = re.compile(r'^the tool "([^"]+)" writes$')
CALL = re.compile(r"^the agent calls it with (\{.*\})$")
RECEIVES = re.compile(r"^the tool receives (\{.*\})$")
RETURNS = re.compile(r'^the tool returns( an error)? (".*")$')
READS = re.compile(r'^the agent reads (".*")$')
NOTE = re.compile(r'^the agent sees a note containing (".*")$')
GENERATED = re.compile(r"^(\d+) generated calls are made with seed (\d+)$")
UNCHANGED = "the call goes through unchanged"
REFUSED = "the call is refused"
RESULT_UNCHANGED = "the result is unchanged"
VALID = "every generated decision is valid"
NO_REFUSAL = "no generated call is refused"
NOT_INVENTED = "no generated argument is invented"
IDEMPOTENT = "repairing a repaired call changes nothing"
DETERMINISTIC = "the same call gets the same decision"
PROPERTIES = (VALID, NO_REFUSAL, NOT_INVENTED, IDEMPOTENT, DETERMINISTIC)
KEYWORDS = ("Given ", "When ", "Then ", "And ", "But ", "* ")

Json = Any
Input = dict[str, Json]
Answer = dict[str, Json]


# --- Gherkin, the subset the suites use -----------------------------------------------------


@dataclass
class Scenario:
    name: str
    steps: list[str]
    kind: str = "scenario"
    # Per step: Given, When or Then (`And`, `But` and `*` take the keyword before them).
    keywords: list[str] = field(default_factory=lambda: list[str]())
    # A step's data table by the step's index: its rows of cells, the header first.
    tables: dict[int, list[list[str]]] = field(default_factory=lambda: dict[int, list[list[str]]]())


Table = list[list[str]]


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _step(line: str) -> str | None:
    return next((line[len(k) :].strip() for k in KEYWORDS if line.startswith(k)), None)


def _keyword(line: str) -> str:
    return next(k.strip() for k in KEYWORDS if line.startswith(k))


def _expand(
    name: str, steps: list[str], keywords: list[str], tables: dict[int, Table], table: Table
) -> list[Scenario]:
    if len(table) < 2:
        return [Scenario(name, steps, keywords=keywords, tables=tables)]
    header, *rows = table
    found: list[Scenario] = []
    for row in rows:
        values = dict(zip(header, row, strict=False))

        def filled(text: str, values: dict[str, str] = values) -> str:
            return re.sub(r"<([^<>]+)>", lambda m: values.get(m.group(1), m.group(0)), text)

        found.append(
            Scenario(
                f"{name} ({', '.join(row)})",
                [filled(s) for s in steps],
                keywords=list(keywords),
                tables={i: [[filled(c) for c in r] for r in rows_] for i, rows_ in tables.items()},
            )
        )
    return found


@dataclass
class _Steps:
    steps: list[str] = field(default_factory=lambda: list[str]())
    keywords: list[str] = field(default_factory=lambda: list[str]())
    tables: dict[int, Table] = field(default_factory=lambda: dict[int, Table]())
    last: str = "Given"

    def add(self, line: str, step: str) -> None:
        keyword = _keyword(line)
        if keyword in ("And", "But", "*"):
            keyword = self.last
        self.last = keyword
        self.steps.append(step)
        self.keywords.append(keyword)

    def row(self, line: str) -> None:
        if self.steps:
            self.tables.setdefault(len(self.steps) - 1, []).append(_cells(line))


def parse_feature(text: str) -> list[Scenario]:
    """Scenarios with the Background's steps first and outlines expanded; doc strings and
    tags are not part of the vocabulary and are ignored."""
    background = _Steps()
    current = _Steps()
    scenarios: list[Scenario] = []
    name: str | None = None
    table: Table = []
    target: str = "none"

    def close() -> None:
        if name is not None:
            offset = len(background.steps)
            tables = {**background.tables, **{offset + i: r for i, r in current.tables.items()}}
            scenarios.extend(
                _expand(
                    name,
                    [*background.steps, *current.steps],
                    [*background.keywords, *current.keywords],
                    tables,
                    table,
                )
            )

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "@")):
            continue
        if line.startswith("Background:"):
            target = "background"
        elif line.startswith(("Scenario:", "Scenario Outline:", "Scenario Template:")):
            close()
            name, current, table, target = line.split(":", 1)[1].strip(), _Steps(), [], "scenario"
        elif line.startswith(("Examples:", "Scenarios:")):
            target = "examples"
        elif line.startswith("|"):
            if target == "examples":
                table.append(_cells(line))
            elif target in ("background", "scenario"):
                (background if target == "background" else current).row(line)
        elif (step := _step(line)) is not None and target in ("background", "scenario"):
            (background if target == "background" else current).add(line, step)
    close()
    return scenarios


# --- Generated calls (the properties' inputs) ----------------------------------------------

TEXTS = (
    "ada.okafor@example.org", "M1005", "Ada Okafor", "12", "-3", "3.5", "true", "False", "",
    "  spaced  ", "Customer needs a librarian.", 'a "quoted" word', "naïve café", "1e400",
)  # fmt: skip
PROPERTY_NAMES = ("query", "member_id", "loan_id", "summary", "notify", "options", "tags", "amount")
KINDS: tuple[Json, ...] = (
    "string", "integer", "number", "boolean", "object", "array",
    ["string", "null"], {"anyOf": [{"type": "string"}, {"type": "integer"}]}, None,
)  # fmt: skip


def _schema(rng: random.Random, kind: Json, name: str) -> dict[str, Json]:
    schema: dict[str, Json] = dict(cast("dict[str, Json]", kind)) if isinstance(kind, dict) else {}
    if isinstance(kind, str | list):
        schema["type"] = kind
    if rng.random() < 0.5:
        schema["title"] = name.replace("_", " ").title()
    return schema


def _plain(rng: random.Random, kind: Json) -> Json:
    match kind:
        case "integer":
            return rng.choice((0, 7, -2, 12, 1005))
        case "number":
            return rng.choice((0.5, 3.0, -1.25, 12))
        case "boolean":
            return rng.random() < 0.5
        case "object":
            return {"query": rng.choice(TEXTS)}
        case "array":
            return [rng.choice(TEXTS)]
        case _:
            return rng.choice(TEXTS)


def _mistyped(rng: random.Random, kind: Json) -> Json:
    match kind:
        case "integer":
            return rng.choice(("12", " 7 ", "twelve", 12.0, 3.5, True))
        case "number":
            return rng.choice(("3.5", "nan", "inf", "x", False))
        case "boolean":
            return rng.choice(("true", "FALSE", "yes", 1))
        case "string":
            return rng.choice((12, -3, 3.5, True, None))
        case _:
            return rng.choice((12, "12", None, True))


def _value(rng: random.Random, kind: Json, depth: int = 0) -> Json:
    form = rng.choice(
        ("plain", "plain", "mistyped", "wrapped", "garbled", "copied", "null", "nested")
    )
    match form:
        case "plain":
            return _plain(rng, kind)
        case "mistyped":
            return _mistyped(rng, kind)
        case "wrapped" if depth < 2:
            wrapped: dict[str, Json] = {
                "type": rng.choice(("string", "integer", "number", "boolean")),
                "value": _value(rng, kind, depth + 1),
            }
            if rng.random() < 0.4:
                wrapped["title"] = "Query"
            if rng.random() < 0.2:
                wrapped["description"] = "the value"
            return wrapped
        case "garbled":
            head = rng.choice(("string", "string", "integer", "object"))
            return {"type": f'{head}": "{rng.choice(TEXTS)}'}
        case "copied":
            return {"title": "Query", "type": rng.choice(("string", "integer"))}
        case "null":
            return None
        case _:
            return rng.choice(({"query": rng.choice(TEXTS)}, [rng.choice(TEXTS)], {}))


def generated(count: int, seed: int) -> list[Input]:
    """`count` on_call inputs from a seeded generator: every JSON type, plain, mistyped,
    schema-wrapped, garbled, copied-schema and undeclared arguments."""
    rng = random.Random(f"habitat-plugin-suite:{seed}")
    found: list[Input] = []
    for index in range(count):
        names = rng.sample(PROPERTY_NAMES, rng.randint(1, 3))
        properties = {name: _schema(rng, rng.choice(KINDS), name) for name in names}
        arguments: dict[str, Json] = {}
        for name in names:
            if rng.random() < 0.85:
                arguments[name] = _value(rng, properties[name].get("type"))
        if rng.random() < 0.2:
            arguments["extra"] = _value(rng, "string")
        tool = {
            "name": f"tool_{index % 5}",
            "description": "A generated tool.",
            "parameters": {"type": "object", "properties": properties},
            "kind": "read",
        }
        found.append({"hook": "on_call", "call": {"name": tool["name"], "arguments": arguments},
                      "tool": tool})  # fmt: skip
    return found


# --- Never invents (note 052) ----------------------------------------------------------------


def _same(first: Json, second: Json) -> bool:
    """Equal as JSON: `true` is not `1`, and `1` is not `1.0`."""
    return json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def _pieces(value: Json) -> Iterator[Json]:
    yield value
    if isinstance(value, dict):
        for inner in cast("dict[str, Json]", value).values():
            yield from _pieces(inner)
    elif isinstance(value, list):
        for inner in cast("list[Json]", value):
            yield from _pieces(inner)


def _coercions(value: Json) -> list[Json]:
    found: list[Json] = [value]
    if isinstance(value, bool):
        return [*found, json.dumps(value)]
    if isinstance(value, int | float):
        found.append(json.dumps(value))
        if isinstance(value, float) and value.is_integer():
            found.append(int(value))
        return found
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"-?\d+", text):
            found.append(int(text))
        try:
            number = float(text)
            if number == number and number not in (float("inf"), float("-inf")):
                found.append(number)
        except ValueError:
            pass
        if text.lower() in ("true", "false"):
            found.append(text.lower() == "true")
    return found


def _derived(out: Json, given: Json) -> bool:
    for piece in _pieces(given):
        if _same(out, piece):
            return True
        if isinstance(out, str) and isinstance(piece, str) and out in piece:
            return True
        if not isinstance(piece, dict | list) and any(_same(out, c) for c in _coercions(piece)):
            return True
    return False


def invented(given: Mapping[str, Json], out: Mapping[str, Json]) -> str | None:
    """Why `out` holds something `given` did not: an added key, or a value that is neither
    an input value, a value nested in it, text inside it, nor a scalar coercion of one."""
    for key, value in out.items():
        if key not in given:
            return f"added the argument {key!r}"
        if not _derived(value, given[key]):
            return f"{key}: {json.dumps(value)} is not in {json.dumps(given[key])}"
    return None


# --- Running a scenario ---------------------------------------------------------------------


@dataclass
class Group:
    """The hook inputs one step produced, and the assertions that judge their answers."""

    inputs: list[Input]
    checks: list[str] = field(default_factory=lambda: list[str]())
    deterministic: bool = False


@dataclass
class Plan:
    scenario: Scenario
    groups: list[Group]
    problem: str | None = None


def _json_arg(text: str) -> Json:
    return json.loads(text)


def plan_scenario(scenario: Scenario) -> Plan:
    tool: dict[str, Json] = {"name": "tool", "description": "", "parameters": {}, "kind": "read"}
    call: dict[str, Json] = {"name": "tool", "arguments": {}}
    groups: list[Group] = []
    try:
        for step in scenario.steps:
            if found := TOOL.match(step):
                tool = {"name": found.group(1), "description": "", "kind": "read",
                        "parameters": _json_arg(found.group(2))}  # fmt: skip
            elif found := WRITES.match(step):
                tool = {**tool, "kind": "write"}
            elif found := CALL.match(step):
                call = {"name": tool["name"], "arguments": _json_arg(found.group(1))}
                groups.append(Group([{"hook": "on_call", "call": call, "tool": tool}]))
            elif found := RETURNS.match(step):
                result = {"content": _json_arg(found.group(2)), "error": bool(found.group(1))}
                groups.append(Group([{"hook": "on_result", "call": call, "result": result}]))
            elif found := GENERATED.match(step):
                deterministic = DETERMINISTIC in scenario.steps
                batch = generated(int(found.group(1)), int(found.group(2)))
                groups.append(
                    Group(batch + batch if deterministic else batch, deterministic=deterministic)
                )
            elif groups and (
                RECEIVES.match(step)
                or READS.match(step)
                or NOTE.match(step)
                or step in (UNCHANGED, REFUSED, RESULT_UNCHANGED, *PROPERTIES)
            ):
                groups[-1].checks.append(step)
            else:
                return Plan(scenario, [], f"the suite runner does not know the step {step!r}")
    except json.JSONDecodeError as error:
        return Plan(scenario, [], f"a step's JSON does not parse: {error.msg}")
    if any(step in PROPERTIES for step in scenario.steps):
        scenario.kind = "property"
    return Plan(scenario, groups)


def decision_of(item: Input, answer: Answer) -> tuple[str, Json]:
    if answer.get("error"):
        return "error", str(answer["error"])
    if item["hook"] == "on_call":
        return rules.call_decision(item["call"], answer.get("answer"))
    return rules.result_decision(item["result"], answer.get("answer"))


def _show(decision: tuple[str, Json]) -> str:
    kind, value = decision
    return kind if value is None else f"{kind} {json.dumps(value)[:120]}"


def _check_one(step: str, item: Input, decision: tuple[str, Json]) -> str | None:
    kind, value = decision
    if found := RECEIVES.match(step):
        expected = _json_arg(found.group(1))
        got = item["call"]["arguments"] if kind == "pass" else value if kind == "call" else None
        return None if got is not None and _same(got, expected) else f"got {_show(decision)}"
    if found := READS.match(step):
        expected = _json_arg(found.group(1))
        got = item["result"]["content"] if kind == "pass" else value if kind == "result" else None
        return None if got == expected else f"got {_show(decision)}"
    if found := NOTE.match(step):
        wanted = _json_arg(found.group(1))
        ok = kind == "note" and isinstance(value, str) and wanted in value
        return None if ok else f"got {_show(decision)}"
    wanted_kind = {UNCHANGED: "pass", REFUSED: "refuse", RESULT_UNCHANGED: "pass"}[step]
    return None if kind == wanted_kind else f"got {_show(decision)}"


def _repaired_input(item: Input, decision: tuple[str, Json]) -> Input:
    kind, value = decision
    arguments = value if kind == "call" else item["call"]["arguments"]
    return {**item, "call": {**item["call"], "arguments": arguments}}


def _check_property(
    step: str, group: Group, decisions: list[tuple[str, Json]], second: list[tuple[str, Json]]
) -> str | None:
    half = len(group.inputs) // 2 if group.deterministic else len(group.inputs)
    for index, (item, decision) in enumerate(zip(group.inputs[:half], decisions, strict=False)):
        kind, value = decision
        where = f"on {json.dumps(item['call']['arguments'])[:120]}"
        if kind == "error":
            return f"the hook failed {where}: {value}"
        if step == NO_REFUSAL and kind == "refuse":
            return f"refused {where}: {value}"
        if step == NOT_INVENTED and kind == "call":
            why = invented(item["call"]["arguments"], cast("dict[str, Json]", value))
            if why is not None:
                return f"{why} ({where})"
        if step == IDEMPOTENT and index < len(second) and second[index][0] != "pass":
            return f"a second repair gave {_show(second[index])} ({where})"
        if step == DETERMINISTIC and not _same(list(decision), list(decisions[half + index])):
            return f"two answers to the same call differ {where}"
    return None


@dataclass
class Case:
    name: str
    kind: str
    passed: bool
    detail: str = ""


def judge(plan: Plan, answers: list[list[Answer]], second: list[list[Answer]] | None) -> Case:
    """One scenario's verdict from its groups' answers (and second-round answers)."""
    scenario = plan.scenario
    if plan.problem is not None:
        return Case(scenario.name, scenario.kind, False, plan.problem[:DETAIL])
    for index, group in enumerate(plan.groups):
        decisions = [decision_of(i, a) for i, a in zip(group.inputs, answers[index], strict=True)]
        again = second[index] if second is not None else []
        repaired = [_repaired_input(i, d) for i, d in zip(group.inputs, decisions, strict=False)]
        again_decisions = [decision_of(i, a) for i, a in zip(repaired, again, strict=False)]
        for step in group.checks:
            if step in PROPERTIES:
                why = _check_property(step, group, decisions, again_decisions)
            else:
                why = _check_one(step, group.inputs[0], decisions[0])
            if why is not None:
                return Case(scenario.name, scenario.kind, False, f"{step}: {why}"[:DETAIL])
    return Case(scenario.name, scenario.kind, True)


# --- The child process -----------------------------------------------------------------------

Spawn = Callable[[Path], Sequence[str]]


def default_spawn(worker: Path) -> Sequence[str]:
    """A fresh interpreter on the worker, isolated from the environment and user site."""
    return (sys.executable, "-I", str(worker))


@dataclass
class ChildFailure:
    outcome: str
    detail: str


def ask_child(
    request: Mapping[str, Json],
    inputs: list[Input],
    worker: Path,
    limit: float,
    spawn: Spawn,
) -> list[Answer] | ChildFailure:
    payload = json.dumps({**request, "op": "batch", "inputs": inputs}).encode()
    try:
        done = subprocess.run(
            list(spawn(worker)),
            input=b"plugin\n" + payload,
            capture_output=True,
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ChildFailure("timeout", f"the candidate did not answer within {limit:g} s")
    try:
        response = cast("dict[str, Json]", json.loads(done.stdout))
        answers = cast("list[Answer]", response["answers"])
    except (ValueError, KeyError, TypeError):
        tail = done.stderr.decode("utf-8", errors="replace")[-120:]
        return ChildFailure("error", f"the candidate's process gave no batch answer ({tail})")
    if response.get("error"):
        return ChildFailure("error", f"the candidate did not load: {response['error']}")
    if len(answers) != len(inputs):
        return ChildFailure("error", "the candidate's process answered a different batch")
    return answers


def _split(flat: list[Answer], groups: list[list[Input]]) -> list[list[Answer]]:
    found: list[list[Answer]] = []
    start = 0
    for inputs in groups:
        found.append(flat[start : start + len(inputs)])
        start += len(inputs)
    return found


# --- The report ------------------------------------------------------------------------------


def _report(
    outcome: str,
    started: float,
    *,
    suite: str = "",
    cases: list[Case] | None = None,
    problems: Sequence[str] = (),
    error: str = "",
) -> dict[str, Json]:
    found = cases or []
    return {
        "suite": suite,
        "outcome": outcome,
        "passed": outcome == "passed",
        "cases": [vars(case) for case in found],
        "problems": list(problems),
        "seconds": round(time.monotonic() - started, 3),
        "error": error,
    }


def suite_files(suites: Path, name: str) -> dict[str, bytes]:
    folder = suites / name
    if not folder.is_dir():
        return {}
    return {path.name: path.read_bytes() for path in sorted(folder.glob("*.feature"))}


def run(
    request: Mapping[str, Json],
    worker: Path,
    suites: Path | None = None,
    *,
    child_limit: float = CHILD_LIMIT_S,
    check: bool = True,
    spawn: Spawn = default_spawn,
) -> dict[str, Json]:
    """The suite of `request["plugin"]` against the candidate in `request["source"]`. `check`
    and `spawn` exist for the runner's own tests; no payload reaches them. A version 2 plugin
    (`protocol: habitat.plugin/2`) runs with version 2's vocabulary (`plugin_suite_v2`)."""
    started = time.monotonic()
    name = str(request.get("plugin", ""))
    if NAME.fullmatch(name) is None:
        return _report("refused", started, error=f"{name!r} is not a plugin name")
    files = suite_files(SUITES if suites is None else suites, name)
    if not files:
        return _report(
            "refused",
            started,
            error=f"no suite for the plugin {name}: a person writes the suite first, in "
            f"constitution/plugins/{name}/",
        )
    digest = rules.suite_digest(files)
    if request.get("protocol") == rules.PROTOCOL_V2:
        v2: Any = _sibling("plugin_suite_v2", "habitat_sandbox.plugin_suite_v2")
        return v2.run_v2(request, worker, files, digest, started, child_limit=child_limit)
    hooks = request.get("hooks")
    listed = [str(h) for h in cast("list[Json]", hooks)] if isinstance(hooks, list) else []
    if check:
        problems = rules.source_problems(str(request.get("source", "")), listed)
        if problems:
            rendered = [rules.render(p) for p in problems]
            return _report("refused", started, suite=digest, problems=rendered)
    plans = [plan_scenario(s) for text in files.values() for s in parse_feature(text.decode())]
    groups = [[i for g in plan.groups for i in g.inputs] for plan in plans]
    first = ask_child(request, [i for g in groups for i in g], worker, child_limit, spawn)
    if isinstance(first, ChildFailure):
        failed = [Case(p.scenario.name, p.scenario.kind, False, first.detail) for p in plans]
        return _report(first.outcome, started, suite=digest, cases=failed, error=first.detail)
    per_plan = _split(first, groups)
    answers = [
        _split(flat, [g.inputs for g in plan.groups])
        for flat, plan in zip(per_plan, plans, strict=True)
    ]
    # The idempotence round: every repaired call of a group that asks for it, once more.
    again_inputs: list[list[Input]] = []
    for plan, plan_answers in zip(plans, answers, strict=True):
        for group, group_answers in zip(plan.groups, plan_answers, strict=True):
            wanted = IDEMPOTENT in group.checks
            again_inputs.append(
                [
                    _repaired_input(i, decision_of(i, a))
                    for i, a in zip(group.inputs, group_answers, strict=True)
                ]
                if wanted
                else []
            )
    flat_again = [i for g in again_inputs for i in g]
    second: list[list[Answer]] = [[] for _ in again_inputs]
    if flat_again:
        found = ask_child(request, flat_again, worker, child_limit, spawn)
        if isinstance(found, ChildFailure):
            failed = [Case(p.scenario.name, p.scenario.kind, False, found.detail) for p in plans]
            return _report(found.outcome, started, suite=digest, cases=failed, error=found.detail)
        second = _split(found, again_inputs)
    cases: list[Case] = []
    position = 0
    for plan, plan_answers in zip(plans, answers, strict=True):
        count = len(plan.groups)
        cases.append(judge(plan, plan_answers, second[position : position + count]))
        position += count
    outcome = "passed" if all(case.passed for case in cases) else "failed"
    return _report(outcome, started, suite=digest, cases=cases)
