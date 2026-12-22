"""A version 2 plugin's suite, judged from another process (design note 108 §8). Standard
library only; it runs in the sandbox, in the test container's first process.

The runner interprets each scenario's steps in order and holds what they set up: the plugin's
state, the episode's history, the tool, and a cassette of broker answers. Every hook call goes
to a hook child (`session.py --child`), which loads the candidate in a fresh namespace per call
and answers; the child's broker requests come back here, are answered from the cassette and
logged here. The runner judges every decision itself with the rules' `answer_v2`: the
candidate never shares a process with its judge. A broker request the scenario did not script
fails the scenario, and so does a hook that fails (raises, times out, answers what the rules
refuse). Version 1's steps keep their meaning, generated-call properties included (their
determinism round runs in a second child, so a decision that varies between interpreters
shows).

Edit plans are checked here with `plan_problems`, the standard-library twin of
`habitat_core.edits.edit_problems` (a property test keeps the two in agreement).
"""

import importlib
import importlib.util
import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, cast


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


suite: Any = _sibling("plugin_suite", "habitat_sandbox.plugin_suite")
session: Any = _sibling("session", "habitat_sandbox.session")
host: Any = _sibling("plugin_host", "habitat_sandbox.plugin_host")
rules: Any = suite.rules

Json = Any
Event = dict[str, Json]
Decision = tuple[str, Json]

# `Manifest.state_bytes`'s default in `habitat_core.plugin_kinds`, for a manifest without one.
DEFAULT_STATE_CAP = 4_096
DETAIL = 200

# Version 2's steps (note 108 §8). JSON stays on one line; TEXT is a JSON string.
STATE = re.compile(r"^the state is (\{.*\})$")
HISTORY = re.compile(r'^the history holds a call to "([^"]+)" with (\{.*\})( that failed)?$')
CASSETTE = re.compile(r'^the broker answers "([^"]+)" with( an error)? (".*")$')
COMPOSITE = re.compile(r'^the agent calls the composite tool "([^"]+)" with (\{.*\})$')
DRAFT = re.compile(r'^the agent drafts the reply (".*")$')
TURNS = re.compile(r"^the model is about to read\b.*$")
LISTED = "the plugin's tools are listed"
ASKED = re.compile(r'^the broker was asked for "([^"]+)" with (\{.*\})$')
ASKED_NOTHING = "the broker was asked nothing"
READS_ERROR = re.compile(r'^the agent reads an error (".*")$')
REPLY_PASSES = "the reply passes"
CLEARS = re.compile(r"^the plan clears turn (\d+)$")
NOTHING = "the plan changes nothing"
OFFERS = re.compile(r'^it offers "([^"]+)" only$')
THEN_PATTERNS = (ASKED, READS_ERROR, CLEARS, OFFERS)
THEN_STEPS = (ASKED_NOTHING, REPLY_PASSES, NOTHING)


def as_object(value: object) -> dict[str, Json]:
    """A JSON object's fields, or none when the value is not an object."""
    if isinstance(value, dict):
        return cast("dict[str, Json]", value)
    return {}


def canonical(value: Json) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def state_cap(manifest: Json) -> int:
    found = (
        cast("Mapping[str, Json]", manifest).get("state_bytes")
        if isinstance(manifest, dict)
        else None
    )
    return found if isinstance(found, int) and not isinstance(found, bool) else DEFAULT_STATE_CAP


# --- Decisions -------------------------------------------------------------------------------


def decide(
    hook: str,
    event: Mapping[str, Json],
    answer: Json,
    error: str | None,
    cap: int,
    protocol: str = rules.PROTOCOL_V2,
) -> tuple[str, Json, dict[str, Json] | None]:
    """(kind, value, next state) of a hook's answer: the rules' reading (`answer_v2`, or for a
    version 1 plugin `call_decision` and `result_decision`), with an answer that changes nothing
    read as a pass: the same arguments, the same content, an empty plan."""
    if error is not None:
        return "error", error, None
    if protocol != rules.PROTOCOL_V2:
        if hook == "on_call":
            kind, value = rules.call_decision(event.get("call") or {}, answer)
        elif hook == "on_result":
            kind, value = rules.result_decision(event.get("result") or {}, answer)
        else:
            return "pass", None, None
        return kind, value, None
    kind, value, state = rules.answer_v2(hook, answer, cap)
    if kind == "call":
        original = cast("Mapping[str, Json]", event.get("call") or {}).get("arguments")
        if canonical(value) == canonical(original):
            kind, value = "pass", None
    elif kind == "result" and hook == "on_result":
        if value == cast("Mapping[str, Json]", event.get("result") or {}).get("content"):
            kind, value = "pass", None
    elif kind == "edits" and value == []:
        kind, value = "pass", None
    return kind, value, state


def show(decision: Decision) -> str:
    kind, value = decision
    return kind if value is None else f"{kind} {json.dumps(value)[:120]}"


def provides_problem(answer: Json, manifest: Json) -> str | None:
    """Why a `tools()` answer is not the manifest's `provides` (an omitted effect is a read)."""
    provides = (
        cast("Mapping[str, Json]", manifest).get("provides") if isinstance(manifest, dict) else None
    )
    if not isinstance(provides, list):
        return None

    def normal(tools: Json) -> str:
        listed = cast("list[Json]", tools) if isinstance(tools, list) else []
        return canonical([{"effect": "read", **t} if isinstance(t, dict) else t for t in listed])

    if normal(answer) != normal(provides):
        return "tools() does not answer exactly the manifest's provides"
    return None


# --- Edit plans (note 108 §4), as `habitat_core.edits` validates them ------------------------

PINNED_TAIL = 4
NOTE_LIMIT = 500
CLEARED = "[cleared]"
CHARS_PER_TOKEN = 4
EDIT_KEYS = {
    "clear": {"op", "turn"},
    "summarise": {"op", "from", "to", "text"},
    "note": {"op", "text"},
}


def _integer(value: Json) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _note(value: Json) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= NOTE_LIMIT


def _parse_edits(edits: Json) -> list[dict[str, Json]] | str:
    if not isinstance(edits, list):
        return "not an edit plan: the edits are a list"
    found: list[dict[str, Json]] = []
    for item in cast("list[Json]", edits):
        if not isinstance(item, dict):
            return "not an edit plan: an edit is an object"
        edit = cast("dict[str, Json]", item)
        op = edit.get("op")
        if not isinstance(op, str) or op not in EDIT_KEYS or set(edit) != EDIT_KEYS[op]:
            return "not an edit plan: an edit is clear (turn), summarise (from, to, text) or note"
        if op == "clear" and not _integer(edit["turn"]):
            return "not an edit plan: a clear names a turn by its index"
        if op == "summarise" and not (_integer(edit["from"]) and _integer(edit["to"])):
            return "not an edit plan: a summary spans two indices"
        if op in ("summarise", "note") and not _note(edit["text"]):
            return f"not an edit plan: a text is 1 to {NOTE_LIMIT} characters"
        found.append(edit)
    return found


def _view(turns: Sequence[Mapping[str, Json]], edits: Sequence[Mapping[str, Json]]) -> list[str]:
    cleared = {e["turn"] for e in edits if e["op"] == "clear"}
    starts = {e["from"]: e for e in edits if e["op"] == "summarise"}
    covered = {i for e in starts.values() for i in range(e["from"], e["to"] + 1)}
    texts: list[str] = []
    for turn in turns:
        index = turn["index"]
        if index in starts:
            texts.append(str(starts[index]["text"]))
        elif index in covered:
            continue
        else:
            texts.append(CLEARED if index in cleared else str(turn["text"]))
    return texts


def _tokens(texts: Sequence[str]) -> int:
    return sum(len(t) for t in texts) // CHARS_PER_TOKEN


def plan_problems(turns: Sequence[Mapping[str, Json]], edits: Json) -> list[str]:
    """Why a plan may not be applied to these turns; empty when it may (B108.4)."""
    parsed = _parse_edits(edits)
    if isinstance(parsed, str):
        return [parsed]
    count = len(turns)
    tail = {t["index"] for t in turns[-PINNED_TAIL:]}
    pinned = {
        t["index"]
        for t in turns
        if t.get("pinned") or t.get("role") == "customer" or t["index"] in tail
    }
    by_index = {t["index"]: t for t in turns}
    spans: list[tuple[int, int]] = []
    problems: list[str] = []
    for edit in parsed:
        if edit["op"] == "clear":
            i = edit["turn"]
            if i not in by_index:
                problems.append(f"index {i} is out of range (0 to {count - 1})")
            elif i in pinned:
                problems.append(f"turn {i} is pinned")
            elif by_index[i].get("kind") != "result":
                problems.append(f"turn {i} is not a tool result; only results are cleared")
            else:
                spans.append((i, i))
        elif edit["op"] == "summarise":
            a, b = edit["from"], edit["to"]
            if a not in by_index or b not in by_index or a > b:
                problems.append(f"the span {a} to {b} is out of range (0 to {count - 1})")
                continue
            inside = [by_index[i] for i in range(a, b + 1) if i in by_index]
            if any(t["index"] in pinned for t in inside):
                problems.append(f"the span {a} to {b} holds a pinned turn")
            held = {t.get("pair") for t in inside if t.get("pair") is not None}
            outside = {
                t.get("pair")
                for t in turns
                if not a <= t["index"] <= b and t.get("pair") is not None
            }
            if held & outside:
                problems.append(f"the span {a} to {b} breaks a call's pairing with its result")
            spans.append((a, b))
    problems.extend(
        f"the edits at {first} and {second} overlap"
        for (first, first_end), (second, _) in pairwise(sorted(spans))
        if second <= first_end
    )
    if not problems:
        before = _tokens([str(t["text"]) for t in turns])
        after = _tokens(_view(turns, parsed))
        if after > before:
            problems.append(f"the plan raises the view's tokens from {before} to {after}")
    return problems


def turns_from(table: Sequence[Sequence[str]] | None) -> list[dict[str, Json]] | str:
    """The turns a `When the model is about to read` table describes: one per row (kind, role,
    text; optionally pair and pinned). Without a pair column, a result pairs with the latest
    unpaired call before it. Customer messages and the last four turns are pinned."""
    if not table:
        return "the turns are a table under the step: kind, role, text"
    header = [cell.strip().lower() for cell in table[0]]
    if not {"kind", "role", "text"} <= set(header):
        return "the turns' table has the columns kind, role and text"
    turns: list[dict[str, Json]] = []
    open_calls: list[str] = []
    for index, row in enumerate(table[1:]):
        cells = dict(zip(header, row, strict=False))
        text = cells.get("text", "")
        if text.startswith('"'):
            try:
                parsed = json.loads(text)
                text = parsed if isinstance(parsed, str) else text
            except ValueError:
                pass
        kind = cells.get("kind", "message")
        pair: str | None = cells.get("pair") or None
        if "pair" not in header:
            if kind == "call":
                pair = f"call-{index}"
                open_calls.append(pair)
            elif kind == "result" and open_calls:
                pair = open_calls.pop()
        turns.append({
            "index": index,
            "kind": kind,
            "role": cells.get("role", ""),
            "text": text,
            "pair": pair,
            "pinned": cells.get("pinned", "").lower() in ("true", "yes", "1"),
        })  # fmt: skip
    for turn in turns:
        turn["pinned"] = bool(
            turn["pinned"]
            or turn["role"] == "customer"
            or turn["index"] >= len(turns) - PINNED_TAIL
        )
    return turns


# --- The children ------------------------------------------------------------------------------

Broker = Callable[[str, dict[str, Json]], dict[str, Json]]


def refuse_all(tool: str, arguments: dict[str, Json]) -> dict[str, Json]:
    del arguments
    return {"refused": f"no broker in this step: {tool}"}


class Children:
    """The candidate's hook children: the first answers everything, a second (started when a
    determinism or idempotence round needs it) answers those rounds. Each has its own clock."""

    def __init__(self, plugin: Mapping[str, Json], command: Sequence[str], limit: float) -> None:
        self.plugin = dict(plugin)
        self.command = tuple(command)
        self.limit = limit
        self.started: list[tuple[Any, float]] = []

    def ask(
        self, hook: str, event: Event, state: Mapping[str, Json], broker: Broker, which: int = 0
    ) -> tuple[Json, str | None]:
        while len(self.started) <= which:
            child = session.HookChild(self.plugin, self.command)
            self.started.append((child, time.monotonic() + self.limit))
        child, deadline = self.started[which]
        return child.call(hook, event, dict(state), broker, deadline)

    def stop(self) -> None:
        for child, _ in self.started:
            child.stop(contained=False)


# --- A scenario --------------------------------------------------------------------------------


@dataclass
class Act:
    hook: str
    event: Event
    decision: Decision
    log: list[tuple[str, dict[str, Json]]] = field(
        default_factory=lambda: list[tuple[str, dict[str, Json]]]()
    )
    unscripted: list[str] = field(default_factory=lambda: list[str]())


@dataclass
class Generated:
    group: Any
    decisions: list[Decision]
    again: list[Decision]


class ScenarioRun:
    """One scenario's steps, interpreted in order against the candidate's children."""

    def __init__(
        self,
        scenario: Any,
        children: Children,
        hooks: Sequence[str],
        manifest: Json,
    ) -> None:
        self.scenario = scenario
        self.children = children
        self.hooks = frozenset(hooks)
        self.manifest = manifest
        self.cap = state_cap(manifest)
        self.state: dict[str, Json] = {}
        self.history: list[dict[str, Json]] = []
        self.tool: dict[str, Json] = {"name": "tool", "description": "", "parameters": {},
                                      "kind": "read"}  # fmt: skip
        self.call: dict[str, Json] = {"name": "tool", "arguments": {}}
        self.cassette: dict[str, list[dict[str, Json]]] = {}
        self.served: dict[str, int] = {}
        self.last: Act | None = None
        self.generated: Generated | None = None

    @property
    def kind(self) -> str:
        return "property" if any(s in suite.PROPERTIES for s in self.scenario.steps) else "scenario"

    def run(self) -> Any:
        name, kind = self.scenario.name, self.kind
        keywords = self.scenario.keywords or ["Given"] * len(self.scenario.steps)
        for index, (keyword, step) in enumerate(zip(keywords, self.scenario.steps, strict=False)):
            try:
                why = self.step(keyword, step, self.scenario.tables.get(index))
            except json.JSONDecodeError as error:
                why = f"a step's JSON does not parse: {error.msg}"
            if why is not None:
                return suite.Case(name, kind, False, why[:DETAIL])
        return suite.Case(name, kind, True)

    # Given, When ------------------------------------------------------------------------------

    def step(self, keyword: str, step: str, table: Sequence[Sequence[str]] | None) -> str | None:
        if found := STATE.match(step):
            value = json.loads(found.group(1))
            if keyword == "Then":
                return self.judge(step, self.then_state(value))
            self.state = cast("dict[str, Json]", value)
            return None
        if found := suite.TOOL.match(step):
            self.tool = {"name": found.group(1), "description": "", "kind": "read",
                         "parameters": json.loads(found.group(2))}  # fmt: skip
            return None
        if suite.WRITES.match(step):
            self.tool = {**self.tool, "kind": "write"}
            return None
        if found := HISTORY.match(step):
            self.history.append({"name": found.group(1), "arguments": json.loads(found.group(2)),
                                 "content": "", "error": bool(found.group(3))})  # fmt: skip
            return None
        if found := CASSETTE.match(step):
            answer = {"content": json.loads(found.group(3)), "error": bool(found.group(2))}
            self.cassette.setdefault(found.group(1), []).append(answer)
            return None
        if found := suite.CALL.match(step):
            self.call = {"name": self.tool["name"], "arguments": json.loads(found.group(1))}
            return self.act("on_call", {"call": self.call, "tool": self.tool,
                                        "history": self.past()})  # fmt: skip
        if found := suite.RETURNS.match(step):
            result = {"content": json.loads(found.group(2)), "error": bool(found.group(1))}
            return self.act("on_result", {"call": self.call, "result": result})
        if found := COMPOSITE.match(step):
            arguments = json.loads(found.group(2))
            return self.act("run", {"tool": found.group(1), "arguments": arguments,
                                    "history": self.past()})  # fmt: skip
        if found := DRAFT.match(step):
            draft = json.loads(found.group(1))
            return self.act("on_reply", {"draft": draft, "history": self.past(), "rules": ""})
        if TURNS.match(step):
            turns = turns_from(table)
            if isinstance(turns, str):
                return f"{step}: {turns}"
            return self.act("before_model", {"turns": turns})
        if step == LISTED:
            return self.act("tools", {}, state={})
        if found := suite.GENERATED.match(step):
            return self.generate(int(found.group(1)), int(found.group(2)))
        if step in suite.PROPERTIES:
            return self.judge(step, self.property(step))
        return self.judge(step, self.then(step))

    def past(self) -> list[dict[str, Json]]:
        return [dict(h) for h in self.history]

    def judge(self, step: str, why: str | None) -> str | None:
        return None if why is None else f"{step}: {why}"

    def act(self, hook: str, event: Event, state: Mapping[str, Json] | None = None) -> str | None:
        """One hook call. A hook the plugin does not define passes, as in the rollout."""
        if hook not in self.hooks:
            self.last = Act(hook, event, ("pass", None))
            return None
        found = Act(hook, event, ("pass", None))

        def broker(tool: str, arguments: dict[str, Json]) -> dict[str, Json]:
            found.log.append((tool, arguments))
            answers = self.cassette.get(tool)
            if not answers:
                found.unscripted.append(tool)
                return {"refused": f"the scenario scripted no answer for {tool}"}
            used = self.served.get(tool, 0)
            self.served[tool] = used + 1
            return dict(answers[min(used, len(answers) - 1)])

        before = self.state if state is None else state
        answer, error = self.children.ask(hook, event, before, broker)
        kind, value, after = decide(hook, event, answer, error, self.cap)
        found.decision = (kind, value)
        self.last = found
        if found.unscripted:
            return (
                f'the broker was asked for "{found.unscripted[0]}", which the scenario did not '
                "script"
            )
        if kind == "error":
            return f"the hook failed: {value}"
        if after is not None and hook != "tools":
            self.state = after
        return None

    def generate(self, count: int, seed: int) -> str | None:
        """Version 1's generated calls, as `on_call` events with an empty state and history."""
        items: list[dict[str, Json]] = suite.generated(count, seed)
        deterministic = suite.DETERMINISTIC in self.scenario.steps
        idempotent = suite.IDEMPOTENT in self.scenario.steps
        first = [self.decide_item(item, 0) for item in items]
        twice = [self.decide_item(item, 1) for item in items] if deterministic else []
        repaired = [suite._repaired_input(i, d) for i, d in zip(items, first, strict=True)]  # pyright: ignore[reportPrivateUsage]
        again = [self.decide_item(item, 1) for item in repaired] if idempotent else []
        group = suite.Group(items + items if deterministic else items, deterministic=deterministic)
        self.generated = Generated(group, first + twice, again)
        return None

    def decide_item(self, item: Mapping[str, Json], which: int) -> Decision:
        if "on_call" not in self.hooks:
            return "pass", None
        event: Event = {"call": item["call"], "tool": item["tool"], "history": []}
        answer, error = self.children.ask("on_call", event, {}, refuse_all, which)
        kind, value, _ = decide("on_call", event, answer, error, self.cap)
        return kind, value

    # Then -------------------------------------------------------------------------------------

    def property(self, step: str) -> str | None:
        if self.generated is None:
            return "a property step needs generated calls before it"
        found = self.generated
        return suite._check_property(step, found.group, found.decisions, found.again)  # pyright: ignore[reportPrivateUsage]

    def then_state(self, expected: Json) -> str | None:
        if self.last is not None and self.last.decision[0] == "error":
            return "the hook failed"
        if canonical(self.state) == canonical(expected):
            return None
        return f"the state is {json.dumps(self.state)[:120]}"

    def then(self, step: str) -> str | None:
        known = (
            step in THEN_STEPS
            or step in (suite.UNCHANGED, suite.RESULT_UNCHANGED, suite.REFUSED)
            or any(p.match(step) for p in THEN_PATTERNS)
            or any(p.match(step) for p in (suite.RECEIVES, suite.READS, suite.NOTE))
        )
        if not known:
            return f"the suite runner does not know the step {step!r}"
        act = self.last
        if act is None:
            return "a Then step before any When"
        kind, value = act.decision
        got = f"got {show(act.decision)}"
        if found := suite.RECEIVES.match(step):
            expected = json.loads(found.group(1))
            arguments = act.event.get("call", {}).get("arguments") if kind == "pass" else value
            ok = act.hook == "on_call" and kind in ("pass", "call")
            return None if ok and canonical(arguments) == canonical(expected) else got
        if step in (suite.UNCHANGED, suite.RESULT_UNCHANGED):
            wanted = "on_call" if step == suite.UNCHANGED else "on_result"
            return None if act.hook == wanted and kind == "pass" else got
        if step == suite.REFUSED:
            return None if kind == "refuse" else got
        if found := READS_ERROR.match(step):
            return None if self.reads(act, json.loads(found.group(1)), error=True) else got
        if found := suite.READS.match(step):
            return None if self.reads(act, json.loads(found.group(1)), error=False) else got
        if found := suite.NOTE.match(step):
            wanted = json.loads(found.group(1))
            return None if kind == "note" and wanted in str(value) else got
        if step == REPLY_PASSES:
            return None if act.hook == "on_reply" and kind == "pass" else got
        if found := CLEARS.match(step):
            if act.hook != "before_model" or kind != "edits":
                return got
            problems = plan_problems(act.event["turns"], value)
            if problems:
                return f"the plan is not valid: {problems[0]}"
            clear = {"op": "clear", "turn": int(found.group(1))}
            return None if any(canonical(e) == canonical(clear) for e in value) else got
        if step == NOTHING:
            return None if act.hook == "before_model" and kind == "pass" else got
        if found := ASKED.match(step):
            wanted = (found.group(1), canonical(json.loads(found.group(2))))
            if any((tool, canonical(arguments)) == wanted for tool, arguments in act.log):
                return None
            return f"the broker was asked {[(t, a) for t, a in act.log]}"[:DETAIL]
        if step == ASKED_NOTHING:
            return None if not act.log else f"the broker was asked for {act.log[0][0]}"
        if found := OFFERS.match(step):
            if act.hook != "tools" or kind != "tools":
                return got
            names = [as_object(t).get("name") for t in value]
            if names != [found.group(1)]:
                return f"it offers {names}"
            return provides_problem(value, self.manifest)
        return f"the suite runner does not know the step {step!r}"

    def reads(self, act: Act, text: Json, *, error: bool) -> bool:
        kind, value = act.decision
        if act.hook == "run":
            return kind == "result" and value == {"content": text, "error": error}
        if act.hook == "on_result":
            result = act.event["result"]
            content = result["content"] if kind == "pass" else value if kind == "result" else None
            return content == text and result["error"] is error
        return False


# --- The run -----------------------------------------------------------------------------------


def run_v2(
    request: Mapping[str, Json],
    worker: Path,
    files: Mapping[str, bytes],
    digest: str,
    started: float,
    *,
    child_limit: float,
) -> dict[str, Json]:
    """The suite in `files` against the version 2 candidate in `request`."""
    source = str(request.get("source", ""))
    listed = request.get("hooks")
    hooks = [str(h) for h in cast("list[Json]", listed)] if isinstance(listed, list) else []
    manifest = request.get("manifest")
    problems = host.source_check(source, hooks, rules.PROTOCOL_V2, manifest)
    if problems:
        rendered = [rules.render(p) for p in problems]
        return suite._report("refused", started, suite=digest, problems=rendered)  # pyright: ignore[reportPrivateUsage]
    plugin = {"name": str(request.get("plugin", "plugin")), "source": source, "hooks": hooks,
              "protocol": rules.PROTOCOL_V2, "manifest": manifest}  # fmt: skip
    scenarios = [s for text in files.values() for s in suite.parse_feature(text.decode())]
    children = Children(plugin, session.child_command(worker.with_name("session.py")), child_limit)
    cases: list[Any] = []
    try:
        for scenario in scenarios:
            cases.append(ScenarioRun(scenario, children, hooks, manifest).run())
    except (session.ChildTimeoutError, session.ChildLostError) as failure:
        timed_out = isinstance(failure, session.ChildTimeoutError)
        detail = (
            f"the candidate did not answer within {child_limit:g} s"
            if timed_out
            else f"the candidate's process gave no answer ({failure})"[:DETAIL]
        )
        failed = [
            suite.Case(s.name, ScenarioRun(s, children, hooks, manifest).kind, False, detail)
            for s in scenarios
        ]
        outcome = "timeout" if timed_out else "error"
        return suite._report(outcome, started, suite=digest, cases=failed, error=detail)  # pyright: ignore[reportPrivateUsage]
    finally:
        children.stop()
    outcome = "passed" if cases and all(case.passed for case in cases) else "failed"
    return suite._report(outcome, started, suite=digest, cases=cases)  # pyright: ignore[reportPrivateUsage]
