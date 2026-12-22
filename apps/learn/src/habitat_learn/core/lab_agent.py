"""The lab agent's task, its tools' arguments and the check of a proposal (design note 159 §3
and §5, "How steps 4 and 5 are built": B159.84, B159.90; design note 160 §5 and "How stage C
is built": B160.53 to B160.61). Pure.

The lab agent is asked for one move at a time, in a fresh run of a few iterations. This module
holds what the shell builds the module from (the signature, the instructions, and the contract
text, a function of the ask alone), the eighteen tools of its `lab` server with their arguments,
and the functions that check a proposal and keep what a run proposed.

- **It decides from what is in hand.** The contract holds its goals, its strategy, where the
  experiment is, the experiment run's moves so far, the records in hand and the moves control
  computed as legal now. It may read the record and the banks; it does not diagnose.
- **It makes no move.** It proposes one by calling the move's tool, and control is the only
  caller of a move. Its tools are the reading servers', `memory_read` and the eighteen of its
  `lab` server by their names: `held_by_lab` is the grant, so a tool of any other name an
  ask's servers list is never given (B159.84).
- **A proposal is checked when it is made** with the function control checks a move with
  (`move_problem`), against the loop's state the ask holds, and for `diagnose` against the
  request the diagnostic agent's ask must validate as. A refused proposal can be corrected in
  the same run; the first accepted one is the run's answer and later ones are refused.
- **A move is never repaired.** What is proposed is what the answer holds; control resolves
  its arguments and checks it again.
"""

from collections.abc import Mapping
from typing import Any, Final

from habitat_core.domain import Value
from habitat_core.harness_asks import DIAGNOSE_QUESTION, LabAsk
from habitat_core.harness_loop import ORGANISATION, move_arguments, move_problem
from habitat_core.harness_records import LAB_MOVES
from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from habitat_learn.core.diagnose import DiagnoseRequest

SIGNATURE: Final = "contract: str -> account: str"

INSTRUCTIONS: Final = (
    "You are the lab agent of an organisation whose work is done by agents. You choose the "
    "next move of a learning loop: one move, its arguments and your reason. Decide from what "
    "is in hand: `contract` holds your goals, your strategy, where the experiment is, the "
    "moves so far, the records in hand and the moves you may choose now. You may read the "
    "record and the memory banks through your tools before you choose. You do not diagnose: "
    "where and why the work fails is the diagnostic agent's question, asked with a move. You "
    "make no move yourself: you propose one by calling its tool, the proposal is checked when "
    "you make it, and an accepted proposal is made after your run ends. A refused proposal "
    "made nothing: correct it and propose again in the same run. End your run once a "
    "proposal is accepted. Read `contract` first."
)

# The servers whose every tool reads, and the one tool of `memory` that does.
READING_SERVERS: Final = ("interactions", "traces", "metrics")
MEMORY_READ: Final = "memory_read"

# The `lab` server: its name in an ask, what its tools' names start with for the agent, and
# its tools by their names at the server, a move each and `state` (design note 160 §5).
LAB: Final = "lab"
PREFIX: Final = "lab_"
STATE: Final = "state"
TOOLS: Final[tuple[str, ...]] = (*LAB_MOVES, STATE)
REASON: Final = "reason"
# The moves whose own argument is the reason they are proposed with.
_REASONED: Final = ("end_experiment_run", "stop", "adopt", "refuse", "revert", "keep")
_TEXT: Final[Mapping[str, Any]] = {"type": "string"}
_WHOLE: Final[Mapping[str, Any]] = {"type": "integer"}
_TEXTS: Final[Mapping[str, Any]] = {"type": "array", "items": {"type": "string"}}
# Each tool's arguments beside `session` and `reason`, as the properties of its input schema:
# the ones `move_problem` reads, under the names the legal moves are listed with. None is
# required: what control fills in when an argument is left out may be left out.
ARGUMENTS: Final[Mapping[str, Mapping[str, Mapping[str, Any]]]] = {
    "observe": {"agents": _TEXTS, "plays": _WHOLE},
    "diagnose": {"scope": _TEXT, "question": _TEXT},
    "review": {"record": _TEXT},
    "plan": {"diagnoses": _TEXTS},
    "implement": {"plan": _TEXT, "diagnosis": _TEXT, "like": _TEXT},
    # Design note 166 (B166.6): a change set asked at recorded decisions.
    "screen": {"change_set": _TEXT, "asks": _WHOLE, "guard": _WHOLE},
    "trial": {"change_set": _TEXT, "plays": _WHOLE},
    # Design note 166, part 4 (B166.18): the sizes of a measurement, where the lab agent decides.
    "run_loop": {"change_set": _TEXT, "tasks": _WHOLE, "replays": _WHOLE},
    # Design note 166, part 4: the lab agent's decisions. `reason` is every tool's own.
    "adopt": {"change_set": _TEXT},
    "refuse": {"change_set": _TEXT},
    "revert": {},
    "check": {},
    "keep": {},
    "continue_plan": {"plan": _TEXT, "loops": _WHOLE},
    "revise_strategy": {"text": _TEXT},
    "end_experiment_run": {},
    "stop": {},
    STATE: {},
}
PROPOSES: Final = (
    " Proposes the move: it is checked now and answered accepted or refused with why; "
    "nothing is made until your run ends."
)
DESCRIPTIONS: Final[Mapping[str, str]] = {
    "observe": "Play the named agents' learning tasks on the configuration in effect.",
    "diagnose": "Ask the diagnostic agent your question about a scope of the work.",
    "review": "Have a diagnosis or a plan reviewed by the diagnostic agent in a separate run.",
    "plan": "Ask the performance agent for a plan for one diagnosis.",
    "implement": "Ask the performance agent for a change set: for a plan, or for a diagnosis "
    "with an adopted change set to start from (`like`).",
    "screen": "Ask a changed agent for its next action at recorded decisions: the failure "
    "points of the diagnosis's learning tasks and the agent's guard points. Plays no episode "
    "and refuses nothing; legal only when the spec screens.",
    "trial": "Play a change set on its diagnosis's failed learning tasks, with and without.",
    "run_loop": "Measure a change set on held-out tasks and its pinned set. Where the spec "
    "screens it ends nothing and returns the reading with control's line, \"by the rule: "
    'would adopt" or "would not": size it with `tasks` and `replays` (more tasks played '
    "once read more than few played three times), and ask again for a larger size when the "
    "reading is close. Elsewhere it takes the gate's verdict and ends the loop.",
    "adopt": "Put a measured change set in effect and end the loop, your reason on the record "
    "beside the rule's line. Its gain is provisional until control verifies it: it passes "
    "control's test by task and a check of the processes covers it with no readable visit "
    "broken. What the rule would not adopt stays provisional for good. Legal only when the "
    "spec screens.",
    "refuse": "Record a change set as refused with your reason and end the loop with nothing "
    "adopted: when its screen shows a break you will not risk, or its reading does not carry "
    "it. Legal only when the spec screens.",
    "revert": "Withdraw the newest adoption in effect, with your reason: its gain leaves "
    "every rate, the tracker is told and the loop ends. Also your answer when control asks "
    "after a check that read a visit broken.",
    "check": "Play the check of the processes on the configuration in effect, once a loop. "
    "It reverts nothing; a check that holds covers every adoption up to it. Ask for it when "
    "a reading worries you: a pinned set that dipped, held-out tasks lost, more cases handed "
    "to a person, or a screen that broke a guard point.",
    "keep": "Your other answer when control asks after a check that read a visit broken: the "
    "adoption stays in effect, and nothing in that configuration is verified meanwhile.",
    "continue_plan": "Set this loop and the next to go on with an adopted plan.",
    "revise_strategy": "Replace your strategy, as an experiment run's first move.",
    "end_experiment_run": "End this experiment run.",
    "stop": "End the experiment.",
    STATE: "Where the loop is, the moves that are legal now with their arguments, the "
    "proposals of this run that were refused, and the one that was accepted. Changes nothing.",
}
ACCEPTED: Final = "accepted: control makes this move when your run ends"
NO_PROPOSAL: Final = "the lab agent proposed no move that was accepted"

_TOOLS: Final = """\
Tools. Call every tool with keyword arguments; results are JSON values. A tool's name starts
with its server's name: `interactions_*` searches messages and tool calls and reads one case's
interactions in order, `traces_*` lists and reads full traces and runs read-only SQL over the
record's views, `metrics_*` returns measures and what is left of the budget, `memory_read`
returns what earlier loops remembered (the bank `agent`: what was tried at which class with
what verdict; the bank `precedents`: earlier diagnoses with their change sets and verdicts;
the bank `lab_agent`, your own: each strategy, the moves it led to, what they cost and what
they gained). You have few steps: read only what the choice needs.

Your move. You hold no tool that makes a move. Each move listed above has a tool,
`lab_<move>`. Calling it proposes the move and makes nothing:
`lab_diagnose(scope="...", question="...", reason="...")`. Give the move's arguments by the
names listed above (a record by its id as given above) and `reason`, why this move now, in a
sentence or two. The tool answers {"answer": "accepted: ..."} or {"answer": "refused: <why>"}.
A refused proposal cost no move: correct it, or choose another move, and propose again in
this run. The first accepted proposal is your answer; a later one is refused. `lab_state()`
returns where the loop is, the moves legal now and what this run proposed.

Answer. Once a proposal is accepted, end your run: SUBMIT(account="...") with a sentence on
what you proposed. A run that ends with no accepted proposal chose no move."""

_ARGUMENTS: Final = TypeAdapter[dict[str, JsonValue]](dict[str, JsonValue])


def _listed(lines: tuple[str, ...], none: str) -> str:
    return "\n".join(f"- {line}" for line in lines) if lines else none


def _legal(ask: LabAsk) -> str:
    return "\n".join(
        f"- `{legal.move}`({legal.arguments})" + (f": {legal.does}" if legal.does else "")
        for legal in ask.legal
    )


def contract(ask: LabAsk) -> str:
    """B159.90: what the lab agent is asked with, from the ask and nothing else: its goals in
    their order, its strategy, where it is, the experiment run's moves so far, the records in
    hand, the moves legal now, and why the move it chose before was refused (B159.81)."""
    refused = (
        f"\n\nYour previous move was refused: {ask.refused}. Choose a move this does not hold for."
        if ask.refused
        else ""
    )
    return (
        f"Experiment {ask.experiment}, experiment run {ask.experiment_run}, learning loop "
        f"{ask.loop}.\n\n"
        f"Your goals, in this order.\n{ask.goals}\n\n"
        f"Your strategy (version {ask.strategy_version}).\n"
        f"{ask.strategy.strip() or 'None is written yet.'}\n\n"
        f"Where you are.\n{_listed(ask.position, 'Nothing is said of it.')}\n\n"
        "The moves of this experiment run so far, oldest first.\n"
        f"{_listed(ask.moves, 'None yet.')}\n\n"
        f"The records in hand.\n{_listed(ask.records, 'None yet.')}\n\n"
        f"The moves you may choose now.\n{_legal(ask)}{refused}\n\n"
        f"{_TOOLS}"
    )


def lab_inputs(ask: LabAsk) -> dict[str, Any]:
    """B159.84, B159.90: what the lab agent's module is given, from the ask alone."""
    return {"contract": contract(ask)}


def reading_tool(name: str) -> bool:
    """B159.84: whether a server's tool, as the agent's code would name it, is one that reads:
    a tool of a reading server, or `memory_read`."""
    return name == MEMORY_READ or any(name.startswith(f"{server}_") for server in READING_SERVERS)


def held_by_lab(name: str) -> bool:
    """B159.84, B160.63: whether the lab agent may be given a server's tool of this name: one
    that reads, or one of its `lab` server's eighteen by its exact name. A `lab` server's tool
    of another name, and a tool named for a move on any other server, is never given."""
    return reading_tool(name) or name in {f"{PREFIX}{tool}" for tool in TOOLS}


class Proposal(Value):
    """A move as the lab agent proposed it: its arguments as given and its reason."""

    move: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    reason: str


class Proposals(Value):
    """What one run proposed so far: the refused proposals, each "<move>: <reason>", in
    order, and the accepted one. A run has at most one accepted proposal (B160.56)."""

    refused: tuple[str, ...] = ()
    accepted: Proposal | None = None


def _takes(move: str) -> str:
    named = [*ARGUMENTS[move], REASON]
    return f"{move} takes {', '.join(named)}"


def _diagnose_problem(arguments: Mapping[str, JsonValue], ask: LabAsk) -> str | None:
    """B160.55: why the learn service would refuse the request control posts for this
    `diagnose`; none when it reads as the diagnostic agent's request, or when the ask holds
    nothing of that request. The scope and the question are the ones control posts: resolved
    as it resolves them, and its own question when none is given."""
    frame = ask.asks.get("diagnose")
    if frame is None:
        return None
    resolved = (
        move_arguments("diagnose", arguments, ask.state)
        if ask.state is not None
        else dict(arguments)
    )
    scope, question = resolved.get("scope"), resolved.get("question")
    body = {
        **frame,
        "scope": scope if isinstance(scope, str) and scope.strip() else ORGANISATION,
        "question": question if isinstance(question, str) and question else DIAGNOSE_QUESTION,
        "model": ask.model.model_dump(mode="json"),
        "second_model": ask.second_model.model_dump(mode="json"),
    }
    try:
        DiagnoseRequest.model_validate(body)
    except ValidationError as refused:
        first = refused.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        own = bool(first["loc"]) and first["loc"][0] in ("scope", "question")
        return f"the diagnostic agent's ask would be refused: {where}: {first['msg']}" + (
            ""
            if own
            else ". This is control's ask: no argument of yours changes it; choose another move"
        )
    return None


def proposal(move: str, arguments: Mapping[str, object], ask: LabAsk) -> Proposal | str:
    """B160.53 to B160.55, B160.57, B160.60: a proposed move with its arguments and its
    reason, or why it is refused. `arguments` are the tool's as it was called, `reason`
    among them. The loop's state is checked with `move_problem`, the function control checks
    the answer's move with, so the reason is control's word for word; an ask with no state is
    checked against the names of its legal moves, by the name as written."""
    if move not in LAB_MOVES:
        return f'"{move}" is not a move'
    extra = sorted(set(arguments) - set(ARGUMENTS[move]) - {REASON})
    if extra:
        return f"{_takes(move)}, not {', '.join(extra)}"
    try:
        given = _ARGUMENTS.validate_python({str(k): v for k, v in arguments.items()})
    except ValidationError:
        return f"the arguments of {move} hold JSON values only"
    reason = given.pop(REASON, None)
    if not isinstance(reason, str) or not reason.strip():
        return f"{move} was proposed with no reason: {_takes(move)}, why this move now"
    if move in _REASONED:
        given = dict[str, JsonValue]({**given, REASON: reason.strip()})
    if ask.state is not None:
        problem = move_problem(move, given, ask.state)
        if problem is not None:
            return problem
    else:
        legal = tuple(found.move for found in ask.legal)
        if move not in legal:
            return f"the move {move!r} is not one that is legal now: {', '.join(legal)}"
    if move == "diagnose":
        problem = _diagnose_problem(given, ask)
        if problem is not None:
            return problem
    return Proposal(move=move, arguments=given, reason=reason.strip())


def proposed(
    held: Proposals, move: str, arguments: Mapping[str, object], ask: LabAsk
) -> tuple[Proposals, str]:
    """One call of a move's tool: what the run proposed after it, and the tool's answer,
    "accepted: ..." or "refused: <reason>". B160.56: with a proposal accepted, every later
    one is refused and the accepted one stays."""
    if held.accepted is not None:
        found: Proposal | str = f"a move is already accepted ({held.accepted.move}): end your run"
    else:
        found = proposal(move, arguments, ask)
    if isinstance(found, str):
        refused = (*held.refused, f"{move}: {found}")
        return held.model_copy(update={"refused": refused}), f"refused: {found}"
    return held.model_copy(update={"accepted": found}), ACCEPTED


def state_of(held: Proposals, ask: LabAsk) -> dict[str, JsonValue]:
    """B160.61: what `state` answers: where the loop is, the moves legal now, and what this
    run proposed. Nothing is made within a run, so the position and the legal moves are the
    ask's throughout."""
    accepted = held.accepted
    return {
        "position": list(ask.position),
        "legal": [
            {"move": legal.move, "arguments": legal.arguments, "does": legal.does}
            for legal in ask.legal
        ],
        "refused": list(held.refused),
        "accepted": None
        if accepted is None
        else {"move": accepted.move, "arguments": accepted.arguments, "reason": accepted.reason},
    }
