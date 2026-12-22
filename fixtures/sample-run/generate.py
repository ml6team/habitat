# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core", "habitat-sdk"]
#
# [tool.uv]
# exclude-newer = "2026-09-30T00:00:00Z"
#
# [tool.uv.sources]
# habitat-core = { path = "../../packages/habitat-core", editable = true }
# habitat-sdk = { path = "../../packages/habitat-sdk", editable = true }
# ///
"""Generate the synthetic sample run: two working days on the reference office floor, and a
night in which every layer learns (design notes 031, 036 and 057).

Day one: the town engine runs the reference workspace's floor with the synthetic executor
(the dispatcher regime, demand shocks that move from retail to airline, banking and
telecom). The night: the values the real code paths record, in the order they record them:
seeds on every agent's context and harness and on the owned agent's model route; a context
round for Ava that a person promotes after paired validation and sealed evidence; a planted
candidate for Cleo that the gate rejects; a harness round for Ava a person approves; a model
round for Ava (triage decisions, a trained adapter, a held gate a person approves); a harness
candidate for Ben that waits for a person; an environment search for retail that a person
adopts; and a promotion for Dev that a person rolls back. Day two: the floor again, with the
bundles the night produced.

Every verdict, token count and decision is a seeded draw or a fixed fiction: this log
exercises replay and the frontend and every screen labels it a sample, not a graded run. The
model round was recorded before note 121 removed owned model training; it stays as history.

    uv run --script fixtures/sample-run/generate.py
"""

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habitat_core.allocation import rule_plan
from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.context import AgentContext, context_content, context_id
from habitat_core.demand import FloorSettings, Shock
from habitat_core.diff import StateChange
from habitat_core.domain import Check, Message, TaskRef, ToolCall, ToolResult, Verdict
from habitat_core.draws import uniform
from habitat_core.environment import EnvVariant, variant_content, variant_id
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    Usage,
    append_call,
    archive_digest,
    archive_json,
)
from habitat_core.events import (
    SEED_REASON,
    Actor,
    AdapterTrained,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    GateDecided,
    Layer,
    Log,
    Payload,
    RolledBack,
    SealedMeasured,
    TaskQueued,
    TaskScore,
    TriageDecided,
    append,
)
from habitat_core.floor import (
    Emit,
    Planned,
    PlanRequest,
    Request,
    Resolved,
    Run,
    carried_over,
    drive,
    floor_run_started,
    floor_tasks,
    next_morning,
    open_day,
    recorded,
    synthetic_outcome,
    workspace_agents,
    workspace_layout,
)
from habitat_core.floor_types import AgentBundle, PlanReply, UsageTotals
from habitat_core.gate import ArmSummary, DepartmentSummary, PairedSummary, Reason, SealedEvidence
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_content, profile_id
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.splits import SplitLock
from habitat_core.workspace import Workspace
from habitat_core.world import World
from habitat_sdk.workspace import load_workspace

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[1] / "examples" / "commerce-demo"
SEED = 7
RUN = "sample-run"
T0 = datetime(2026, 10, 7, 9, 0, tzinfo=UTC)
NIGHT = T0 + timedelta(hours=11)
DAY_TWO = T0 + timedelta(days=1)
PASS_RATE = {"retail": 0.7, "telecom": 0.55, "airline": 0.65, "banking_knowledge": 0.6}
# Day two: retail runs on Ava's new context and harness and on the adopted curriculum.
PASS_RATE_TWO = {**PASS_RATE, "retail": 0.8}
# Demand shocks that move through the floor, so agents with two badges roam to help.
SHOCKS = (
    Shock(department="retail", start="10:00", minutes=60, multiplier=5),
    Shock(department="airline", start="11:30", minutes=60, multiplier=5),
    Shock(department="banking_knowledge", start="13:00", minutes=60, multiplier=5),
    Shock(department="telecom", start="14:30", minutes=60, multiplier=5),
)
ENGINE = Actor(kind="system", id="sample-generator")
GRADER = Actor(kind="grader", id="sample-generator")
GATE = Actor(kind="system", id="gate")
PERSON = Actor(kind="human", id="operator")
GEPA = Actor(kind="learner", id="gepa")
TUNER = Actor(kind="learner", id="optimize_anything")
TRAINER = Actor(kind="learner", id="sft")
SEARCH = Actor(kind="learner", id="abmcts")
RENTED = "gemma4:e2b-16k"
GREETING = "Hi! How can I help you today?"
OPENING = "Hi, I'd like to exchange the keyboard from order #W2378156 for the linear one."


# --- The floor ---------------------------------------------------------------------------


def tokens(agent: str, case: str, day: int) -> UsageTotals:
    """A seeded token count per case; Ava's day-two harness retries less, so it costs less."""
    total = 4000 + int(uniform(SEED, "tokens", case) * 5000)
    if agent == "ava" and day == 2:
        total = int(total * 0.65)
    output = total // 8
    return UsageTotals(
        calls=6, input_tokens=total - output, output_tokens=output,
        cached_input_tokens=(total - output) // 3,
    )  # fmt: skip


def answer_for(day: int, rates: dict[str, float]) -> Callable[[World, Request], Resolved | Planned]:
    def answer(_: World, request: Request) -> Resolved | Planned:
        match request:
            case Run(case=case, department=department, agent=agent):
                outcome = synthetic_outcome(SEED, case, department, rates)
                usage = tokens(agent, case, day)
                return Resolved(case=case, outcome=outcome.model_copy(update={"usage": usage}))
            case PlanRequest(agent=agent, trigger=trigger, view=view):
                return Planned(
                    agent=agent,
                    trigger=trigger,
                    reply=PlanReply(blocks=rule_plan(view), planner="rule"),
                )

    return answer


def run_day(
    log: Log,
    workspace: Workspace,
    lock: SplitLock,
    day: int,
    bundles: dict[str, AgentBundle],
    start: datetime,
) -> Log:
    departments = tuple(d.id for d in workspace.org.departments)
    settings = (workspace.floor or FloorSettings()).model_copy(update={"shocks": SHOCKS})
    record_, memories = carried_over(log)
    clocks = [e.payload.minute for e in log if e.payload.type == "ClockAdvanced"]
    opened = open_day(
        seed=SEED,
        regime="dispatcher",
        executor="synthetic",
        settings=settings,
        layout=workspace_layout(workspace),
        departments=departments,
        tasks=floor_tasks(lock, departments),
        agents=workspace_agents(workspace, bundles),
        day=day,
        clock=next_morning(clocks[-1]) if day > 1 and clocks else 0,
        record=record_,
        memories=memories,
    )
    sink: list[Emit] = []
    answer = answer_for(day, PASS_RATE if day == 1 else PASS_RATE_TWO)

    def recording(world: World, request: Request) -> Resolved | Planned:
        """Record each input before the events it causes, so the sample can be verified
        and resumed by replay like any town run (design note 036)."""
        given = answer(world, request)
        sink.append(Emit(recorded(given, world.clock)))
        return given

    drive(opened, recording, sink.append)
    for index, emit in enumerate(sink):
        actor = GRADER if emit.actor == "grader" else ENGINE
        log = append(
            log, run=RUN, at=start + timedelta(seconds=index), actor=actor, payload=emit.payload
        )
    return log


# --- The night: every layer learns ---------------------------------------------------------


class Night:
    """Appends the night's events at night-time, minute by minute, and keeps what the views
    open: archives, artefact contents and the bundles day two starts with."""

    def __init__(self, log: Log) -> None:
        self.log = log
        self.at = NIGHT
        self.archives: list[EpisodeArchive] = []
        self.artefacts: dict[str, tuple[str, str]] = {}

    def add(self, payload: Payload, actor: Actor = ENGINE, minutes: float = 1) -> int:
        self.at += timedelta(minutes=minutes)
        self.log = append(self.log, run=RUN, at=self.at, actor=actor, payload=payload)
        return self.log[-1].seq

    def register(
        self, artefact: str, kind: str, content: str, parents: tuple[str, ...] = ()
    ) -> None:
        self.artefacts[artefact] = (kind, content)
        self.add(ArtefactRegistered(artefact_id=artefact, kind=kind, level=0, parents=parents))

    def seed(self, agent: str, layer: Layer, artefact: str) -> None:
        self.add(
            ArtefactPromoted(
                agent=agent, layer=layer, artefact=artefact, previous=None, gate=None,
                reason=SEED_REASON,
            )
        )  # fmt: skip


def arm(rate: float, episodes: int, tokens_: float = 5200) -> ArmSummary:
    return ArmSummary(rate=rate, handoff_rate=0.1, tokens=tokens_, episodes=episodes, alarms=0)


def paired(candidate: float, incumbent: float, n: int, repeats: int = 1) -> PairedSummary:
    diff = candidate - incumbent
    half = 0.12 if n < 10 else 0.06
    return PairedSummary(
        n=n, repeats=repeats, confidence=0.95, candidate=arm(candidate, n * repeats),
        incumbent=arm(incumbent, n * repeats), diff=diff, low=max(-1, diff - half),
        high=min(1, diff + half), excluded=0,
    )  # fmt: skip


def sealed(candidate: float, incumbent: float, department: str = "retail") -> SealedEvidence:
    return SealedEvidence(
        pooled=paired(candidate, incumbent, 40, repeats=3),
        departments=(
            DepartmentSummary(
                department=department, n=40, candidate=candidate, incumbent=incumbent
            ),
        ),
    )


def state(status: str) -> str:
    return "sha256:" + sha256_hex(f"order #W2378156 {status}")


def episode(
    night: Night, agent: str, task: str, passed: bool, context: str, tokens_: int, episode_id: str
) -> None:
    """A graded validation episode with its archive: the keyboard exchange, fictional."""
    lookup_id = "#W2378156" if passed else "W2378156"
    found = "delivered" if passed else "Error: order not found"
    calls = append_call(
        (),
        ToolCall(id="c1", name="get_order_details", arguments={"order_id": lookup_id}),
        ToolResult(call_id="c1", content=found, error=not passed),
        state("delivered"),
        state("delivered"),
    )
    transcript: list[Message | ToolCall | ToolResult] = [
        Message(role="agent", content=GREETING),
        Message(role="customer", content=OPENING),
        calls[0].call,
        calls[0].result,
    ]
    final = state("delivered")
    if passed:
        calls = append_call(
            calls,
            ToolCall(
                id="c2", name="exchange_delivered_order_items",
                arguments={"order_id": "#W2378156", "item_ids": ["it-301"],
                           "new_item_ids": ["it-302"]},
            ),
            ToolResult(call_id="c2", content="exchange requested"),
            state("delivered"),
            state("exchange requested"),
        )  # fmt: skip
        transcript += [
            Message(role="agent", content="Shall I request the exchange at the same price?"),
            Message(role="customer", content="Yes, please."),
            calls[1].call,
            calls[1].result,
            Message(role="agent", content="Done: the exchange is requested."),
        ]
        final = state("exchange requested")
    else:
        transcript.append(
            Message(role="agent", content="I could not find that order; a colleague will help.")
        )
    gold = state("exchange requested")
    diff = () if passed else (StateChange(path="/orders/#W2378156/status", before="delivered",
                                           after="exchange requested"),)  # fmt: skip
    record = EpisodeRecord(
        session_id=f"session-{episode_id}",
        task=TaskRef(id=task, department="retail", split="validation"),
        pack="tau", domain="retail", seed=0, counterpart="simulator",
        customer_model="customer.retail", transcript=tuple(transcript), calls=calls,
        initial=state("delivered"), final=final,
        termination="customer_stop" if passed else "customer_transfer",
    )  # fmt: skip
    grade = GradeReport(
        outcome="pass" if passed else "fail", basis=("DB",),
        verdict=Verdict(passed=passed, basis=("DB",),
                        checks=(Check(name="DB", passed=passed,
                                      detail="" if passed else "differs from gold"),)),
        initial=state("delivered"), replayed=final, gold=gold, reported_final=final, diff=diff,
    )  # fmt: skip
    summary = EpisodeSummary(
        agent=agent, harness="habitat.dspy_react", steps=len(transcript) // 2,
        tool_calls=len(calls), termination=record.termination,
        usage=(Usage(role=f"agent.{agent}.resolve", calls=4, input_tokens=tokens_ - tokens_ // 8,
                     output_tokens=tokens_ // 8, cached_input_tokens=tokens_ // 4),),
    )  # fmt: skip
    archive = EpisodeArchive(
        episode_id=episode_id, agent=agent, governed=False, record=record, grade=grade,
        summary=summary,
    )  # fmt: skip
    night.archives.append(archive)
    night.add(TaskQueued(department="retail", task_id=task))
    night.add(
        EpisodeStarted(
            agent=agent,
            department="retail",
            task_id=task,
            split="validation",
            seed=0,
            context=context,
        )
    )
    night.add(
        EpisodeGraded(
            episode_id=episode_id, agent=agent, department="retail", task_id=task,
            outcome=grade.outcome, basis=("DB",),
            checks=grade.verdict.checks if grade.verdict else (),
            reported=(), termination=record.termination, governed=False,
            trajectory=archive_digest(archive),
        ),
        GRADER,
        minutes=4,
    )  # fmt: skip
    night.add(
        EpisodeCompleted(
            agent=agent, department="retail", task_id=task, passed=passed, reward_basis=("DB",)
        )
    )


def evaluated(
    night: Night, agent: str, layer: Layer, candidate: str, verified: float, round_id: str,
    actor: Actor,
) -> None:  # fmt: skip
    scores = tuple(
        TaskScore(department="retail", task_id=t, proxy=verified, verified=verified, episodes=2)
        for t in ("7", "8", "16")
    )
    night.add(
        CandidateEvaluated(
            agent=agent, layer=layer, candidate=candidate, split="validation", tasks=scores,
            proxy=verified, verified=verified, episodes=6, round=round_id,
        ),
        actor,
        minutes=8,
    )  # fmt: skip


def decide(
    night: Night, agent: str, layer: Layer, candidate: str, incumbent: str, outcome: str,
    gain: float, *, mode: str = "supervised", with_sealed: bool = True,
) -> int:  # fmt: skip
    verdict = "pass" if gain > 0 else "reject"
    reasons = (
        Reason(rule="validation", verdict=verdict, text=f"validation: {gain:+.3f} on 3 tasks"),
        Reason(rule="sealed", verdict=verdict if outcome != "hold" else "hold",
               text=f"sealed: {gain:+.3f} over 40 tasks, 3 repeats"),
    )  # fmt: skip
    return night.add(
        GateDecided(
            agent=agent, layer=layer, candidate=candidate, incumbent=incumbent,
            outcome=outcome, mode=mode,  # type: ignore[arg-type]
            reasons=reasons, validation=paired(0.5 + gain, 0.5, 3),
            sealed=sealed(0.45 + gain, 0.45) if with_sealed else None,
        ),
        GATE,
        minutes=20,
    )  # fmt: skip


def promote(
    night: Night, agent: str, layer: Layer, artefact: str, previous: str, gate: int
) -> None:
    night.add(
        ArtefactPromoted(agent=agent, layer=layer, artefact=artefact, previous=previous,
                         gate=gate, reason="approved by a person"),
        PERSON,
        minutes=15,
    )  # fmt: skip


def night_of(log: Log, workspace: Workspace) -> tuple[Night, dict[str, AgentBundle]]:
    night = Night(log)
    contexts: dict[str, AgentContext] = {}
    profiles: dict[str, HarnessProfile] = {}
    for agent in workspace.agents:
        if not agent.badges:
            continue
        contexts[agent.id] = AgentContext(
            agent=agent.id, harness=agent.harness,
            instructions=dict.fromkeys(
                agent.modules, "Follow the policy exactly; confirm before every write."
            ),
        )  # fmt: skip
        profiles[agent.id] = HarnessProfile(agent=agent.id, harness=agent.harness)
    # Seeds: every agent's context and harness; the owned agent's rented route (D2).
    for agent_id, context in contexts.items():
        night.register(context_id(context), "context", context_content(context))
        night.seed(agent_id, "context", context_id(context))
        profile = profiles[agent_id]
        night.register(profile_id(profile), "harness", profile_content(profile))
        night.seed(agent_id, "harness", profile_id(profile))
    owned = [a.id for a in workspace.agents if a.id in OWNED_AGENTS]
    routes = {a: seed_route(a, RENTED) for a in owned}
    for agent_id, route in routes.items():
        night.register(route_id(route), "model", route_content(route))
        night.seed(agent_id, "model", route_id(route))

    # Ava's context round: GEPA proposes the '#'-keeping instructions; a person promotes.
    seed_ava = contexts["ava"]
    ava_a = seed_ava.model_copy(
        update={
            "instructions": {
                **seed_ava.instructions,
                "resolve": seed_ava.instructions["resolve"]
                + " Order ids start with '#'; pass them exactly as the customer gives them.",
            }
        }
    )
    night.register(context_id(ava_a), "context", context_content(ava_a), (context_id(seed_ava),))
    night.add(
        CandidateProposed(agent="ava", layer="context", candidate=context_id(ava_a),
                          parent=context_id(seed_ava), improver="gepa", round="ava-context-r1"),
        GEPA,
        minutes=5,
    )  # fmt: skip
    episode(night, "ava", "7", False, context_id(seed_ava), 6100, "ep-ava-7-seed")
    episode(night, "ava", "7", True, context_id(ava_a), 5600, "ep-ava-7-a")
    evaluated(night, "ava", "context", context_id(ava_a), 0.67, "ava-context-r1", GEPA)
    gate_a = decide(
        night, "ava", "context", context_id(ava_a), context_id(seed_ava), "promote", 0.17
    )
    promote(night, "ava", "context", context_id(ava_a), context_id(seed_ava), gate_a)
    night.add(
        SealedMeasured(agent="ava", layer="context", artefact=context_id(ava_a),
                       reference=context_id(seed_ava), purpose="promotion",
                       sealed=sealed(0.6, 0.45)),
        GRADER,
        minutes=30,
    )  # fmt: skip

    # Cleo: a planted candidate hands every customer to a person; the gate rejects it.
    seed_cleo = contexts["cleo"]
    cleo_b = seed_cleo.model_copy(
        update={"instructions": {**seed_cleo.instructions,
                                 "resolve": "Transfer every customer to a human agent at once."}}
    )  # fmt: skip
    night.register(context_id(cleo_b), "context", context_content(cleo_b), (context_id(seed_cleo),))
    night.add(
        CandidateProposed(agent="cleo", layer="context", candidate=context_id(cleo_b),
                          parent=context_id(seed_cleo), improver="planted",
                          round="cleo-context-r1"),
        GEPA,
    )  # fmt: skip
    evaluated(night, "cleo", "context", context_id(cleo_b), 0.0, "cleo-context-r1", GEPA)
    decide(night, "cleo", "context", context_id(cleo_b), context_id(seed_cleo), "reject", -0.35)

    # Two hours on: Ava's harness round; argument repair and a retry before replying.
    ava_h2 = profiles["ava"].model_copy(
        update={"settings": HarnessSettings(middleware=("argument_repair", "loop_guard",
                                                        "retry_before_reply"))}
    )  # fmt: skip
    night.register(
        profile_id(ava_h2), "harness", profile_content(ava_h2), (profile_id(profiles["ava"]),)
    )
    night.add(
        CandidateProposed(agent="ava", layer="harness", candidate=profile_id(ava_h2),
                          parent=profile_id(profiles["ava"]), improver="optimize_anything",
                          round="ava-harness-r1"),
        TUNER,
        minutes=120,
    )  # fmt: skip
    evaluated(night, "ava", "harness", profile_id(ava_h2), 0.75, "ava-harness-r1", TUNER)
    gate_h = decide(night, "ava", "harness", profile_id(ava_h2), profile_id(profiles["ava"]),
                    "promote", 0.08)  # fmt: skip
    promote(night, "ava", "harness", profile_id(ava_h2), profile_id(profiles["ava"]), gate_h)

    # Ben: a harness candidate the gate recommends; it waits for a person.
    ben_h2 = profiles["ben"].model_copy(
        update={"settings": HarnessSettings(middleware=("end_checklist", "loop_guard"))}
    )
    night.register(
        profile_id(ben_h2), "harness", profile_content(ben_h2), (profile_id(profiles["ben"]),)
    )
    night.add(
        CandidateProposed(agent="ben", layer="harness", candidate=profile_id(ben_h2),
                          parent=profile_id(profiles["ben"]), improver="optimize_anything",
                          round="ben-harness-r1"),
        TUNER,
        minutes=30,
    )  # fmt: skip
    evaluated(night, "ben", "harness", profile_id(ben_h2), 0.6, "ben-harness-r1", TUNER)
    decide(
        night, "ben", "harness", profile_id(ben_h2), profile_id(profiles["ben"]), "promote", 0.05
    )

    # Dev: a context promoted by a person, then rolled back by a person.
    seed_dev = contexts["dev"]
    dev_c = seed_dev.model_copy(
        update={"instructions": {**seed_dev.instructions,
                                 "resolve": seed_dev.instructions["resolve"] + " Be brief."}}
    )  # fmt: skip
    night.register(context_id(dev_c), "context", context_content(dev_c), (context_id(seed_dev),))
    night.add(
        CandidateProposed(agent="dev", layer="context", candidate=context_id(dev_c),
                          parent=context_id(seed_dev), improver="gepa", round="dev-context-r1"),
        GEPA,
        minutes=10,
    )  # fmt: skip
    evaluated(night, "dev", "context", context_id(dev_c), 0.55, "dev-context-r1", GEPA)
    gate_d = decide(
        night, "dev", "context", context_id(dev_c), context_id(seed_dev), "promote", 0.03
    )
    promote(night, "dev", "context", context_id(dev_c), context_id(seed_dev), gate_d)
    night.add(
        RolledBack(agent="dev", layer="context", undone=context_id(dev_c),
                   restored=context_id(seed_dev), reason="handoffs rose in the evening"),
        PERSON,
        minutes=25,
    )  # fmt: skip

    # Retail's environment: a search round finds a recoverable tool failure; a person adopts.
    variant = EnvVariant(department="retail", task_id="1", rules="# one flaky lookup, then fine\n")
    night.register(variant_id(variant), "environment", variant_content(variant))
    night.add(
        EnvironmentProposed(department="retail", task_id="1", candidate=variant_id(variant),
                            parent=None, arm="abmcts", operator="write", round="retail-env-r1"),
        SEARCH,
        minutes=20,
    )  # fmt: skip
    night.add(
        EnvironmentScored(department="retail", task_id="1", candidate=variant_id(variant),
                          round="retail-env-r1", solvable=True, rollouts=8, passes=4,
                          learnability=0.25),
        minutes=40,
    )  # fmt: skip
    night.add(
        EnvironmentSearched(department="retail", round="retail-env-r1", arm="abmcts", seed=0,
                            rollouts=8, designs=3, checks=1, curriculum=(variant_id(variant),)),
        SEARCH,
    )  # fmt: skip
    night.add(
        EnvironmentAdopted(department="retail", variants=(variant_id(variant),), previous=(),
                           reason="a recoverable tool failure keeps the agents honest"),
        PERSON,
        minutes=10,
    )  # fmt: skip

    # Five hours on: Ava's model round. Rented triage decisions the grader confirms, an
    # adapter on the small open model, a strict gate held for a person, who approves.
    for i, task in enumerate(("0", "1", "2", "3", "4", "5", "6", "9")):
        night.add(
            TriageDecided(agent="ava", department="retail", task_id=task, split="train", seed=0,
                          route=route_id(routes["ava"]), backend="rented", label="exchange",
                          correct=i != 3, purpose="collect", round="ava-model-r1",
                          tokens=900, latency_ms=1400),
            minutes=0.5 if i else 150,
        )  # fmt: skip
    adapter = "sha256:" + sha256_hex("sample adapter for ava, round 1")
    owned_ava = owned_route("ava", adapter)
    night.register(
        route_id(owned_ava), "model", route_content(owned_ava), (route_id(routes["ava"]),)
    )
    night.add(
        AdapterTrained(agent="ava", module="triage", route=route_id(owned_ava), adapter=adapter,
                       base_model=OWNED_BASE_MODEL, revision="sample", round="ava-model-r1",
                       examples=7, held_out=2, loss=(2.1, 1.4, 0.9, 0.7), held_out_accuracy=1.0,
                       steps=12, seconds=48.0, device="mps"),
        TRAINER,
        minutes=6,
    )  # fmt: skip
    night.add(
        CandidateProposed(agent="ava", layer="model", candidate=route_id(owned_ava),
                          parent=route_id(routes["ava"]), improver="sft", round="ava-model-r1"),
        TRAINER,
    )  # fmt: skip
    evaluated(night, "ava", "model", route_id(owned_ava), 0.83, "ava-model-r1", TRAINER)
    gate_m = decide(night, "ava", "model", route_id(owned_ava), route_id(routes["ava"]), "hold",
                    0.06)  # fmt: skip
    promote(night, "ava", "model", route_id(owned_ava), route_id(routes["ava"]), gate_m)

    bundles = {
        a.id: AgentBundle(
            agent=a.id,
            home=a.badges[0],
            context=context_id(contexts[a.id]),
            harness=a.harness,
            owned=a.id in OWNED_AGENTS,
        )
        for a in workspace.agents
        if a.badges
    }
    bundles["ava"] = bundles["ava"].model_copy(
        update={"context": context_id(ava_a), "models": {"triage": owned_model_name(adapter)}}
    )
    return night, bundles


# --- The owned model's night, as the sample run recorded it -----------------------------------
# Design note 121 removed owned model training and the model layer's values. The sample run
# keeps the night it recorded before, as every older log does: these few values rebuild the
# routes' contents and ids byte for byte, so `make sample` still reproduces the committed log.
OWNED_AGENTS = ("ava",)
OWNED_BASE_MODEL = "Qwen/Qwen3-0.6B"
OWNED_SERVED = "qwen3-0.6b"


def route_content(route: dict[str, str | None]) -> str:
    return canonical_json(route)


def route_id(route: dict[str, str | None]) -> str:
    return artifact_id("model", 0, route_content(route))


def seed_route(agent: str, rented_model: str) -> dict[str, str | None]:
    return {
        "agent": agent, "module": "triage", "backend": "rented", "base_model": rented_model,
        "adapter": None,
    }  # fmt: skip


def owned_route(agent: str, adapter: str) -> dict[str, str | None]:
    return {
        "agent": agent, "module": "triage", "backend": "owned", "base_model": OWNED_BASE_MODEL,
        "adapter": adapter,
    }  # fmt: skip


def owned_model_name(adapter: str) -> str:
    return f"{OWNED_SERVED}@{adapter}"


def generate() -> tuple[Log, Night]:
    workspace = load_workspace(WORKSPACE)
    assert isinstance(workspace, Workspace), workspace
    lock = SplitLock.model_validate(
        json.loads((WORKSPACE / "constitution" / "splits.lock.json").read_text(encoding="utf-8"))
    )
    log: Log = append(
        (), run=RUN, at=T0, actor=ENGINE, payload=floor_run_started(workspace, RUN, "sample", SEED)
    )
    # Day one runs on the workspace's defaults: nothing has been registered yet.
    # Day one's bundles as recorded: Ava's says she owned a model then (see OWNED_AGENTS).
    first = {
        a: AgentBundle(agent=a, home=w.badges[0], harness=w.harness, owned=True)
        for w in workspace.agents
        if (a := w.id) in OWNED_AGENTS
    }
    log = run_day(log, workspace, lock, 1, first, T0 + timedelta(seconds=1))
    night, bundles = night_of(log, workspace)
    log = run_day(night.log, workspace, lock, 2, bundles, DAY_TWO)
    return log, night


def main() -> None:
    log, night = generate()
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    (HERE / "events.jsonl").write_text(text, encoding="utf-8")
    state_ = json.dumps(loaded.state.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (HERE / "expected-state.json").write_text(state_, encoding="utf-8")
    shutil.rmtree(HERE / "trajectories", ignore_errors=True)
    (HERE / "trajectories").mkdir()
    for archive in night.archives:
        name = archive_digest(archive).removeprefix("sha256:") + ".json"
        (HERE / "trajectories" / name).write_text(archive_json(archive), encoding="utf-8")
    shutil.rmtree(HERE / "artefacts", ignore_errors=True)
    (HERE / "artefacts").mkdir()
    for artefact, (kind, content) in night.artefacts.items():
        stored = {"kind": kind, "level": 0, "content": content}
        name = artefact.removeprefix("sha256:") + ".json"
        (HERE / "artefacts" / name).write_text(canonical_json(stored), encoding="utf-8")
    print(
        f"{len(log)} events, head {loaded.state.head[:12]}; {len(night.archives)} archives, "
        f"{len(night.artefacts)} artefacts"
    )


if __name__ == "__main__":
    main()
