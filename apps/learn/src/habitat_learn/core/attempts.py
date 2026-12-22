"""A learning loop's planner and a phase's attempt, their pure parts (design note 138 §3, §4).
Pure.

The planner reads the dossier control built from the record and answers one JSON object: the
loop's summary, the failure it should address, a hypothesis per attempt and what earlier
attempts showed does not work. An attempt first analyses failed train episodes and names one
pattern, the episodes that show it, the surface to change and its aim; then it makes one
change to that surface: a module's instructions, the playbook (the curator's deltas, merged as
note 107 §4 has it), or the harness profile's settings (the catalogue as examples of what can
be tried). Code goes through the coding agent's loop (`core/coding.py`) in the shell.

Every answer is read strictly: an answer cut off at its token limit, or one this module cannot
read, is never a plan or a change (B138.2, B138.3); the shell asks again once, saying why.
The prompts fit the reflection model's window: the 4B serves 16,384 tokens, prompt and answer
together, so records are clipped harder than a round's and a prompt stays under
`PROMPT_LIMIT` characters.
"""

import difflib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Final, cast

from habitat_core.context import AgentContext, PlaybookItem
from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.harness import HarnessSettings
from habitat_core.lab_types import Analysis, ChangeSurface, LocatedTurn
from habitat_core.learning import (
    PLAN_LINE_LIMIT,
    PLAN_SUMMARY_LIMIT,
    AttemptRequest,
    ClassChoice,
    JobResult,
    ModelChoice,
    PlanRequest,
    PlanResult,
    RoutedCluster,
)
from habitat_core.playbook import Merged
from habitat_core.weakness import NONE, Surface

from habitat_learn.core.reflective import feedback, opening

FENCED = re.compile(r"```[A-Za-z]*\s*\n?(.*?)```", re.DOTALL)
# About 6,000 tokens at 4 characters a token: room for a long answer in a 16k window.
PROMPT_LIMIT = 24_000
DOSSIER_LIMIT = 12_000
AIM_LIMIT = 300
PATTERN_LIMIT = 300
# Design note 138 §4: the failed episodes an analysis reads, each clipped to its first and
# last turns.
RECORD_LIMIT = 4
HEAD_TURNS = 6
TAIL_TURNS = 18
TURN_CHARS = 200
LINES_LIMIT = 40
MODULES: tuple[ChangeSurface, ...] = ("resolve", "triage")
WHY_CUT_OFF = "the answer was cut off at its token limit"
# Design note 144 §3: options read past the shortlist, so control's checks may discard some.
MODELS_SLACK = 3


# --- Reading answers ----------------------------------------------------------------------------


def stopped_at_limit(entry: Mapping[str, object]) -> bool:
    """B138.2, B138.3: whether one DSPy history entry's response stopped at its token limit
    (the provider's finish reason `length`), read from an object or a plain mapping."""
    response = entry.get("response")
    if response is None:
        return False
    choices: object = (
        cast(Mapping[str, object], response).get("choices")
        if isinstance(response, Mapping)
        else getattr(response, "choices", None)
    )
    if not isinstance(choices, Sequence):
        return False
    for choice in cast(Sequence[object], choices):
        reason: object = (
            cast(Mapping[str, object], choice).get("finish_reason")
            if isinstance(choice, Mapping)
            else getattr(choice, "finish_reason", None)
        )
        if reason == "length":
            return True
    return False


def complete_answer(text: str) -> str | None:
    """B138.2, B138.3 as amended on 25 Oct 2026: an answer that stopped at its token limit is
    read from its first fenced block when that block closes, fenced again, so a reader sees
    only it; none when no block closes, and then the answer is never used. The 4B answers
    early and goes on checking its answer until the limit (research note 11), so the cut
    falls after the answer, not in it."""
    found = FENCED.search(text)
    return f"```\n{found.group(1).strip()}\n```" if found is not None else None


def fenced(text: str) -> str | None:
    """The first fenced block's content, stripped; none when the answer holds none."""
    found = FENCED.search(text)
    return found.group(1).strip() if found is not None else None


def json_object(text: str) -> dict[str, object] | None:
    """The first JSON object in an answer: its fenced blocks, itself, its outermost braces."""
    stripped = text.strip()
    start, end = stripped.find("{"), stripped.rfind("}")
    candidates = [
        *(m.group(1).strip() for m in FENCED.finditer(text)),
        stripped,
        *((stripped[start : end + 1],) if 0 <= start < end else ()),
    ]
    for candidate in candidates:
        try:
            found: object = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(found, dict):
            return cast(dict[str, object], found)
    return None


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _strings(value: object, limit: int, most: int) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return ()
    found = [_clip(v, limit) for v in cast(list[object], value) if isinstance(v, str) and v.strip()]
    return tuple(found[:most])


# --- The planner (design note 138 §3) -----------------------------------------------------------


# Design note 156, D7: what each writing step of a loop over the processes changes.
STEP_CHANGES: Final[dict[str, str]] = {
    "context": "the agent's instructions and its playbook",
    "harness": "the agent's settings and its code plugins",
    "environment": "the rules of the agent's tools and what their results show it",
}


def plan_prompt(request: PlanRequest) -> str:
    dossier = "\n".join(request.dossier)
    if len(dossier) > DOSSIER_LIMIT:
        dossier = dossier[:DOSSIER_LIMIT] + "\n[... the rest of the dossier left out]"
    phase = (
        f"the {request.phase} phase, with at most {request.attempts} attempt"
        f"{'s' if request.attempts != 1 else ''}"
        if request.phase is not None
        else "no phase: every layer is settled"
    )
    scope = "this loop's phase"
    first = '"one change for attempt 1, the most promising first"'
    most = request.attempts
    give = f"Give at most {most} hypotheses; leave a list empty when you have nothing for it."
    if request.steps:
        # Design note 156, D7: one hypothesis per writing step, in the loop's order.
        named = [f"the {s} step ({STEP_CHANGES.get(s, s)})" for s in request.steps]
        phase = "its steps in order, one attempt each: " + "; then ".join(named)
        most = len(request.steps)
        scope = "this loop"
        first = f'"one change for the {request.steps[0]} step"'
        give = (
            f"Give one hypothesis per step, in that order: {most} in all, the first for "
            f'{named[0].split(" (")[0]}; write "" for a step you have nothing for.'
        )
    return f"""You plan learning loop {request.loop} of an experiment that improves a customer \
service agent one layer at a time (model, prompt, harness, environment). This loop runs \
{phase}. Each attempt analyses failed episodes, makes one change and plays it on a panel of \
tasks; a statistical rule, not you, decides whether a change is adopted. Your plan informs \
what the attempts try: which failure to address first, what each attempt should try, and \
what earlier attempts showed does not work.

### What the record says

{dossier}

### Answer

Answer with one JSON object inside one ``` block, and no other text:
{{"summary": "what this loop will do and why, at most {PLAN_SUMMARY_LIMIT} characters",
 "focus": "the one failure {scope} should address, at most {PLAN_LINE_LIMIT} characters",
 "hypotheses": [{first}, "..."],
 "avoid": ["what an earlier attempt tried that did not work", "..."]}}
{give}\
{models_question(request)}{class_question(request)}"""


def models_question(request: PlanRequest) -> str:
    """Design note 144 §3: in an agent's first loop, the shortlist's question: the agent's
    card, each option's card with its screens for other agents, and the answer's `models`."""
    if not request.shortlist or not request.models:
        return ""
    agent = "\n".join(f"- {line}" for line in request.agent_card) or "- (no card)"
    cards: list[str] = []
    for card in request.models:
        cards.append(f"- {card.card}")
        cards.extend(f"  - screened for {line}" for line in card.screens)
    options = "\n".join(cards)
    return f"""

### The models step: shortlist at most {request.shortlist} model options

This loop's models step screens only the options you shortlist for this agent, once in the \
experiment: whatever it finds settles the agent's model. Choose the options most likely to \
make this agent's decisions right at its failures, or as right and faster; name none when no \
option is a plausible improvement.

The agent:
{agent}

The catalogue (the option's name first):
{options}

Add to the same JSON object:
 "models": [{{"option": "an option's name from the catalogue", "reason": "one sentence"}}],
 "models_reason": "why you named none, when the list is empty"
Name at most {request.shortlist}, the most promising first."""


def class_question(request: PlanRequest) -> str:
    """Design note 158 (B158.16): in a class loop, the class's question: one failure class of at
    least `classes` of the survey's failed tasks, stated without any task's specifics, with the
    layer of its one step."""
    if not request.classes:
        return ""
    return f"""

### The failure class: name one

This loop learns one failure class of this agent: a way it fails that recurs across distinct \
tasks of its department, named in the department's terms ("hands the customer to a person \
while fixable steps remain", "asks for identifiers it can look up", "does not recover after a \
tool error"). Choose it from the survey's failed tasks in the record: at least \
{request.classes} of the tasks, by their task ids as the record gives them, none an earlier \
loop used. Some of them are shown to the learners; the change is measured on the others, \
which the learners never see, so a change that only fixes one task scores nothing. State the \
class so it holds for tasks you have not read: the statement must hold no task's \
identifiers, names, places, dates or amounts, or the class is discarded. Name the one layer \
whose change could fix the class: "context" for missing knowledge or a missing procedure, \
"harness" for a missing capability or a guard, "environment" for an ambiguous policy or a \
curriculum. The loop runs that one step only; your hypotheses for the other steps are kept \
for later loops.

Add to the same JSON object:
 "class": {{"statement": "the class, at most {PLAN_LINE_LIMIT} characters", "tasks": ["a task id", \
"..."], "layer": "context, harness or environment", "reason": "why that layer, one sentence"}}"""


def read_class(found: Mapping[str, object]) -> ClassChoice | None:
    """Design note 158 (B158.16): the class a planner named, its fields clipped; none when it
    named none or gave no statement."""
    named = found.get("class")
    if not isinstance(named, dict):
        return None
    entry = cast(dict[str, object], named)
    statement = entry.get("statement")
    if not isinstance(statement, str) or not statement.strip():
        return None
    tasks = entry.get("tasks")
    listed = (
        tuple(str(t).strip() for t in cast(list[object], tasks) if str(t).strip())[:60]
        if isinstance(tasks, list)
        else ()
    )
    layer = entry.get("layer")
    reason = entry.get("reason")
    return ClassChoice(
        statement=_clip(statement.strip(), PLAN_LINE_LIMIT),
        tasks=listed,
        layer=layer.strip() if isinstance(layer, str) else "",
        reason=_clip(reason, PLAN_LINE_LIMIT) if isinstance(reason, str) else "",
    )


def read_models(found: Mapping[str, object], shortlist: int) -> tuple[tuple[ModelChoice, ...], str]:
    """Design note 144 §3: the shortlisted options in the planner's order, each with its
    reason (at most a few more than `shortlist`, so control's checks can discard some), and
    why it named none."""
    if shortlist <= 0:
        return (), ""
    listed = found.get("models")
    chosen: list[ModelChoice] = []
    if isinstance(listed, list):
        for item in cast(list[object], listed)[: shortlist + MODELS_SLACK]:
            if isinstance(item, str) and item.strip():
                chosen.append(ModelChoice(option=item.strip()))
            elif isinstance(item, dict):
                entry = cast(dict[str, object], item)
                option, reason = entry.get("option"), entry.get("reason")
                if isinstance(option, str) and option.strip():
                    chosen.append(
                        ModelChoice(
                            option=option.strip(),
                            reason=_clip(reason, PLAN_LINE_LIMIT)
                            if isinstance(reason, str)
                            else "",
                        )
                    )
    why = found.get("models_reason")
    return tuple(chosen), _clip(why, PLAN_LINE_LIMIT) if isinstance(why, str) else ""


def read_plan(text: str, attempts: int, shortlist: int = 0, classes: int = 0) -> PlanResult | str:
    """The planner's plan, its fields clipped; or why it cannot be read (B138.2). Design
    note 144 §3: its fenced block or its first JSON object is read and any prose around it
    dropped (a harness's answer may open with a sentence of its own), and, when it was asked,
    its shortlist."""
    found = json_object(text)
    if found is None:
        return "the answer holds no JSON object"
    summary = found.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return "the answer has no summary"
    focus = found.get("focus")
    models, why = read_models(found, shortlist)
    return PlanResult(
        summary=_clip(summary, PLAN_SUMMARY_LIMIT),
        focus=_clip(focus, PLAN_LINE_LIMIT) if isinstance(focus, str) else "",
        hypotheses=_strings(found.get("hypotheses"), PLAN_LINE_LIMIT, max(attempts, 0)),
        avoid=_strings(found.get("avoid"), PLAN_LINE_LIMIT, 10),
        models=models,
        models_reason=why,
        failure_class=read_class(found) if classes else None,
    )


# --- The analysis (design note 138 §4) -----------------------------------------------------------


def _turn(turn: object) -> str | None:
    match turn:
        case Message(role="customer", content=content):
            return f"Customer: {_clip(content, TURN_CHARS)}"
        case Message(role="agent", content=content):
            return f"Agent: {_clip(content, TURN_CHARS)}"
        case ToolCall(side=side, name=name, arguments=arguments):
            who = "Agent" if side == "agent" else "Customer"
            return f"{who} called {name}({_clip(str(arguments), TURN_CHARS)})"
        case ToolResult(content=content, error=error):
            return f"{'Tool error' if error else 'Tool result'}: {_clip(content, TURN_CHARS)}"
        case _:
            return None


def short_conversation(result: JobResult) -> str:
    """The episode's turns, its first `HEAD_TURNS` and last `TAIL_TURNS` when longer."""
    lines = [line for t in result.archive.record.transcript if (line := _turn(t)) is not None]
    if len(lines) <= HEAD_TURNS + TAIL_TURNS:
        return "\n".join(lines)
    left_out = len(lines) - HEAD_TURNS - TAIL_TURNS
    return "\n".join((*lines[:HEAD_TURNS], f"[{left_out} turns left out]", *lines[-TAIL_TURNS:]))


def record_text(result: JobResult, turn: LocatedTurn | None = None) -> str:
    """One failed episode as the analysis reads it; design note 141 §1 (B141.9): with the
    action it went wrong at, when the grader located it."""
    task = result.archive.record.task
    located = f"Where it went wrong: {turn.text}\n" if turn is not None and turn.text else ""
    return (
        f"## Episode {result.episode_id} ({task.department} task {task.id})\n"
        f"Customer's opening: {opening(result)}\n"
        f"{located}"
        f"Conversation:\n{short_conversation(result)}\n"
        f"Feedback: {feedback(result)}"
    )


def records_text(
    results: Sequence[JobResult], limit: int, turns: Mapping[str, LocatedTurn] | None = None
) -> str:
    """As many of the failed episodes as fit in `limit` characters, at most `RECORD_LIMIT`,
    each with its located turn when `turns` has one."""
    texts: list[str] = []
    used = 0
    for result in results[:RECORD_LIMIT]:
        text = record_text(result, (turns or {}).get(result.episode_id))
        if texts and used + len(text) > limit:
            break
        texts.append(text[:limit] if not texts else text)
        used += len(text)
    return "\n\n".join(texts) or "No failed episode was recorded."


# Design note 144 §9 (B144.33): what a change is for when the agent has no failed episode.
KEEP_AND_FASTER: Final = "keep the decisions it got right and resolve its visits faster"


def failing(request: AttemptRequest) -> bool:
    """Whether the attempt works from failed episodes: it does unless it has none and passed
    ones (B144.33: an agent without a located failure)."""
    return bool(request.failures) or not request.passes


def episodes_of(request: AttemptRequest) -> tuple[str, Sequence[JobResult]]:
    """The episodes an attempt's prompts show, with their heading: the failed train episodes,
    or, for an agent without one, its passed ones (B144.33)."""
    if failing(request):
        return "Failed train episodes", request.failures
    return "Passed train episodes", request.passes


def clusters_text(clusters: Sequence[RoutedCluster]) -> str:
    return (
        "\n".join(
            f"- {c.cluster.id}: {c.cluster.support} episodes on tasks "
            f"{', '.join(c.cluster.tasks)}; routed to {c.surface.replace('_', ' ')}"
            for c in clusters
        )
        or "- none mined"
    )


SURFACE_TEXT: dict[ChangeSurface, str] = {
    "resolve": "the resolve module's instructions (how the agent works through a request)",
    "triage": "the triage module's instructions (how it labels the customer's need)",
    "playbook": "the playbook (short strategies, pitfalls and tool recipes it reads)",
    "settings": "the harness profile's settings (limits, middlewares, sub-agents, retrieval)",
    "code": "a plugin: code in the harness (a new tool, a guard, an argument repair, a check)",
    "curriculum": "the curriculum the learners train on",
}


def analysis_prompt(
    request: AttemptRequest,
    available: Sequence[ChangeSurface],
    clusters: Sequence[RoutedCluster],
    note: str = "",
) -> str:
    """The analysis's prompt: the plan, earlier attempts, the clusters, the failed episodes."""
    surfaces = "\n".join(f"- {s}: {SURFACE_TEXT[s]}" for s in available)
    earlier = "\n".join(f"- {line}" for line in request.earlier) or "- none yet"
    avoid = "\n".join(f"- {line}" for line in request.avoid) or "- nothing recorded"
    opening = (
        "You analyse why a customer service agent failed, so that attempt "
        f"{request.attempt} of this loop's {request.layer} phase can make one change that fixes "
        "the most important failure."
        if failing(request)
        else f"You analyse how a customer service agent can {KEEP_AND_FASTER}, so that attempt "
        f"{request.attempt} of this loop's {request.layer} phase can make one change for that."
    )
    clusters_head = (
        "Failure clusters among the failed train episodes"
        if failing(request)
        else "Clusters among the train episodes"
    )
    heading, episodes = episodes_of(request)
    head = f"""{opening} A statistical rule decides afterwards whether the change is kept.

### The plan

Focus: {request.focus or "not set"}
This attempt's hypothesis: {request.hypothesis or "not set"}
Avoid:
{avoid}
{measured_text(request)}
### Earlier attempts and what they measured

{earlier}

Address a pattern no earlier attempt of this phase addressed, while one remains.

### {clusters_head}

{clusters_text(clusters)}

### What you may change (choose one)

{surfaces}
"""
    tail = f"""
### Answer

Name one failure pattern the episodes show, the episodes that show it (their ids above), the \
one surface from the list that should change, and the aim: one sentence, at most {AIM_LIMIT} \
characters, saying what the change should fix. Answer with one JSON object inside one ``` \
block and no other text:
{{"pattern": "...", "evidence": ["<episode id>", "..."], "surface": "<one of: \
{", ".join(available)}>", "aim": "..."}}"""
    if note:
        tail += f"\n\nYour previous answer could not be used: {note}. Answer again."
    room = PROMPT_LIMIT - len(head) - len(tail) - 40
    found = records_text(episodes, room, request.turns)
    return f"{head}\n### {heading}\n\n{found}\n{tail}"


# B138.31 (note 138, amended 25 Oct 2026 (6, 8)): control's line for an earlier attempt names
# the pattern its analysis addressed and its aim (`earlier_lines`); an attempt addresses one no
# earlier attempt of its layer addressed, while one remains.
_TRIED = re.compile(
    r"^loop \d+, (?P<layer>\w+) attempt \d+ \([^)]*\): pattern: (?P<pattern>.+?); "
    r"aim: (?P<aim>.+?); "
)

# The cluster surfaces each layer's attempts change (note 109 §3's routes).
LAYER_SURFACES: dict[str, frozenset[Surface]] = {
    "prompt": frozenset({"context"}),
    "harness": frozenset({"harness_code", "harness_config"}),
    "environment": frozenset({"environment"}),
}


def tried_patterns(earlier: Sequence[str], layer: str) -> tuple[tuple[str, str], ...]:
    """The patterns earlier attempts of `layer` addressed, each with its aim, from control's
    lines, in order."""
    found = (_TRIED.match(line) for line in earlier)
    return tuple(
        dict.fromkeys((m["pattern"], m["aim"]) for m in found if m and m["layer"] == layer)
    )


def _names(text: str, mechanism: str) -> bool:
    """Whether a text names a mechanism: its last part (a tool, or a path's field) as a word."""
    word = mechanism.lower().rstrip("/").rsplit("/", 1)[-1]
    if mechanism == NONE or not word:
        return False
    return re.search(rf"(?<![a-z0-9_]){re.escape(word)}(?![a-z0-9_])", text) is not None


def _named(text: str, clusters: Sequence[RoutedCluster]) -> frozenset[str]:
    """The clusters a text names: by their ids, else by their mechanisms."""
    lowered = text.lower()
    ids = frozenset(r.cluster.id for r in clusters if r.cluster.id.lower() in lowered)
    return ids or frozenset(
        r.cluster.id for r in clusters if _names(lowered, r.cluster.signature.mechanism)
    )


def _addressed(pattern: str, aim: str, clusters: Sequence[RoutedCluster]) -> frozenset[str]:
    """The clusters an attempt addressed: those its pattern names, else those its aim names,
    else its pattern's words."""
    words = " ".join(re.findall(r"[a-z0-9_]+", pattern.lower()))
    return _named(pattern, clusters) or _named(aim, clusters) or frozenset({f"words: {words}"})


def repeated(
    pattern: str,
    aim: str,
    layer: str,
    tried: Sequence[tuple[str, str]],
    clusters: Sequence[RoutedCluster],
) -> str | None:
    """Why an analysis's pattern cannot be used: an earlier attempt of the layer addressed it
    and an addressable cluster none addressed remains; none when it may be used."""
    done = frozenset(c for p, a in tried for c in _addressed(p, a, clusters))
    if not _addressed(pattern, aim, clusters) & done:
        return None
    own = LAYER_SURFACES.get(layer, frozenset())
    left = sorted(
        (r for r in clusters if r.surface != "not_addressable" and r.cluster.id not in done),
        key=lambda r: r.surface not in own,
    )
    if not left:
        return None
    return (
        f"an earlier {layer} attempt already addressed {pattern}; name a failure pattern no "
        f"earlier attempt addressed, such as {', '.join(r.cluster.id for r in left[:4])}"
    )


def read_analysis(
    text: str, available: Sequence[ChangeSurface], episodes: frozenset[str]
) -> Analysis | str:
    """The analysis, its pattern and aim clipped and its evidence the failed episodes it
    names; or why it cannot be read."""
    found = json_object(text)
    if found is None:
        return "the answer holds no JSON object"
    surface = found.get("surface")
    if surface not in available:
        return f"its surface {surface!r} is not one of {', '.join(available)}"
    pattern, aim = found.get("pattern"), found.get("aim")
    if not isinstance(pattern, str) or not pattern.strip():
        return "the answer names no pattern"
    if not isinstance(aim, str) or not aim.strip():
        return "the answer states no aim"
    cited = _strings(found.get("evidence"), 200, 50)
    return Analysis(
        pattern=_clip(pattern, PATTERN_LIMIT),
        evidence=tuple(e for e in dict.fromkeys(cited) if e in episodes),
        surface=cast(ChangeSurface, surface),
        aim=_clip(aim, AIM_LIMIT),
    )


def available_surfaces(request: AttemptRequest, harness_code: bool) -> tuple[ChangeSurface, ...]:
    """The surfaces this attempt may change: the request's, but code without a coding model
    or without a cluster routed to harness code (note 109 §4 ties a plugin to one), and a
    module the agent does not run."""
    found: list[ChangeSurface] = []
    for surface in request.surfaces:
        if surface == "code" and (request.coding is None or not harness_code):
            continue
        if surface in MODULES and request.modules and surface not in request.modules:
            continue
        found.append(surface)
    return tuple(found)


def measured_text(request: AttemptRequest) -> str:
    """Design note 144 §10 (B144.38): where the screen measures the change, as a section of
    the learners' prompts; empty when the request names no point, so a prompt reads as
    before."""
    if not request.screened_at:
        return ""
    points = "\n".join(f"- {line}" for line in request.screened_at)
    return f"""
{MEASURED_HEAD}

The change is measured only at these decisions of the agent's recorded visits, each asked \
again with the change and without it: it must change the agent's answer at each failure point \
and keep the agent's answer at each canary.
{points}
"""


MEASURED_HEAD = "### Where the change is measured"


def _intro(request: AttemptRequest, analysis: Analysis) -> str:
    evidence = ", ".join(analysis.evidence) or "none named"
    return f"""You make one change to a customer service agent, attempt {request.attempt} of a \
{request.layer} phase. An analysis of its {"failed " if failing(request) else ""}episodes found:
Pattern: {analysis.pattern}
Episodes that show it: {evidence}
Aim of the change: {analysis.aim}
{measured_text(request)}"""


# --- Instructions -------------------------------------------------------------------------------


def _goal(request: AttemptRequest) -> str:
    """What a change makes the agent do: no longer fail this way, or (B144.33) keep its right
    decisions and go faster."""
    if failing(request):
        return "no longer fails this way"
    return "keeps the decisions it got right and resolves its visits faster"


def current_instructions(request: AttemptRequest, module: str) -> str:
    return request.context.instructions.get(module) or request.defaults.get(module, "")


def instructions_prompt(
    request: AttemptRequest, analysis: Analysis, module: str, note: str = ""
) -> str:
    current = current_instructions(request, module)
    head = (
        _intro(request, analysis)
        + f"""
Rewrite the {module} module's instructions so that the agent {_goal(request)}, and keep what \
already works. Change what the aim needs; do not rewrite for style.

### The current instructions

```
{current}
```
"""
    )
    tail = """
### Answer

Answer with the complete new instructions inside one ``` block, and nothing else."""
    if note:
        tail += f"\n\nYour previous answer could not be used: {note}. Answer again."
    room = PROMPT_LIMIT - len(head) - len(tail) - 40
    heading, episodes = episodes_of(request)
    return f"{head}\n### {heading}\n\n{records_text(episodes, room)}\n{tail}"


def read_instructions(text: str, current: str) -> str | tuple[str]:
    """The new instructions, or (why,) when the answer has none or changes nothing."""
    found = fenced(text)
    if found is None:
        return ("the answer holds no ``` block",)
    if not found:
        return ("the instructions are empty",)
    if found.strip() == current.strip():
        return ("the instructions are unchanged",)
    return found


# --- Settings -----------------------------------------------------------------------------------


def settings_prompt(
    request: AttemptRequest, analysis: Analysis, background: str, note: str = ""
) -> str:
    current = json.dumps(request.profile.settings.model_dump(mode="json"), indent=2, sort_keys=True)
    prompt = (
        _intro(request, analysis)
        + f"""
Change the harness profile's settings so that the agent {_goal(request)}. The \
middlewares, sub-agents and limits below are examples of what can be tried, not a list to \
work through: choose the one change the aim calls for and keep every other setting as it is.

### The current settings

```json
{current}
```

{background}"""
    )
    if note:
        prompt += f"\n\nYour previous answer could not be used: {note}. Answer again."
    return prompt


def settings_text(text: str) -> str:
    """The settings' JSON text from an answer: its fenced block or its outermost braces."""
    found = json_object(text)
    return json.dumps(found) if found is not None else text


# --- The change in lines ------------------------------------------------------------------------


def text_lines(label: str, before: str, after: str) -> tuple[str, ...]:
    """A unified diff of a text, its header the label, at most `LINES_LIMIT` lines."""
    diff = [
        line
        for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=1)
        if not line.startswith(("---", "+++"))
    ]
    return (f"{label}:", *diff[: LINES_LIMIT - 1])


def settings_lines(before: HarnessSettings, after: HarnessSettings) -> tuple[str, ...]:
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    return tuple(
        f"{key}: {json.dumps(old.get(key))[:80]} -> {json.dumps(new.get(key))[:80]}"
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    )[:LINES_LIMIT]


def playbook_lines(before: Sequence[PlaybookItem], merged: Merged) -> tuple[str, ...]:
    """A playbook change in lines: the operations applied, each item added or whose text
    changed, each item removed, and the operations dropped; at most `LINES_LIMIT` lines."""
    texts = {i.id: i.text for i in before}
    kept = {i.id for i in merged.playbook}
    lines = (
        "playbook:",
        *merged.applied,
        *(f"+ {i.id}: {i.text}" for i in merged.playbook if texts.get(i.id) != i.text),
        *(f"- {k}: {t}" for k, t in texts.items() if k not in kept),
        *(f"dropped {d}" for d in merged.dropped),
    )
    return lines[:LINES_LIMIT]


def departments_of(request: AttemptRequest) -> tuple[str, ...]:
    """The agent's departments as the attempt knows them: the request's (B156.21), its
    failures' and its digests'."""
    found = [r.archive.record.task.department for r in request.failures]
    return tuple(
        dict.fromkeys((*request.departments, *found, *_digest_departments(request.context)))
    )


def _digest_departments(context: AgentContext) -> tuple[str, ...]:
    return tuple(sorted(context.digests))
