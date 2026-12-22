"""Planning and recording one episode (design note 016). Pure.

`plan_episode` checks the request against the workspace before any service is called;
`episode_payloads` turns a finished episode into the events the run's log gains.
"""

from collections.abc import Mapping, Sequence

from habitat_core.domain import Check, Message, Split, Value
from habitat_core.episodes import EpisodeRecord, GradeReport, Usage
from habitat_core.events import (
    AgentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Payload,
    RunStarted,
    TaskQueued,
)
from habitat_core.floor import floor_run_started
from habitat_core.floor_types import UsageTotals
from habitat_core.problems import Problem
from habitat_core.workspace import AgentManifest, Workspace

HUMAN = "human"


class EpisodePlan(Value):
    department: str
    domain: str
    task_id: str
    agent: str
    modules: tuple[str, ...]
    role_card: str
    harness: str


def human_agent(workspace: Workspace) -> AgentManifest:
    """The person in the agent's seat: holds every badge, calls no model."""
    return AgentManifest(
        version=0,
        id=HUMAN,
        name="Human",
        role_card="A person playing the agent.",
        badges=tuple(d.id for d in workspace.org.departments),
        harness="human",
        modules=("resolve",),
    )


def plan_episode(
    workspace: Workspace, department: str, task_id: str, agent_id: str | None
) -> EpisodePlan | Problem:
    found = next((d for d in workspace.org.departments if d.id == department), None)
    if found is None:
        return Problem(code="unknown_department", message=f"no department {department!r}")
    agents = (*workspace.agents, human_agent(workspace))
    if agent_id is None:
        agent = next((a for a in workspace.agents if department in a.badges), None)
        if agent is None:
            return Problem(code="no_agent", message=f"no agent holds the {department} badge")
    else:
        agent = next((a for a in agents if a.id == agent_id), None)
        if agent is None:
            return Problem(code="unknown_agent", message=f"no agent {agent_id!r}")
    if department not in agent.badges:
        return Problem(
            code="badge_denied", message=f"agent {agent.id!r} has no badge for {department}"
        )
    return EpisodePlan(
        department=department,
        domain=found.domain,
        task_id=task_id,
        agent=agent.id,
        modules=agent.modules,
        role_card=agent.role_card,
        harness=agent.harness,
    )


def run_started(workspace: Workspace, run_id: str, profile: str, seed: int) -> RunStarted:
    """The workspace run's first event: the floor, and the person who may take a seat."""
    human = human_agent(workspace)
    return floor_run_started(
        workspace,
        run_id,
        profile,
        seed,
        (AgentRef(id=human.id, name=human.name, badges=human.badges),),
    )


def opening_payloads(
    plan: EpisodePlan,
    split: Split,
    seed: int,
    context: str | None = None,
    environment: str | None = None,
    harness: str | None = None,
    round_id: str | None = None,
    *,
    episode_id: str | None = None,
    profile: str | None = None,
    model_option: str | None = None,
    model_options: Mapping[str, str] | None = None,
    customer_member: str | None = None,
    journey: str | None = None,
    session: str | None = None,
) -> tuple[Payload, ...]:
    """`journey`: the journey the episode belongs to (note 111); `session` the env session it
    plays in, which the page reads its turns from while it runs (note 128 §3).
    `round_id` names the learning round whose job API runs the episode (note 073);
    `episode_id` is drawn before the episode starts, so episodes of one task can run at once
    (note 069); `profile` marks which models it ran on (note 071), and `model_option` the
    profile's model option its agent's modules ran on, if any (note 099), and `model_options`
    an option per module (note 106), `customer_member` the simulator pool's member the
    customer ran on (note 122 §2). An episode recorded before note 121 may name an owned
    model route in `model`; none is recorded since."""
    return (
        TaskQueued(department=plan.department, task_id=plan.task_id),
        EpisodeStarted(
            agent=plan.agent,
            department=plan.department,
            task_id=plan.task_id,
            split=split,
            seed=seed,
            context=context,
            environment=environment,
            harness=harness,
            round=round_id,
            episode_id=episode_id,
            profile=profile,
            model_option=model_option,
            model_options=dict(model_options or {}),
            customer_member=customer_member,
            journey=journey,
            session=session,
        ),
    )


def agent_tokens(usage: Sequence[Usage]) -> dict[str, int]:
    """Design note 135: each agent's tokens from its `agent.<id>.<module>` roles."""
    found: dict[str, int] = {}
    for u in usage:
        parts = u.role.split(".")
        if len(parts) >= 3 and parts[0] == "agent":
            total = u.input_tokens + u.output_tokens
            found[parts[1]] = found.get(parts[1], 0) + total
    return found


def closing_payloads(
    plan: EpisodePlan,
    *,
    episode_id: str,
    report: GradeReport,
    termination: str,
    governed: bool,
    trajectory: str,
    wrote: bool | None = None,
    handed_off: bool | None = None,
    usage: tuple[Usage, ...] = (),
    seconds: float | None = None,
    record: EpisodeRecord | None = None,
) -> tuple[EpisodeGraded, EpisodeCompleted]:
    """`wrote` is recorded for episodes on a variant (design note 028). Since v1 (notes 059 to
    062) every episode records whether it handed off, its id, the tokens its agent used
    (input, cached input and output) and, when measured, its seconds; the grade carries
    whether the task's gold hands off, which only the grader knows. Given the `record`, the
    completion counts its turns and the agent's tool calls (note 055, B055.27)."""
    gated: tuple[Check, ...] = report.verdict.checks if report.verdict else ()
    basis = report.verdict.basis if report.verdict else report.basis
    totals = (
        UsageTotals(
            calls=sum(u.calls for u in usage),
            input_tokens=sum(u.input_tokens for u in usage),
            cached_input_tokens=sum(u.cached_input_tokens for u in usage),
            output_tokens=sum(u.output_tokens for u in usage),
        )
        if usage
        else None
    )
    return (
        EpisodeGraded(
            episode_id=episode_id,
            agent=plan.agent,
            department=plan.department,
            task_id=plan.task_id,
            outcome=report.outcome,
            basis=basis,
            checks=gated,
            reported=report.reported,
            termination=termination,
            governed=governed,
            trajectory=trajectory,
            handoff_warranted=report.handoff_warranted,
        ),
        EpisodeCompleted(
            agent=plan.agent,
            department=plan.department,
            task_id=plan.task_id,
            passed=report.outcome == "pass",
            reward_basis=basis or ("DB",),
            wrote=wrote,
            handed_off=handed_off,
            usage=totals,
            episode_id=episode_id,
            seconds=seconds,
            turns=turns_of(record) if record is not None else None,
            tool_calls=agent_calls(record) if record is not None else None,
            seats=record.seats if record is not None else (),
            agent_tokens=agent_tokens(usage) if record is not None and record.seats else {},
        ),
    )


def turns_of(record: EpisodeRecord) -> int:
    """The messages the agent and the customer exchanged (B055.27)."""
    return sum(1 for t in record.transcript if isinstance(t, Message) and t.role != "system")


def agent_calls(record: EpisodeRecord) -> int:
    """The agent's tool calls, the customer's own (a phone's) not among them (B055.27)."""
    return sum(1 for entry in record.calls if entry.call.side == "agent")
