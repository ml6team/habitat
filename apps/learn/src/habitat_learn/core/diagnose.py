"""The diagnostic agent's task and the checks on its answer (design note 159 §3, B159.35). Pure.

The agent runs as a recursive language model: its main model writes Python, an interpreter
runs it, the code calls the tools the agent was given and a second model for reading in bulk,
and it submits a list of diagnoses. This module holds what the shell builds that module from
(the signature, the instructions, the contract text, the caps), the request and the result,
and the function that turns the submitted answer into diagnoses and refusals. A diagnosis is
`habitat_core.dataset.Diagnosis`; its own validation is the check, so nothing is checked twice.
"""

import re
from collections.abc import Mapping, Sequence
from typing import cast

from habitat_core.dataset import Diagnosis
from habitat_core.domain import ModelEndpoint, Value
from habitat_core.episodes import Usage
from pydantic import Field, ValidationError

# The module's signature, in DSPy's text form. The answer is a list of plain objects and not
# of `Diagnosis`, so that one item failing a check does not refuse the items beside it.
SIGNATURE = "scope: str, question: str, contract: str -> diagnoses: list[dict[str, Any]]"

INSTRUCTIONS = (
    "You are the diagnostic agent of an organisation whose work is done by agents. Answer "
    "where and why the work in `scope` fails and what the biggest lever is, from the record "
    "alone, reached through your tools. Read `contract` first: it names what a diagnosis "
    "must hold."
)

# One step's code, with the tool calls it makes, may run this long. Past it the worker is
# killed and the diagnosis ends with nothing returned, so the agent is told (first live run:
# a step that asked a slow second model several times ran past ten minutes).
STEP_SECONDS = 1800.0

# What a step is asked for beside its code (B159.122): one line, under this field's name. The
# module's own field asked the model to think step by step, which the lab runner's provider
# refused in some asks as a request for the model's reasoning.
STEP_NOTE = "note"
STEP_NOTE_ASK = "One short line on what this step's code does."

# Design note 164 (B164.4): what a cut-off answer of the second model starts with, and what
# every agent is told about it.
CUT_OFF_TOLD = (
    "An answer of `llm_query` or `llm_query_batched` whose first line starts with "
    '"[cut off at" ended at the second model\'s output limit and is incomplete: ask a '
    "shorter question, or for a shorter answer, and do not read the text as whole."
)


def cut_off_line(cap: int | None) -> str:
    """The first line of an answer that ended at the output cap of `cap` tokens."""
    return f"[cut off at {cap:,} tokens]" if cap else "[cut off at the model's limit]"


# Design note 159 (B159.126): what a step's code is shown in place of a SUBMIT the record
# would refuse. It starts as an interpreter's error does, so the module shows it as one.
RETURNED_HEAD = "[Error] The record refuses this answer"


def returned_answer(said: str) -> str:
    """B159.126: the step's error for the first SUBMIT the record would refuse: the record's
    words, and that the next SUBMIT is the answer."""
    return (
        f"{RETURNED_HEAD}: {said}. Nothing was submitted. Correct what is named, keep the "
        "rest as it is, and SUBMIT the whole answer again. This is said once: what the next "
        "SUBMIT holds is the answer."
    )


LEVERS = ("model", "context", "harness", "environment", "process", "tooling")

# What the agent is told about its tools and its answer. The tools' own names and arguments
# are listed by the module beside this text.
CONTRACT = """\
Tools. Call every tool with keyword arguments; results are JSON values. A tool's name starts
with its server's name: `interactions_*` searches messages and tool calls and reads one
case's interactions in order, `traces_*` lists and reads full traces and runs read-only SQL
over the record's views, `metrics_*` returns measures and what is left of the budget. Every
result carries its trace id. Compute counts and comparisons of passed against failed cases in
code; use `llm_query` and `llm_query_batched` only to read many cases in bulk.
One step of your code may run 30 minutes at most; past that the diagnosis ends and returns
nothing. The second model is slow: ask it few, short questions a step, and SUBMIT what you
have established before a long step.

Answer. SUBMIT(diagnoses=[...]) with one object per failure class, each holding:
- scope: the organisation, a process, a department or an agent (the given scope when omitted)
- department, agent: optional, when the class belongs to one
- failure_class: the class in the organisation's words, with no case's specifics
- class_query: the class as one SELECT that returns the column case_id, written against the
  views' names with no schema (cases, steps), and writing nothing
- cases: the ids of the cases you read to reach the cause, failed and passed; at least one
- cause: why these cases fail, at the level of a task or a process
- lever: one of model, context, harness, environment, process, tooling (the agent lacks a
  tool or a tool is wrong: a recommendation for the platform, never a change of the agent)
- reason: why this lever and not another
- covers: how many cases the class covers
- refuted_by: what would show this diagnosis wrong
And, optional (design note 171):
- symptom: {"kind": ..., "every": true|false}: the located kind of the failure (wrong_write,
  tool_error, transfer, missing_write, communication, decisive_write, misroute), and whether
  you claim that every case of that kind is a mistake. Control counts the passing cases that
  show the kind against the claim: "every transfer" is refuted by one required escalation
  that succeeded.
- alternative: the strongest other explanation of the same cases
- test: the check that tells your cause from that alternative
- divergence: {"case": ..., "actor": ..., "version": ..., "action": n}: the first action
  where the failed case departs from a passing one
A diagnosis that misses one of the required fields is refused; the others stand."""


class DiagnoseCaps(Value):
    """The caps on one diagnosis (design note 159 §3): the module's iterations, its calls to
    the second model, the characters of an interpreter's output the main model is shown, and
    the input and output tokens of both models together (B159.42)."""

    iterations: int = Field(default=20, ge=1)
    second_model_calls: int = Field(default=50, ge=0)
    output_chars: int = Field(default=10_000, ge=1)
    tokens: int = Field(default=2_000_000, ge=1)


class ToolServer(Value):
    """One MCP server the agent's tools come from, over streamable HTTP. Its name prefixes
    its tools' names; `key` is the agent's key at the gateway, when the server is behind it."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    url: str = Field(min_length=1)
    key: str | None = Field(default=None, repr=False)
    # What the agent is given of it (B159.57); empty: every tool the server lists.
    tools: tuple[str, ...] = ()
    # Design note 160: the server's target at the gateway, where it differs from its name.
    prefix: str = Field(default="", pattern=r"^([a-z][a-z0-9-]*)?$")


def served_tool(server: str, prefix: str, behind_gateway: bool, listed: str) -> str | None:
    """A listed tool's own name when it is this server's (B160.12). A server at its own
    address lists its tools bare, and each is its own. The gateway lists every target the
    caller's key is granted, each tool as `<target>_<tool>`: the server's are those of its
    target, which is `prefix`, or the server's name when it names none; none for the rest."""
    if not behind_gateway:
        return listed
    target = f"{prefix or server}_"
    return listed.removeprefix(target) if listed.startswith(target) else None


class DiagnoseRequest(Value):
    scope: str = Field(min_length=1)
    question: str = Field(min_length=1)
    # The experiment's lab runner model (note 142), and the second model for reading in bulk,
    # a route of its own so that it can be served locally.
    model: ModelEndpoint
    second_model: ModelEndpoint
    servers: tuple[ToolServer, ...] = ()
    caps: DiagnoseCaps = DiagnoseCaps()
    # The lab agent's strategy for the diagnostic agent (B159.97), added to its instructions.
    strategy: str = ""


class Refused(Value):
    """One item of the agent's answer that is not a diagnosis, and why. `item` counts from 1
    in the answer's order; 0 is the answer as a whole."""

    item: int = Field(ge=0)
    failure_class: str | None = None
    reason: str


class DiagnoseResult(Value):
    diagnoses: tuple[Diagnosis, ...] = ()
    refused: tuple[Refused, ...] = ()
    # The steps the main model took, and the calls the second model answered.
    iterations: int = Field(default=0, ge=0)
    second_model_calls: int = Field(default=0, ge=0)
    # Design note 164: the seconds from the second model's first ask sent to its last
    # answered, and how many of its answers ended at the output cap.
    second_model_seconds: float = Field(default=0.0, ge=0)
    second_model_cut_off: int = Field(default=0, ge=0)
    usage: tuple[Usage, ...] = ()
    # The entries of the module's trajectory: one per step whose code ran or was refused.
    trajectory: int = Field(default=0, ge=0)
    # Why the agent returned nothing, when it failed; none otherwise.
    error: str | None = None


def tool_name(server: str, tool: str) -> str:
    """A server's tool as the agent's code names it: `interactions_search`. The interpreter
    takes Python identifiers only."""
    return re.sub(r"\W", "_", f"{server}_{tool}")


def _reason(error: ValidationError) -> str:
    """Every failed check of one item, as `field: what is wrong`."""
    found: list[str] = []
    for problem in error.errors(include_url=False, include_context=False, include_input=False):
        field = ".".join(str(part) for part in problem["loc"]) or "diagnosis"
        said = problem["msg"].removeprefix("Value error, ")
        if field == "lever":
            said = f"not one of {', '.join(LEVERS)}"
        elif field == "cases" and problem["type"] in ("too_short", "missing"):
            said = "a diagnosis names at least one case it read"
        found.append(f"{field}: {said}")
    return "; ".join(found)


def diagnoses_of(raw: object, scope: str) -> tuple[tuple[Diagnosis, ...], tuple[Refused, ...]]:
    """B159.35: the agent's answer as diagnoses, and the items refused with their reasons. An
    item with no scope takes the request's. A refused item never refuses another."""
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        return (), (Refused(item=0, reason="the answer is not a list of diagnoses"),)
    kept: list[Diagnosis] = []
    refused: list[Refused] = []
    for number, item in enumerate(cast(Sequence[object], raw), start=1):
        if not isinstance(item, Mapping):
            refused.append(Refused(item=number, reason="the item is not an object"))
            continue
        fields = {
            "scope": scope,
            **{str(k): v for k, v in cast(Mapping[object, object], item).items()},
        }
        try:
            kept.append(Diagnosis.model_validate(fields))
        except ValidationError as error:
            named = fields.get("failure_class")
            refused.append(
                Refused(
                    item=number,
                    failure_class=named if isinstance(named, str) and named else None,
                    reason=_reason(error),
                )
            )
    return tuple(kept), tuple(refused)


_FENCE = re.compile(r"```[A-Za-z]*[ \t]*\n(.*?)```", re.DOTALL)


# A step's code written the way an agent harness writes a tool call: an invocation that holds
# a `code` parameter, whatever the tool is called.
_INVOKED = re.compile(
    r"<invoke\b[^>]*>\s*<parameter\s+name=\"code\"\s*>\n?(.*?)</parameter>\s*</invoke>",
    re.DOTALL,
)
# What may stand between the prose and the first invocation: the block's opening tag.
_OPENING = re.compile(r"<(?:antml:)?function_calls>\s*$")


_SHOWN = re.compile(r"^(=== Step \d+ ===\n)Reasoning: ", re.MULTILINE)


def history_as_asked(text: str) -> str:
    """An ask's text with the earlier steps' lines under "Note:" (B159.123): the module's
    history writes each one as "Reasoning: ..." under its step's heading."""
    return _SHOWN.sub(r"\1Note: ", text)


def step_of_reply(text: str) -> tuple[str, str] | None:
    """A step's reasoning and code from a reply written as prose and fenced code, which a
    model served through an agent harness gives where the adapter's field markers were asked
    for: the code is the last fenced block's content, the reasoning the prose before it.
    B159.120: a reply that invokes the interpreter with a `code` parameter is read first: the
    code is the first invocation's, the reasoning the prose before it, and later invocations
    are left out (they were written before the first one's output was seen). None when the
    reply holds neither."""
    invoked = _INVOKED.search(text)
    if invoked is not None and invoked.group(1).strip():
        prose = _OPENING.sub("", text[: invoked.start()].rstrip())
        return prose.strip(), invoked.group(1).strip()
    found = list(_FENCE.finditer(text))
    if not found or not found[-1].group(1).strip():
        return None
    return text[: found[-1].start()].strip(), found[-1].group(1).strip()


def diagnoses_refused(submitted: Mapping[str, object], scope: str) -> str | None:
    """B159.126, B159.129: the record's words for the items of a submitted answer it refuses,
    each named by its number; none when it takes every item, or the answer holds no
    `diagnoses` (the module says that itself)."""
    if "diagnoses" not in submitted:
        return None
    _, refused = diagnoses_of(submitted["diagnoses"], scope)
    if not refused:
        return None
    return "; ".join(f"item {r.item}: {r.reason}" if r.item else r.reason for r in refused)
