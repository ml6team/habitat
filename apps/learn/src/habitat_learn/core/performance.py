"""The performance agent's two tasks and the checks on its answers (design note 159 §3 and §4,
"How step 3 is built": B159.54, B159.64 to B159.66; "How steps 4 and 5 are built": B159.93).
Pure.

The agent runs twice in a loop, each time as a recursive language model: for a **plan** that
answers one diagnosis, and for the **change set** that carries the plan out. This module holds
what the shell builds the two modules from (the signatures, the instructions, the contract
texts and the inputs, every one a function of the ask alone, B159.56), the checks that turn a
submitted answer into a plan or a change set, and the pure parts of the workshop: the agent's
configuration as its bench holds it, and a learner's proposal in the change set's shape.

**The change set as the agent writes it** is a list of changes, each on one surface:

- `{"surface": "resolve" | "triage", "instructions": "<the module's complete new text>"}`
- `{"surface": "playbook", "operations": [{"op": "add", "text": ..., "type"?: ..., "scope"?:
  ...}, {"op": "replace", "id": ..., "text": ...}, {"op": "remove", "id": ...}]}`
- `{"surface": "settings", "settings": {<the settings that change, and no other>}}`

`checked` turns it into one learner-shaped change a surface (`AttemptResult`, its `surface`
set and its `lines` computed as an attempt computes them), so control registers a change set
exactly as it registers a learner's attempt. The playbook's operations go through the
curator's merge (note 107 §4), which gives an item its id and keeps a person's items theirs;
an operation cites the bench's learning episodes, since the class's learning visits are what
the change rests on.

**A change set with no plan (B159.93).** When the lab agent goes from a diagnosis straight to
`implement`, the ask holds no plan and, in `like`, the lines of a change set the precedents
hold as adopted for a like class. The module is then built from a signature with `like` in the
plan's place and instructions that say to start from it. An ask with a plan is built exactly
as before; `like` plays no part in it.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from habitat_core.classes import leak_words, leaked
from habitat_core.context import ITEM_LIMIT, MODULES, PlaybookItem, Scope
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import SETTINGS_FIELDS, HarnessProfile
from habitat_core.harness_asks import Bench, ImplementAsk, PlanAsk
from habitat_core.harness_records import ImprovementPlan
from habitat_core.learning import AttemptRequest, AttemptResult
from habitat_core.playbook import AddItem, DeleteItem, Delta, UpdateItem, merge
from pydantic import ValidationError

from habitat_learn.core.attempts import (
    current_instructions,
    departments_of,
    playbook_lines,
    settings_lines,
    text_lines,
)
from habitat_learn.core.curator import digest_rules
from habitat_learn.core.harness import check_candidate

PLAN_SIGNATURE: Final = (
    "diagnosis: str, counts: str, learning_cases: list[str], earlier: list[str], "
    "contract: str -> plan: dict[str, Any]"
)
IMPLEMENT_SIGNATURE: Final = (
    "diagnosis: str, counts: str, plan: str, learning_cases: list[str], earlier: list[str], "
    "contract: str -> change_set: list[dict[str, Any]], summary: str"
)

# B159.93: the change set's signature when the ask holds no plan.
IMPLEMENT_LIKE_SIGNATURE: Final = (
    "diagnosis: str, counts: str, like: list[str], learning_cases: list[str], "
    "earlier: list[str], contract: str -> change_set: list[dict[str, Any]], summary: str"
)
NO_PLAN_NO_LIKE: Final = (
    "the ask holds no plan and no earlier change set to start from: a change set carries out "
    "a plan, or starts from an adopted change set of the precedents"
)

NOT_OFFERED: Final = "not offered in this run"
AIM_CHARS: Final = 600
Layer = Literal["prompt", "harness"]
# The layers by the word the agent reads for them.
LAYER_WORDS: Final[Mapping[str, str]] = {"prompt": "context", "harness": "harness"}
PROMPT_SURFACES: Final = ("resolve", "triage", "playbook")
SURFACES: Final = (*PROMPT_SURFACES, "settings")
OPERATIONS: Final = ("add", "replace", "remove")

# What six experiments' learning loops showed (the note's "What the record and the code
# show"), as the agent is told it. Three loops stand behind the last line: a lead.
FINDINGS: Final = (
    "What earlier learning loops showed. Hold to it:\n"
    "- Write a change at the level of a task type or a process, not one turn of one case. A "
    "change that patched one case's decision did not carry to cases its author had not read.\n"
    "- Contrast passed with failed cases of the class before you say what to change: name what "
    "the agent did in the passed ones that it did not do in the failed ones.\n"
    "- A procedure for a whole task type carried to unseen cases where a rule for one decision "
    "did not. That is a lead from three loops, not a finding: prefer the procedure, and say "
    "what would show it wrong.\n"
    "- A change is measured on cases you cannot read. It may name no specific of a case you "
    "read (an id, a name, an amount, a date): such a change is refused before it is played."
)

PLAN_INSTRUCTIONS: Final = (
    "You are the performance agent of an organisation whose work is done by agents. One of "
    "them fails a class of its work, described in `diagnosis`. Decide what plan fixes it, from "
    "the record and the agent's configuration, reached through your tools. You may check the "
    "diagnosis against the data and answer that it is not supported. Read `contract` first: it "
    "names your tools and what a plan must hold.\n\n" + FINDINGS
)

IMPLEMENT_INSTRUCTIONS: Final = (
    "You are the performance agent of an organisation whose work is done by agents. One of "
    "them fails a class of its work, described in `diagnosis`, and `plan` is your plan for it. "
    "Write the change set that carries the plan out, at your workshop: the tools that read "
    "the agent's configuration, ask a layer's learner for a change, and check a change set. "
    "Read `contract` first: it names your tools and the shape of a change set.\n\n" + FINDINGS
)

IMPLEMENT_LIKE_INSTRUCTIONS: Final = (
    "You are the performance agent of an organisation whose work is done by agents. One of "
    "them fails a class of its work, described in `diagnosis`. No plan was written for it: "
    "`like` holds the lines of a change set that was adopted for a like class. Start from it. "
    "Write the change set that carries the same change to this agent and this class, at your "
    "workshop: the tools that read the agent's configuration, ask a layer's learner for a "
    "change, and check a change set. Keep what the earlier change does and drop what belongs "
    "to its own cases. Read `contract` first: it names your tools and the shape of a change "
    "set.\n\n" + FINDINGS
)

_READING: Final = """\
Tools. Call every tool with keyword arguments; results are JSON values. A tool's name starts
with its server's name: `interactions_*` searches messages and tool calls and reads one case's
interactions in order, `traces_*` lists and reads full traces and runs read-only SQL over the
record's views, `metrics_*` returns measures, `memory_read` returns what earlier loops
remembered (the bank `agent`: what was tried at which class with what verdict; the bank
`precedents`: earlier diagnoses with their change sets and verdicts). You may read the cases
in `learning_cases` and any other case your tools return; the cases a change is measured on
are not yours to read, and `counts` is all you are told of them. Compute counts and
comparisons in code; use `llm_query` and `llm_query_batched` only to read many cases in bulk.
One step of your code may run 30 minutes at most; past that the run ends and returns nothing.
`workshop_configuration()` returns the agent as it is now: its instructions by module, its
playbook items, its harness settings with the bounds a change must stay within, its plugins,
its model, and its department's policy and tools."""

PLAN_CONTRACT: Final = (
    _READING
    + """

Answer. SUBMIT(plan={...}) with one object holding:
- supported: true, or false when the data does not support the diagnosis
- evidence: when not supported, what you found, with the cases that show it
- changes: when supported, the changes in order, each {"lever": ..., "change": "<one
  sentence>"}; a lever is one of model, context, harness, environment, process. In this run a
  change set can change the context (a module's instructions, the playbook) and the harness
  settings: a plan whose every change pulls another lever cannot be carried out
- predicts: the movement you predict, on which cases
- at_risk: the cases passing today that the changes put at risk
- trial_tasks, trial_plays: optional, the size of the trial you ask for
And, optional (design note 171): the smallest reversible change, and what would show it wrong:
- effect: {"low": points, "high": points}: the range of the gain you predict
- slices: [{"name": ..., "tool": ..., "drop": points}]: the work it may harm, by name, the
  tool that work needs, and the drop you expect at most
- preserves: the tests that the work at risk still passes
- untouched: what the change leaves as it is
- needs: the tools the change needs the agent to have; a tool it does not have makes the plan
  a capability request, never an experiment
- rollback: how the change is undone
- competitor: the strongest other change you considered, and why not it
- recommendation: when the fix is outside the agent (a tooling lever), what the platform
  should change; a plan may give it in place of changes
- a change may name the tools it hides ("hides": [...]); hiding a tool needs a slice about
  that tool and a test in `preserves` that names it, or the plan is refused
A plan that names no change and no recommendation, or does not say what it predicts, is
refused."""
)

IMPLEMENT_CONTRACT: Final = (
    _READING
    + f"""
The workshop's other tools:
- `workshop_optimise_instructions(aim=...)`: the context learner reads the class's learning
  visits and proposes one change to the instructions or the playbook for your aim. It answers
  {{"change": ..., "lines": [...]}} with the change in the shape below, or {{"refused": why}}.
- `workshop_tune_harness(aim=...)`: the same from the harness learner, for the settings.
- `workshop_check(change_set=[...])`: the problems of a change set, an empty list when it
  has none. Check before you SUBMIT: a change set with a problem is returned to nobody.
- `workshop_write_plugin`, `workshop_search_environment` and `workshop_screen` answer that
  they are {NOT_OFFERED}.
A learner's call takes minutes and its tokens count as yours. You may write a change
yourself, take a learner's proposal as it is, or edit it.

Answer. SUBMIT(change_set=[...], summary="...") with the summary in a few sentences and the
change set a list of changes to this one agent, at most one a surface, each one of:
- {{"surface": "resolve"}} or {{"surface": "triage"}} with "instructions": the module's
  complete new instructions, as the agent will read them
- {{"surface": "playbook", "operations": [...]}}, each operation one of
  {{"op": "add", "text": "...", "type": "strategy" | "pitfall" | "recipe", "scope":
  {{"department": "...", "process": "...", "tool": "..."}}}} (type and scope optional: a
  strategy for the agent's department), {{"op": "replace", "id": "p3", "text": "..."}},
  {{"op": "remove", "id": "p3"}}; an item's text is at most {ITEM_LIMIT} characters
- {{"surface": "settings", "settings": {{...}}}} holding the settings that change and no
  other, within the bounds `workshop_configuration()` returns
A change that changes nothing, names a module or a setting that does not exist, sets a
setting outside its bounds, or carries a specific of a case you read is refused."""
)


def diagnosis_text(ask: PlanAsk) -> str:
    """The ask's diagnosis as the agent reads it: whose it is, the class in words and as a
    query, its cause, its lever with the reason, and what would show it wrong."""
    found = ask.diagnosis
    return (
        f"Agent: {ask.agent}, of the department {ask.department}\n"
        f"Failure class: {found.failure_class}\n"
        f"The class as a query: {found.class_query}\n"
        f"Cause: {found.cause}\n"
        f"Lever: {found.lever}\n"
        f"Why this lever: {found.reason}\n"
        f"Refuted by: {found.refuted_by}"
    )


def plan_text(plan: ImprovementPlan) -> str:
    """A plan as the agent that wrote it reads it back."""
    changes = "\n".join(
        f"{number}. ({change.lever}) {change.change}"
        for number, change in enumerate(plan.changes, start=1)
    )
    return (
        f"Changes, in order:\n{changes}\n"
        f"Predicts: {plan.predicts}\n"
        f"Puts at risk: {plan.at_risk or 'nothing named'}"
    )


def plan_inputs(ask: PlanAsk) -> dict[str, Any]:
    """B159.56, B159.64: what the plan's module is given, from the ask and nothing else."""
    return {
        "diagnosis": diagnosis_text(ask),
        "counts": ask.counts.text,
        "learning_cases": list(ask.learning_cases),
        "earlier": list(ask.earlier),
        "contract": PLAN_CONTRACT,
    }


def implement_contract(refused: str) -> str:
    """B159.54: the change set's contract, and why control refused the one before it."""
    if not refused:
        return IMPLEMENT_CONTRACT
    return (
        f"{IMPLEMENT_CONTRACT}\n\nYour previous change set was refused: {refused}. Write one "
        "that this does not hold for."
    )


def implement_problem(ask: ImplementAsk) -> str | None:
    """B159.93: why an ask for a change set cannot be run at all: it holds neither a plan nor
    an earlier change set to start from."""
    return NO_PLAN_NO_LIKE if ask.plan is None and not ask.like else None


def implement_signature(ask: ImplementAsk) -> str:
    """B159.93: the change set's signature: with `like` in the plan's place when the ask
    holds no plan."""
    return IMPLEMENT_SIGNATURE if ask.plan is not None else IMPLEMENT_LIKE_SIGNATURE


def implement_instructions(ask: ImplementAsk) -> str:
    """B159.93: the change set's instructions: to start from `like` when the ask holds no
    plan."""
    return IMPLEMENT_INSTRUCTIONS if ask.plan is not None else IMPLEMENT_LIKE_INSTRUCTIONS


def implement_inputs(ask: ImplementAsk) -> dict[str, Any]:
    """B159.56, B159.65: what the change set's module is given, from the ask alone. B159.93:
    with no plan, the lines of the earlier change set in the plan's place."""
    start: dict[str, Any] = (
        {"plan": plan_text(ask.plan)} if ask.plan is not None else {"like": list(ask.like)}
    )
    return {
        "diagnosis": diagnosis_text(ask),
        "counts": ask.counts.text,
        **start,
        "learning_cases": list(ask.learning_cases),
        "earlier": list(ask.earlier),
        "contract": implement_contract(ask.refused),
    }


# --- The plan -----------------------------------------------------------------------------------


def _said(error: ValidationError) -> str:
    found: list[str] = []
    for problem in error.errors(include_url=False, include_context=False, include_input=False):
        field = ".".join(str(part) for part in problem["loc"])
        said = problem["msg"].removeprefix("Value error, ")
        found.append(f"{field}: {said}" if field else said)
    return "; ".join(found)


def plan_of(raw: object, record: str) -> ImprovementPlan | str:
    """B159.64: the agent's answer as a plan for the diagnosis `record`, or why it is refused.
    The plan answers the ask's diagnosis whatever the answer names."""
    if not isinstance(raw, Mapping):
        return "the plan is not an object"
    fields = {str(k): v for k, v in cast(Mapping[object, object], raw).items()}
    try:
        return ImprovementPlan.model_validate({**fields, "diagnoses": (record,)})
    except ValidationError as error:
        return _said(error)


def plan_refused(submitted: Mapping[str, object], record: str) -> str | None:
    """B159.130: why the record refuses a submitted plan; none when it takes it, or the
    answer holds no `plan`."""
    if "plan" not in submitted:
        return None
    found = plan_of(submitted["plan"], record)
    return found if isinstance(found, str) else None


# --- The change set -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    """A change set after its checks: one learner-shaped change a surface, in the order
    written, or the problems that refuse it. With a problem it holds no change."""

    changes: tuple[AttemptResult, ...] = ()
    problems: tuple[str, ...] = ()


def _evidence(request: AttemptRequest) -> tuple[str, ...]:
    """The bench's learning episodes: what a playbook operation cites."""
    return tuple(dict.fromkeys(r.episode_id for r in (*request.failures, *request.passes)))


def _instructions(
    change: Mapping[str, object], module: str, request: AttemptRequest
) -> AttemptResult | str:
    if request.modules and module not in request.modules:
        return f"the agent runs no module {module!r}: its modules are {', '.join(request.modules)}"
    text = change.get("instructions")
    if not isinstance(text, str) or not text.strip():
        return "`instructions` is the module's complete new text, and not empty"
    current = current_instructions(request, module)
    if text.strip() == current.strip():
        return "the instructions are unchanged"
    return AttemptResult(
        surface=cast(Any, module),
        instructions={module: text},
        lines=text_lines(f"instructions for {module}", current, text),
    )


def _cited(given: object, evidence: Sequence[str]) -> tuple[str, ...]:
    named = cast(Sequence[object], given) if isinstance(given, list | tuple) else ()
    cited = tuple(e for e in evidence if e in named)
    return cited or tuple(evidence)


def _delta(raw: object, department: str, evidence: Sequence[str]) -> Delta | str:
    """One operation as the curator's delta, or why it is none."""
    if not isinstance(raw, Mapping):
        return "an operation is an object"
    found = cast(Mapping[str, object], raw)
    op = found.get("op")
    if op not in OPERATIONS:
        return f"an operation is one of {', '.join(OPERATIONS)}, not {op!r}"
    text = found.get("text")
    if op != "remove":
        if not isinstance(text, str) or not text.strip():
            return f"{op}: `text` is the item's text, and not empty"
        if len(text) > ITEM_LIMIT:
            return (
                f"{op}: a playbook item is at most {ITEM_LIMIT} characters; this one has "
                f"{len(text)}"
            )
    if op != "add" and not isinstance(found.get("id"), str):
        return f"{op}: `id` is the item's id"
    try:
        if op == "add":
            scope = found.get("scope")
            return AddItem.model_validate(
                {
                    "type": found.get("type") or "strategy",
                    "scope": scope if scope is not None else Scope(department=department),
                    "text": text,
                    "episodes": _cited(found.get("episodes"), evidence),
                }
            )
        if op == "replace":
            return UpdateItem(
                id=str(found["id"]),
                text=str(text),
                episodes=_cited(found.get("episodes"), evidence),
            )
        return DeleteItem(id=str(found["id"]))
    except ValidationError as error:
        return f"{op}: {_said(error)}"


def _reworded(dropped: str) -> str:
    """The merge's reason for dropping an operation, in the agent's words for it."""
    for theirs, ours in (("update ", "replace "), ("delete ", "remove ")):
        if dropped.startswith(theirs):
            return ours + dropped.removeprefix(theirs)
    return dropped


def _playbook(
    change: Mapping[str, object], request: AttemptRequest, department: str
) -> AttemptResult | tuple[str, ...]:
    operations = change.get("operations")
    if not isinstance(operations, list | tuple) or not operations:
        return ("`operations` is a list of at least one operation",)
    evidence = _evidence(request)
    if not evidence:
        return ("the bench holds no learning episode for a playbook item to rest on",)
    read = [_delta(raw, department, evidence) for raw in cast(Sequence[object], operations)]
    problems = tuple(found for found in read if isinstance(found, str))
    if problems:
        return problems
    context = request.context
    merged = merge(
        context.playbook,
        [found for found in read if not isinstance(found, str)],
        evidence=frozenset(evidence),
        departments=frozenset((*departments_of(request), department)),
        rules=digest_rules(context.digests),
    )
    if merged.dropped:
        return tuple(_reworded(dropped) for dropped in merged.dropped)
    if not merged.applied:
        return ("the playbook is unchanged",)
    return AttemptResult(
        surface="playbook",
        playbook=merged.playbook,
        lines=playbook_lines(context.playbook, merged),
    )


def _settings(change: Mapping[str, object], request: AttemptRequest) -> AttemptResult | str:
    """A partial update of the settings, checked as an attempt's settings are (note 042):
    valid for the schema, inside the envelope against the start's profile, and changed."""
    given = change.get("settings")
    if not isinstance(given, Mapping) or not given:
        return "`settings` is an object holding the settings that change"
    update = {str(k): v for k, v in cast(Mapping[object, object], given).items()}
    for name in update:
        if name not in SETTINGS_FIELDS:
            return f"no setting {name!r}: the settings are {', '.join(SETTINGS_FIELDS)}"
    if "plugins" in update:
        return "a plugin is not a setting: plugins are code, and no setting changes them"
    profile = request.profile
    try:
        text = json.dumps({**profile.settings.model_dump(mode="json"), **update})
    except (TypeError, ValueError) as error:
        return f"the settings are JSON values: {error}"
    found = check_candidate(text, profile, request.envelope or HarnessEnvelope(), request.sessions)
    if not isinstance(found, HarnessProfile):
        return found.message
    if found.settings == profile.settings:
        return "the settings are unchanged"
    return AttemptResult(
        surface="settings",
        settings=found.settings,
        lines=("settings:", *settings_lines(profile.settings, found.settings)),
    )


def _layer_of(surface: str) -> Layer:
    return "harness" if surface == "settings" else "prompt"


def _change(
    raw: object, bench: Bench, department: str
) -> tuple[str, AttemptResult | tuple[str, ...]]:
    """One change's surface in words and its learner-shaped change, or its problems."""
    if not isinstance(raw, Mapping):
        return "not an object", ("a change is an object with its surface",)
    change = {str(k): v for k, v in cast(Mapping[object, object], raw).items()}
    surface = change.get("surface")
    if not isinstance(surface, str) or surface not in SURFACES:
        return str(surface), (
            f"no surface {surface!r}: a change is on one of {', '.join(SURFACES)}",
        )
    layer = _layer_of(surface)
    request = bench.attempts.get(layer)
    if request is None:
        return surface, (f"the {LAYER_WORDS[layer]} layer is {NOT_OFFERED}",)
    if surface not in request.surfaces:
        return surface, (f"the surface {surface!r} is not one this run may change",)
    if surface in MODULES:
        found = _instructions(change, surface, request)
    elif surface == "playbook":
        found = _playbook(change, request, department)
    else:
        found = _settings(change, request)
    return surface, (found,) if isinstance(found, str) else found


def checked(raw: object, bench: Bench, department: str) -> Checked:
    """B159.54, B159.65: the change set the agent wrote as learner-shaped changes, or its
    problems: its shape, a surface or a module that does not exist, a change that changes
    nothing, a setting outside the envelope, a playbook item over its length, and added lines
    that carry a specific of the class's learning cases (B158.5: whole words, case-sensitive).
    `department` is the agent's, which a new playbook item is scoped to unless it says."""
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        return Checked(problems=("a change set is a list of changes",))
    items = cast(Sequence[object], raw)
    if not items:
        return Checked(problems=("a change set holds at least one change",))
    changes: list[AttemptResult] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, item in enumerate(items, start=1):
        surface, found = _change(item, bench, department)
        where = f"change {number} ({surface})"
        if isinstance(found, tuple):
            problems.extend(f"{where}: {problem}" for problem in found)
            continue
        if surface in seen:
            problems.append(
                f"{where}: two changes on the surface {surface!r}: make them one change"
            )
            continue
        seen.add(surface)
        carried = leaked(found.lines, bench.leaks)
        if carried:
            problems.append(f"{where}: {leak_words(carried)}")
            continue
        changes.append(found)
    if problems:
        return Checked(problems=tuple(problems))
    return Checked(changes=tuple(changes))


# --- The workshop's pure parts ------------------------------------------------------------------


def _item(item: PlaybookItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "type": item.type,
        "scope": item.scope.model_dump(mode="json"),
        "text": item.text,
    }


def configuration(bench: Bench) -> dict[str, Any]:
    """B159.66: the agent as its bench holds it: its instructions by module, its playbook
    items, its harness settings with the envelope's bounds, its plugins and its model, and its
    department's policy and tools. Read from the layers' attempt requests; the harness layer's
    profile and envelope when the bench holds it, else the context layer's."""
    held = {LAYER_WORDS[layer]: list(request.surfaces) for layer, request in bench.attempts.items()}
    found: dict[str, Any] = {
        "may_change": held,
        "model": bench.model,
        "policy": bench.policy,
    }
    context_of = bench.attempts.get("prompt") or bench.attempts.get("harness")
    harness_of = bench.attempts.get("harness") or bench.attempts.get("prompt")
    if context_of is None or harness_of is None:
        return found
    modules = context_of.modules or tuple(context_of.context.instructions)
    envelope = harness_of.envelope or HarnessEnvelope()
    settings = harness_of.profile.settings
    return {
        "agent": context_of.agent,
        **found,
        "instructions": {m: current_instructions(context_of, m) for m in modules},
        "playbook": [_item(item) for item in context_of.context.playbook],
        "settings": settings.model_dump(mode="json"),
        "envelope": {
            "may_change": list(envelope.may_change),
            "may_not": list(envelope.may_not),
            "limits": envelope.limits.model_dump(mode="json"),
        },
        "plugins": sorted({*settings.plugins, *harness_of.bundle}),
        "tools": [
            {"name": tool.name, "description": tool.description} for tool in context_of.tools
        ],
    }


def learner_request(bench: Bench, layer: Layer, aim: str) -> AttemptRequest | str:
    """B159.66: the layer's attempt request for an aim of the agent's, or why the layer's
    learner is not asked. The aim is the attempt's focus and its hypothesis; the harness
    learner is asked for settings alone, and no learner for more than one change."""
    request = bench.attempts.get(layer)
    if request is None:
        return f"the {LAYER_WORDS[layer]} layer is {NOT_OFFERED}"
    if not aim.strip():
        return "give the aim of the change in a sentence or two"
    wanted = ("settings",) if layer == "harness" else PROMPT_SURFACES
    surfaces = tuple(surface for surface in request.surfaces if surface in wanted)
    if not surfaces:
        return (
            f"a change of the {LAYER_WORDS[layer]} layer's {' or '.join(wanted)} is {NOT_OFFERED}"
        )
    said = aim.strip()[:AIM_CHARS]
    return request.model_copy(
        update={
            "surfaces": surfaces,
            "focus": said,
            "hypothesis": said,
            "variants": 1,
            "coding": None,
        }
    )


def _operations(
    before: Sequence[PlaybookItem], after: Sequence[PlaybookItem]
) -> list[dict[str, Any]]:
    """A merged playbook as the operations that make it from the start's."""
    was = {item.id: item for item in before}
    kept = {item.id for item in after}
    return [
        *(
            {"op": "add", **{k: v for k, v in _item(item).items() if k != "id"}}
            for item in after
            if item.id not in was
        ),
        *(
            {"op": "replace", "id": item.id, "text": item.text}
            for item in after
            if item.id in was and was[item.id].text != item.text
        ),
        *({"op": "remove", "id": item_id} for item_id in was if item_id not in kept),
    ]


def proposal(result: AttemptResult, request: AttemptRequest) -> dict[str, Any]:
    """B159.66: a learner's attempt as the agent reads it: the change in the change set's
    shape with its lines and the learner's analysis, or why the learner proposed none."""
    if result.refused:
        return {"refused": result.refused}
    change: dict[str, Any] | None = None
    if result.instructions:
        module, text = next(iter(result.instructions.items()))
        change = {"surface": module, "instructions": text}
    elif result.playbook is not None:
        operations = _operations(request.context.playbook, result.playbook)
        change = {"surface": "playbook", "operations": operations} if operations else None
    elif result.settings is not None:
        old = request.profile.settings.model_dump(mode="json")
        new = result.settings.model_dump(mode="json")
        changed = {
            name: new[name] if name in new else getattr(result.settings, name)
            for name in sorted(old.keys() | new.keys())
            if old.get(name) != new.get(name)
        }
        change = {"surface": "settings", "settings": changed} if changed else None
    if change is None:
        return {"refused": "the learner proposed no change the change set can hold"}
    found: dict[str, Any] = {"change": change, "lines": list(result.lines)}
    if result.analysis is not None:
        found["analysis"] = {"pattern": result.analysis.pattern, "aim": result.analysis.aim}
    return found
