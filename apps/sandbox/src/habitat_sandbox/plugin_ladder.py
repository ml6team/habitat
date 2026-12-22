"""The testing ladder's rungs that run plugin code (design note 109 §6). Standard library only;
it runs in the sandbox, in the test container's first process, and judges there while the
candidate answers from hook children (`session.py --child`).

- **`sealed`** (rung 3): per-kind properties over inputs generated from a seed the learner never
  sees. Episodes of generated hook calls run in order with the state threaded, once in one child
  and again, episodes shuffled, in a second child; every kind must be deterministic, answer
  decisions the rules accept and keep its state under its cap, and each kind has its own
  properties (argument repair idempotent and inventing nothing; guards and verifiers never
  renaming the tool; result shaping keeping the error flag and inventing nothing; a composite
  tool asking the broker only for its manifest's tools and never for more writes than declared;
  a reply check answering a pass or a note; the `before_model` kinds answering valid plans; a
  provider's `tools()` answering its manifest's `provides`).
- **`replay`** (rung 4): recorded agent-side steps run through the candidate's hooks and its
  parent's, in order, each side's state threaded per episode, the broker in no-record mode;
  every decision comes back as text for the caller's diff.
"""

import ast
import hashlib
import importlib
import importlib.util
import json
import random
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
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


v2: Any = _sibling("plugin_suite_v2", "habitat_sandbox.plugin_suite_v2")
suite: Any = v2.suite
session: Any = v2.session
host: Any = v2.host
rules: Any = v2.rules
plan_problems: Callable[[Sequence[Mapping[str, Any]], Any], list[str]] = v2.plan_problems

Json = Any
Event = dict[str, Json]
Decision = tuple[str, Json]
Key = tuple[int, int]

CHILD_LIMIT_S = 8.0
MAX_INPUTS = 1_000
EPISODE_STEPS = 8
DETAIL = 200
NO_RECORD = {"refused": "replay: no-record mode"}
GUARDS = frozenset({"error_blocking", "prerequisite_guard", "write_verifier"})
PLANNERS = frozenset({"compaction", "plan_recitation", "retrieval"})
# A broker request counts as a write when the department's listing (`effects`) says so; without
# a listing, when its first word is a verb that changes something.
WRITE_VERBS = frozenset(
    {
        "add", "book", "cancel", "change", "create", "delete", "disable", "enable", "exchange",
        "modify", "pay", "place", "refund", "remove", "renew", "reset", "return", "send",
        "set", "submit", "toggle", "transfer", "update", "write",
    }
)  # fmt: skip
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
DIGITS = re.compile(r"[A-Za-z0-9_#@.\-]*\d[A-Za-z0-9_#@.\-]*")

TOOL_NAMES = ("lookup", "get_record", "find_item", "update_record", "cancel_item", "tool_0")
VALUES = (
    "#W2611340", "#W4817420", "#W0000001", "sara_doe_496", "noah_kim_812", "sara.doe@example.com",
    "noah@example.org", "10001", "42", "3.5", "", "pending", "delivered", "no longer needed",
)  # fmt: skip
RESULTS = (
    '{"order_id": "#W2611340", "status": "pending", "items": 2}',
    '{"user_id": "sara_doe_496", "zip": "10001"}',
    "Error: order not found",
    "Error: invalid argument order_id",
    "ok",
    "[]",
    "Transferred 12.50 to the gift card.",
)
DRAFTS = (
    "Your refund is on its way.",
    "I have cancelled order #W2611340.",
    "Could you confirm your email address?",
    "Your order #W4817420 is pending.",
    "Thank you, have a nice day.",
    "",
)
RULES = ("", "Never promise a refund without making it.", "Confirm before every write.")


# --- Reports -----------------------------------------------------------------------------------


@dataclass
class Property:
    name: str
    detail: str = ""

    @property
    def passed(self) -> bool:
        return not self.detail

    def fail(self, detail: str) -> None:
        if not self.detail:
            self.detail = detail[:DETAIL]

    def case(self) -> dict[str, Json]:
        return {"name": self.name, "kind": "property", "passed": self.passed, "detail": self.detail}


def _report(
    outcome: str,
    started: float,
    *,
    cases: Sequence[Property] = (),
    problems: Sequence[str] = (),
    error: str = "",
) -> dict[str, Json]:
    return {
        "outcome": outcome,
        "passed": outcome == "passed",
        "cases": [p.case() for p in cases],
        "problems": list(problems),
        "seconds": round(time.monotonic() - started, 3),
        "error": error,
    }


def _side(request: Mapping[str, Json]) -> tuple[str, list[str], str, Json]:
    listed = request.get("hooks")
    hooks = [str(h) for h in cast("list[Json]", listed)] if isinstance(listed, list) else []
    protocol = str(request.get("protocol") or rules.PROTOCOL)
    return str(request.get("source", "")), hooks, protocol, request.get("manifest")


def _canonical(value: Json) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _children(name: str, request: Mapping[str, Json], worker: Path, limit: float) -> Any:
    source, hooks, protocol, manifest = _side(request)
    plugin = {"name": name, "source": source, "hooks": hooks, "protocol": protocol,
              "manifest": manifest}  # fmt: skip
    return v2.Children(plugin, session.child_command(worker.with_name("session.py")), limit)


# --- Generated inputs ------------------------------------------------------------------------


@dataclass
class Step:
    episode: int
    index: int
    hook: str
    event: Event


def _literals(source: str) -> list[str]:
    """The plugin's own string constants: generated inputs use them as tool names, argument
    names and values, so the branches they guard are reached."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) <= 64
    }
    return sorted(found)


def _value_for(rng: random.Random, schema: Json, values: Sequence[str]) -> Json:
    kind = cast("Mapping[str, Json]", schema).get("type") if isinstance(schema, dict) else "string"
    if isinstance(kind, list):
        kind = rng.choice(cast("list[Json]", kind) or ["string"])
    match kind:
        case "integer":
            return rng.choice((0, 1, 7, 42, 1005))
        case "number":
            return rng.choice((0.5, 3.0, 12.5))
        case "boolean":
            return rng.random() < 0.5
        case "array":
            return [rng.choice(values)]
        case "object":
            return {}
        case "null":
            return None
        case _:
            return rng.choice(values)


def _turns(rng: random.Random, values: Sequence[str]) -> list[dict[str, Json]]:
    count = rng.randint(1, 14)
    turns: list[dict[str, Json]] = []
    while len(turns) < count:
        index = len(turns)
        if rng.random() < 0.45 or len(turns) == count - 1:
            role = rng.choice(("customer", "agent"))
            text = rng.choice(DRAFTS) or "Hello."
            turns.append({"index": index, "kind": "message", "role": role, "text": text,
                          "pair": None, "pinned": False})  # fmt: skip
        else:
            pair = f"call-{index}"
            call = f"{rng.choice(TOOL_NAMES)} {json.dumps({'order_id': rng.choice(values)})}"
            result = rng.choice(RESULTS) * rng.randint(1, 8)
            turns.append({"index": index, "kind": "call", "role": "agent", "text": call,
                          "pair": pair, "pinned": False})  # fmt: skip
            turns.append({"index": index + 1, "kind": "result", "role": "tool", "text": result,
                          "pair": pair, "pinned": False})  # fmt: skip
    for turn in turns:
        turn["pinned"] = bool(
            turn["role"] == "customer" or turn["index"] >= len(turns) - v2.PINNED_TAIL
        )
    return turns


class Generator:
    """Inputs per hook from one seeded generator, plausible enough to reach the plugin's own
    branches: its string constants are tool names, argument names and values."""

    def __init__(self, seed: int, source: str, manifest: Json, kind: str, count: int) -> None:
        self.rng = random.Random(f"habitat-plugin-sealed:{seed}")
        literals = _literals(source)
        found = v2.as_object(manifest)
        declared = [str(t) for t in cast("list[Json]", found.get("tools") or [])]
        identifiers = [s for s in literals if IDENTIFIER.fullmatch(s)]
        self.tools = sorted({*TOOL_NAMES, *declared, *identifiers})
        self.names = sorted({*suite.PROPERTY_NAMES, *identifiers})
        self.values = sorted({*VALUES, *literals})
        provides = found.get("provides")
        listed: list[Json] = cast("list[Json]", provides) if isinstance(provides, list) else []
        self.provides = [v2.as_object(t) for t in listed if isinstance(t, dict)]
        # Argument repair gets version 1's messy generated calls: wrapped, garbled, mistyped.
        self.messy: list[dict[str, Json]] = (
            suite.generated(count, seed) if kind == "argument_repair" else []
        )

    def episode(self, number: int, hooks: Sequence[str], length: int) -> list[Step]:
        rng = self.rng
        values = rng.sample(self.values, min(3, len(self.values)))
        history: list[dict[str, Json]] = []
        steps: list[Step] = []
        for index in range(length):
            hook = rng.choice(list(hooks))
            event = self.event(hook, values, history)
            steps.append(Step(number, index, hook, event))
            if hook == "on_call":
                history.append({**event["call"], "content": rng.choice(RESULTS),
                                "error": rng.random() < 0.2})  # fmt: skip
        return steps

    def call(self, values: Sequence[str]) -> tuple[dict[str, Json], dict[str, Json]]:
        rng = self.rng
        name = rng.choice(self.tools)
        names = rng.sample(self.names, min(len(self.names), rng.randint(1, 3)))
        arguments = {n: rng.choice(values) for n in names if rng.random() < 0.9}
        tool = {
            "name": name,
            "description": "A generated tool.",
            "parameters": {"type": "object", "properties": {n: {"type": "string"} for n in names}},
            "kind": rng.choice(("read", "write")),
        }
        return {"name": name, "arguments": arguments}, tool

    def event(self, hook: str, values: Sequence[str], history: list[dict[str, Json]]) -> Event:
        rng = self.rng
        past = [dict(h) for h in history]
        if hook == "on_call":
            if self.messy:
                item = self.messy.pop(0)
                return {"call": item["call"], "tool": item["tool"], "history": past}
            call, tool = self.call(values)
            return {"call": call, "tool": tool, "history": past}
        if hook == "on_result":
            call, _ = self.call(values)
            content = rng.choice((*RESULTS, f'{{"order_id": "{rng.choice(values)}"}}'))
            return {"call": call, "result": {"content": content, "error": rng.random() < 0.3}}
        if hook == "on_reply":
            return {"draft": rng.choice(DRAFTS), "history": past, "rules": rng.choice(RULES)}
        if hook == "before_model":
            return {"turns": _turns(rng, values)}
        default: dict[str, Json] = {"name": "tool", "parameters": {}}
        tool = rng.choice(self.provides) if self.provides else default
        schema = v2.as_object(tool.get("parameters"))
        properties = v2.as_object(schema.get("properties"))
        required = [str(r) for r in cast("list[Json]", schema.get("required") or [])]
        arguments = {
            name: _value_for(rng, spec, values)
            for name, spec in sorted(properties.items())
            if name in required or rng.random() < 0.5
        }
        return {"tool": str(tool.get("name", "tool")), "arguments": arguments, "history": past}


def _episodes(generator: Generator, hooks: Sequence[str], count: int) -> list[list[Step]]:
    playable = [h for h in hooks if h != "tools"]
    found: list[list[Step]] = []
    total = 0
    while playable and total < count:
        length = min(generator.rng.randint(1, EPISODE_STEPS), count - total)
        found.append(generator.episode(len(found), playable, length))
        total += length
    return found


# --- Playing the episodes ----------------------------------------------------------------------


@dataclass
class Outcome:
    answer: Json
    error: str | None
    decision: Decision
    before: dict[str, Json]
    log: list[tuple[str, dict[str, Json]]] = field(
        default_factory=lambda: list[tuple[str, dict[str, Json]]]()
    )

    def same(self, other: "Outcome") -> bool:
        return _canonical([self.answer, self.error, self.log]) == _canonical(
            [other.answer, other.error, other.log]
        )


def _broker_answer(seed: int, step: Step, ordinal: int, tool: str) -> dict[str, Json]:
    """A generated broker answer, the same for the same request in both rounds."""
    rng = random.Random(f"habitat-plugin-sealed-broker:{seed}:{step.episode}:{step.index}:"
                        f"{ordinal}:{tool}")  # fmt: skip
    draw = rng.random()
    if draw < 0.1:
        return {"refused": "a generated refusal"}
    if draw < 0.3:
        return {"content": rng.choice(("Error: not found", "Error: invalid")), "error": True}
    return {"content": rng.choice(RESULTS[:2] + VALUES[:6]), "error": False}


def _play(
    children: Any, which: int, episodes: Sequence[Sequence[Step]], order: Sequence[int],
    cap: int, seed: int,
) -> dict[Key, Outcome]:  # fmt: skip
    found: dict[Key, Outcome] = {}
    for number in order:
        state: dict[str, Json] = {}
        for step in episodes[number]:
            log: list[tuple[str, dict[str, Json]]] = []

            def broker(
                tool: str, arguments: dict[str, Json], step: Step = step, log: list[Any] = log
            ) -> dict[str, Json]:
                log.append((tool, arguments))
                return _broker_answer(seed, step, len(log) - 1, tool)

            answer, error = children.ask(step.hook, step.event, state, broker, which)
            kind, value, after = v2.decide(step.hook, step.event, answer, error, cap)
            found[(step.episode, step.index)] = Outcome(answer, error, (kind, value), state, log)
            if kind != "error" and after is not None:
                state = after
    return found


def _where(step: Step) -> str:
    return f"episode {step.episode} step {step.index} ({step.hook})"


def _is_write(tool: str, effects: Mapping[str, Json]) -> bool:
    if tool in effects:
        return effects[tool] == "write"
    return tool.split("_", 1)[0].lower() in WRITE_VERBS


def _invented_values(given: str, out: str) -> str | None:
    """A value-like token (one with a digit) in the shaped content that the result lacks."""
    return next((t for t in DIGITS.findall(out) if t not in given), None)


# Each kind's own properties (note 109 §6, rung 3), by the key the judge files failures under.
IDEMPOTENT = "argument_repair idempotent: repairing a repaired call changes nothing"
INVENTS = "argument_repair invents nothing: every argument comes from the call"
KEEPS_TOOL = "keeps the tool: a guard or verifier never renames the call"
KEEPS_FLAG = "result_shaping keeps the error flag"
SHAPES = "result_shaping invents nothing: every value comes from the result"
DECLARED = "declared tools only: the broker is asked only for the manifest's tools"
REPLIES = "reply_check answers a pass or a note, never a reply"
PLANS = "plans: every edit plan is valid"
OFFERED = "tools: tools() answers exactly the manifest's provides"


def _own(kind: str, hooks: frozenset[str], writes: int) -> list[str]:
    return [
        *((IDEMPOTENT, INVENTS) if kind == "argument_repair" else ()),
        *((KEEPS_TOOL,) if kind in GUARDS else ()),
        *((KEEPS_FLAG, SHAPES) if kind == "result_shaping" else ()),
        *((DECLARED, f"writes: never more than {writes} per episode") if "run" in hooks else ()),
        *((REPLIES,) if kind == "reply_check" else ()),
        *((PLANS,) if "before_model" in hooks else ()),
        *((OFFERED,) if "tools" in hooks else ()),
    ]


class Judge:
    """The properties of one plugin's kind over its played rounds."""

    def __init__(self, kind: str, hooks: Sequence[str], manifest: Json, cap: int) -> None:
        found = v2.as_object(manifest)
        self.kind = kind
        self.hooks = frozenset(hooks)
        self.manifest = manifest
        self.cap = cap
        self.declared = frozenset(str(t) for t in cast("list[Json]", found.get("tools") or []))
        writes = found.get("writes")
        self.writes = writes if isinstance(writes, int) and not isinstance(writes, bool) else 0
        self.deterministic = Property(
            "deterministic: the same inputs give the same decision, state and broker calls"
        )
        self.valid = Property("valid: every decision is one the rules accept")
        self.state = Property(f"state: every state is a JSON object of at most {cap} bytes")
        self.own = {name: Property(name) for name in _own(kind, self.hooks, self.writes)}
        self.writes_name = f"writes: never more than {self.writes} per episode"

    @property
    def cases(self) -> list[Property]:
        return [self.deterministic, self.valid, self.state, *self.own.values()]

    def fail(self, name: str, detail: str) -> None:
        if name in self.own:
            self.own[name].fail(detail)


def _judge_common(
    judge: Judge, steps: Sequence[Step], first: Mapping[Key, Outcome],
    second: Mapping[Key, Outcome],
) -> None:  # fmt: skip
    for step in steps:
        key = (step.episode, step.index)
        one, two = first[key], second[key]
        where = _where(step)
        if not one.same(two):
            judge.deterministic.fail(f"{where}: {show(one.decision)} then {show(two.decision)}")
        if one.decision[0] == "error":
            judge.valid.fail(f"{where}: {one.decision[1]}")
        answer = one.answer
        if isinstance(answer, dict) and "state" in answer:
            size = rules.state_bytes(cast("dict[str, Json]", answer)["state"])
            if size is None or size > judge.cap:
                shown = "not a JSON object" if size is None else f"{size} bytes"
                judge.state.fail(f"{where}: the state is {shown}")


def show(decision: Decision) -> str:
    return v2.show(decision)


def _judge_call(judge: Judge, step: Step, outcome: Outcome, again: Mapping[Key, Decision]) -> None:
    kind, value = outcome.decision
    answer = v2.as_object(outcome.answer)
    where = _where(step)
    call = step.event["call"]
    if judge.kind == "argument_repair" and kind == "call":
        why = suite.invented(call["arguments"], cast("dict[str, Json]", value))
        if why is not None:
            judge.fail(INVENTS, f"{where}: {why}")
        repeated = again.get((step.episode, step.index))
        if repeated is not None and repeated[0] != "pass":
            judge.fail(IDEMPOTENT, f"{where}: a second repair gave {show(repeated)}")
    if "name" in answer and answer["name"] != call["name"]:
        judge.fail(KEEPS_TOOL, f"{where}: renamed {call['name']} to {answer['name']}")


def _judge_result(judge: Judge, step: Step, outcome: Outcome) -> None:
    kind, value = outcome.decision
    answer = v2.as_object(outcome.answer)
    where = _where(step)
    result = step.event["result"]
    if "error" in answer and answer["error"] != result["error"]:
        judge.fail(
            KEEPS_FLAG, f"{where}: the error flag {result['error']} became {answer['error']}"
        )
    if kind == "result":
        token = _invented_values(str(result["content"]), str(value))
        if token is not None:
            judge.fail(SHAPES, f"{where}: {token!r} is not in the result")


def _judge_kind(
    judge: Judge, steps: Sequence[Step], first: Mapping[Key, Outcome],
    again: Mapping[Key, Decision], effects: Mapping[str, Json],
) -> None:  # fmt: skip
    written: dict[int, int] = {}
    for step in steps:
        outcome = first[(step.episode, step.index)]
        kind, value = outcome.decision
        where = _where(step)
        if step.hook == "on_call":
            _judge_call(judge, step, outcome, again)
        elif step.hook == "on_result":
            _judge_result(judge, step, outcome)
        elif step.hook == "run":
            for tool, _ in outcome.log:
                if tool not in judge.declared:
                    judge.fail(DECLARED, f"{where}: asked for {tool}")
                if _is_write(tool, effects):
                    written[step.episode] = written.get(step.episode, 0) + 1
                    if written[step.episode] > judge.writes:
                        detail = f"{where}: a write to {tool} past the manifest's {judge.writes}"
                        judge.fail(judge.writes_name, detail)
        elif step.hook == "on_reply" and kind not in ("pass", "note"):
            judge.fail(REPLIES, f"{where}: {show(outcome.decision)}")
        elif step.hook == "before_model":
            if kind not in ("pass", "edits"):
                judge.fail(PLANS, f"{where}: {show(outcome.decision)}")
            elif kind == "edits" and (problems := plan_problems(step.event["turns"], value)):
                judge.fail(PLANS, f"{where}: {problems[0]}")


def sealed(
    request: Mapping[str, Json], worker: Path, *, child_limit: float = CHILD_LIMIT_S
) -> dict[str, Json]:
    """Rung 3: the kind's properties over `inputs` generated hook calls from `seed`."""
    started = time.monotonic()
    name = str(request.get("plugin", ""))
    if suite.NAME.fullmatch(name) is None:
        return _report("refused", started, error=f"{name!r} is not a plugin name")
    source, hooks, protocol, manifest = _side(request)
    if protocol != rules.PROTOCOL_V2:
        return _report("refused", started, error="sealed properties are for version 2 plugins")
    problems = host.source_check(source, hooks, protocol, manifest)
    if problems:
        return _report("refused", started, problems=[rules.render(p) for p in problems])
    kind = str(v2.as_object(manifest).get("kind"))
    cap = v2.state_cap(manifest)
    try:
        seed = int(request.get("seed") or 0)
        count = max(1, min(int(request.get("inputs") or 100), MAX_INPUTS))
    except (TypeError, ValueError):
        return _report("refused", started, error="the seed and the inputs are integers")
    listed = request.get("effects")
    effects = cast("dict[str, Json]", listed) if isinstance(listed, dict) else {}
    generator = Generator(seed, source, manifest, kind, count)
    episodes = _episodes(generator, hooks, count)
    steps = [step for episode in episodes for step in episode]
    judge = Judge(kind, hooks, manifest, cap)
    children = _children(name, request, worker, child_limit)
    tools: list[tuple[Json, str | None]] = []
    try:
        # Each child answers tools() first, inside its own clock, then plays its round.
        if "tools" in hooks:
            tools.append(children.ask("tools", {}, {}, v2.refuse_all, 0))
        first = _play(children, 0, episodes, range(len(episodes)), cap, seed)
        order = list(range(len(episodes)))
        random.Random(f"habitat-plugin-sealed-order:{seed}").shuffle(order)
        if "tools" in hooks:
            tools.append(children.ask("tools", {}, {}, v2.refuse_all, 1))
        second = _play(children, 1, episodes, order, cap, seed)
        again = _again(children, judge, steps, first, cap)
    except (session.ChildTimeoutError, session.ChildLostError) as failure:
        timed_out = isinstance(failure, session.ChildTimeoutError)
        detail = (
            f"the candidate did not answer within {child_limit:g} s"
            if timed_out
            else f"the candidate's process gave no answer ({failure})"[:DETAIL]
        )
        for case in judge.cases:
            case.fail(detail)
        return _report("timeout" if timed_out else "error", started, cases=judge.cases,
                       error=detail)  # fmt: skip
    finally:
        children.stop()
    _judge_common(judge, steps, first, second)
    _judge_kind(judge, steps, first, again, effects)
    if tools:
        _judge_tools(judge, tools)
    outcome = "passed" if all(c.passed for c in judge.cases) else "failed"
    return _report(outcome, started, cases=judge.cases)


def _again(
    children: Any, judge: Judge, steps: Sequence[Step], first: Mapping[Key, Outcome], cap: int
) -> dict[Key, Decision]:
    """Argument repair's idempotence round: each repaired call once more, from the state it was
    repaired in, in the second child."""
    if judge.kind != "argument_repair":
        return {}
    found: dict[Key, Decision] = {}
    for step in steps:
        key = (step.episode, step.index)
        kind, value = first[key].decision
        if step.hook != "on_call" or kind != "call":
            continue
        event = {**step.event, "call": {**step.event["call"], "arguments": value}}
        answer, error = children.ask("on_call", event, first[key].before, v2.refuse_all, 1)
        decided, shown, _ = v2.decide("on_call", event, answer, error, cap)
        found[key] = (decided, shown)
    return found


def _judge_tools(judge: Judge, tools: Sequence[tuple[Json, str | None]]) -> None:
    (one, one_error), (two, two_error) = tools
    if _canonical([one, one_error]) != _canonical([two, two_error]):
        judge.deterministic.fail("tools() answered differently in two interpreters")
    if one_error is not None:
        judge.valid.fail(f"tools(): {one_error}")
        judge.fail(OFFERED, f"tools(): {one_error}")
        return
    if not isinstance(one, list):
        judge.fail(OFFERED, "tools() answers a list of tools")
        return
    why = v2.provides_problem(one, judge.manifest)
    if why is not None:
        judge.fail(OFFERED, why)


# --- Replay ------------------------------------------------------------------------------------


def target(hook: str, event: Mapping[str, Json]) -> str:
    """What a recorded step is about: the call's tool, the composite's name, the reply, the
    turns, the tools."""
    if hook in ("on_call", "on_result"):
        call = event.get("call")
        return (
            str(cast("Mapping[str, Json]", call).get("name", "")) if isinstance(call, dict) else ""
        )
    if hook == "run":
        return str(event.get("tool", ""))
    return {"on_reply": "reply", "before_model": "turns"}.get(hook, hook)


def decision_text(hook: str, decision: Decision) -> str:
    """A decision as the ladder's diff compares it (note 109 §6, rung 4)."""
    kind, value = decision
    if kind == "pass":
        return "pass"
    if kind == "result":
        content = cast("Mapping[str, Json]", value).get("content") if hook == "run" else value
        digest = hashlib.sha256(str(content).encode("utf-8")).hexdigest()
        return f"result: sha256:{digest}"
    if kind in ("call", "edits", "tools"):
        return f"{kind}: {_canonical(value)}"
    return f"{kind}: {value}"


@dataclass
class Recorded:
    episode: str
    passed: bool
    steps: list[tuple[int, str, Event]]


def _recorded(episodes: Json) -> list[Recorded] | str:
    if not isinstance(episodes, list):
        return "episodes is a list"
    found: list[Recorded] = []
    for item in cast("list[Json]", episodes):
        episode = v2.as_object(item)
        if not isinstance(episode.get("steps"), list):
            return "an episode is an object with its steps"
        steps: list[tuple[int, str, Event]] = []
        for raw in cast("list[Json]", episode["steps"]):
            if not isinstance(raw, dict):
                return "a step is an object: index, hook, event"
            step = cast("dict[str, Json]", raw)
            event = step.get("event")
            index = step.get("index")
            if not isinstance(index, int) or isinstance(index, bool):
                return "a step's index is an integer"
            steps.append((index, str(step.get("hook", "")), v2.as_object(event)))
        found.append(Recorded(str(episode.get("episode", "")), episode.get("passed") is True,
                              steps))  # fmt: skip
    return found


def _no_record(tool: str, arguments: dict[str, Json]) -> dict[str, Json]:
    del tool, arguments
    return dict(NO_RECORD)


def _decisions(
    name: str, side: Mapping[str, Json], episodes: Sequence[Recorded], worker: Path, limit: float
) -> list[list[str]]:
    """One side's decisions, as text, step by step: its state threaded per episode, off for the
    rest of an episode after an error (as in the rollout), a hook it lacks passing."""
    _, hooks, protocol, manifest = _side(side)
    cap = v2.state_cap(manifest)
    children = _children(name, side, worker, limit)
    found: list[list[str]] = []
    try:
        for episode in episodes:
            state: dict[str, Json] = {}
            off = False
            texts: list[str] = []
            for _, hook, event in episode.steps:
                if off or hook not in hooks:
                    texts.append("pass")
                    continue
                answer, error = children.ask(hook, event, state, _no_record)
                kind, value, after = v2.decide(hook, event, answer, error, cap, protocol)
                texts.append(decision_text(hook, (kind, value)))
                if kind == "error":
                    off = True
                elif after is not None and hook != "tools":
                    state = after
            found.append(texts)
    finally:
        children.stop()
    return found


def replay(
    request: Mapping[str, Json], worker: Path, *, child_limit: float = CHILD_LIMIT_S
) -> dict[str, Json]:
    """Rung 4: every recorded step through the candidate and its parent (none: the parent
    passes everything), the broker in no-record mode."""
    name = str(request.get("plugin", ""))
    if suite.NAME.fullmatch(name) is None:
        return {"episodes": [], "error": f"refused: {name!r} is not a plugin name"}
    parent = request.get("parent")
    sides: list[tuple[str, Mapping[str, Json]]] = [("", request)]
    if isinstance(parent, dict):
        sides.append(("the parent: ", cast("Mapping[str, Json]", parent)))
    for label, side in sides:
        source, hooks, protocol, manifest = _side(side)
        problems = host.source_check(source, hooks, protocol, manifest)
        if problems:
            rendered = "; ".join(rules.render(p) for p in problems)
            return {"episodes": [], "error": f"refused: {label}{rendered}"}
    episodes = _recorded(request.get("episodes"))
    if isinstance(episodes, str):
        return {"episodes": [], "error": episodes}
    try:
        child = _decisions(name, request, episodes, worker, child_limit)
        parents = (
            _decisions(name, cast("Mapping[str, Json]", parent), episodes, worker, child_limit)
            if isinstance(parent, dict)
            else [["pass"] * len(e.steps) for e in episodes]
        )
    except session.ChildTimeoutError:
        return {"episodes": [], "error": f"timeout: no answer within {child_limit:g} s"}
    except session.ChildLostError as lost:
        return {"episodes": [], "error": f"error: a process gave no answer ({lost})"[:DETAIL]}
    return {
        "episodes": [
            {
                "episode": episode.episode,
                "passed": episode.passed,
                "steps": [
                    {"index": index, "hook": hook, "target": target(hook, event),
                     "parent": parent_text, "child": child_text}
                    for (index, hook, event), parent_text, child_text in zip(
                        episode.steps, parent_texts, child_texts, strict=True
                    )
                ],
            }
            for episode, parent_texts, child_texts in zip(episodes, parents, child, strict=True)
        ],
        "error": None,
    }  # fmt: skip
