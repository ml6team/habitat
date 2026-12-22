"""A company's team in one conversation (design notes 133 and 143). Pure.

A team session seats its front desk first. `hand_over` is Habitat's tool, never the pack's:
it moves the seat to a colleague, it is not in the call log (so the replay and the grader
never see it), and the transcript shows the call, its result and a system turn for the next
role, which the customer simulator never reads. The bounds: a colleague the team has, never
oneself, a hand-back only with a note, and at most `MAX_HANDOVERS` in an episode. Note 143:
the colleagues serve the customer as one company, so a hand-over is not announced as a
transfer, and every seat may transfer to a person (the team's process, no role's).
"""

from collections.abc import Mapping, Sequence
from typing import Final

from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec, Value
from habitat_core.episodes import HAND_OVER, Termination
from habitat_core.triage import TRANSFER, Process

from habitat_env.core.session import Refusal, Session, end

MAX_HANDOVERS: Final = 4
# The pack's calls that verify a customer's identity (τ: by email, or by name and zip code);
# their successful result is the verified user id the next role is told.
VERIFYING_PREFIX: Final = "find_user_id"
LOOP: Final[Termination] = "handover_loop"


class TeamRole(Value):
    """What a team session needs of a role: the agent, its title and the processes it owns."""

    agent: str
    title: str
    processes: tuple[str, ...]


class TeamRequest(Value):
    """A session played by a department's team (note 133); `front` takes the conversation."""

    front: str
    roles: tuple[TeamRole, ...]

    def role(self, agent: str) -> TeamRole | None:
        return next((r for r in self.roles if r.agent == agent), None)


class Seat(Value):
    """One role's view of the session: its policy, its agent-side tools and the processes its
    triage offers (B143.6)."""

    agent: str
    title: str
    policy: str
    tools: tuple[ToolSpec, ...]
    processes: tuple[Process, ...] = ()


# B143.6: what triage offers a seat beside its own processes and the transfer.
HAND_OVER_PROCESS: Final = Process(
    label=HAND_OVER, description="Hand the conversation to a colleague who owns the request"
)
HAND_OVER_SPEC: Final = ToolSpec(
    name=HAND_OVER,
    description=(
        "Hand the conversation to the colleague who owns the request. Continue the "
        "conversation as one company: do not say you are transferring, and do not collect the "
        "change's details first; the colleague sees the whole conversation and your note."
    ),
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "the colleague's name, e.g. jun"},
            "note": {
                "type": "string",
                "description": "what the colleague needs: the request, ids, what is done",
            },
        },
        "required": ["to", "note"],
    },
    kind="read",
)


def _words(processes: Sequence[Process], owned: Sequence[str]) -> str:
    """A role's processes as clauses ("cancel a pending order, ..."), by the catalogue's
    descriptions; a process the catalogue lacks by its label."""
    found = {p.label: p.description for p in processes}
    clauses = [found.get(label, label.replace("_", " ")) for label in owned]
    return ", ".join(c[:1].lower() + c[1:] for c in clauses)


def team_section(team: TeamRequest, agent: str, processes: Sequence[Process] = ()) -> str:
    """What Habitat adds to a role's policy (B143.5): who it is, each colleague and what they
    do in words, and how to hand over: as one company, without announcing a transfer and
    without collecting the change's details first."""
    me = team.role(agent)
    assert me is not None
    lines = [
        "## Your team",
        "",
        f"You are {agent.title()}, {me.title} of this company's customer service team. You "
        "and your colleagues serve the customer as one company, in one conversation:",
        "",
        *(
            f"- {r.agent.title()} ({r.agent}), {r.title}: {_words(processes, r.processes)}."
            for r in team.roles
            if r.agent != agent
        ),
        "",
        "When the customer needs what a colleague does, call hand_over(to, note): verify the "
        "customer first if you can, and say in the note what they need. Do not collect the "
        "change's details, and do not say you are transferring: your colleague continues this "
        "conversation. Transfer to a human agent only when no one on the team can handle the "
        "request.",
    ]
    return "\n".join(lines) + "\n"


def seat_processes(processes: Sequence[Process], owned: Sequence[str]) -> tuple[Process, ...]:
    """B143.6: what a seat's triage offers: the catalogue's processes the seat owns and the
    transfer every seat holds, in the catalogue's order, then the hand-over."""
    mine = {*owned, TRANSFER}
    return (*(p for p in processes if p.label in mine), HAND_OVER_PROCESS)


def verified_user(session: Session) -> str | None:
    """The user id a successful verifying call returned in this conversation, if any."""
    found = [
        e.result.content.strip()
        for e in session.calls
        if e.call.name.startswith(VERIFYING_PREFIX) and not e.result.error
    ]
    return found[-1] if found else None


def handover_note(session: Session, giver: str, taker: str, note: str) -> str:
    user = verified_user(session)
    verified = (
        f"The customer is verified as user id {user}."
        if user
        else "The customer is not verified yet."
    )
    return (
        f"[Handover] {giver.title()} to {taker.title()}: {note.strip() or '(no note)'} {verified}"
    )


def hand_over(
    session: Session, call: ToolCall, seats: Mapping[str, Seat]
) -> tuple[Session, ToolResult] | Refusal:
    """B133.3, B133.4, B133.5: the next seat, or why not. A refusal keeps the seat; a fifth
    handover ends the episode `handover_loop`."""
    giver = session.seats[-1]
    to = str(call.arguments.get("to", "")).strip().lower()
    note = str(call.arguments.get("note", ""))
    if to not in seats:
        return Refusal(reason=f"no colleague named {to!r}: hand over to {', '.join(seats)}")
    if to == giver:
        return Refusal(reason="you already hold this conversation")
    if len(session.seats) >= 2 and session.seats[-2] == to and not note.strip():
        return Refusal(reason="handing a conversation back needs a note saying why")
    taken = seats[to]
    result = ToolResult(
        call_id=call.id,
        content=f"Handed over to {to.title()} ({taken.title}), who continues the conversation.",
    )
    handed = session.model_copy(
        update={
            "transcript": (
                *session.transcript,
                call,
                result,
                Message(role="system", content=handover_note(session, giver, to, note)),
            ),
            "seats": (*session.seats, to),
        }
    )
    if len(handed.seats) - 1 > MAX_HANDOVERS:
        return end(handed, LOOP), result
    return handed, result
