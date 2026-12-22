"""Workspace runs with gate decisions, written through the run's store so the log's checks
apply (design note 054). No services: the decisions are recorded as the gate records them."""

from datetime import UTC, datetime
from pathlib import Path

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.events import (
    SEED_REASON,
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    EpisodeCompleted,
    EpisodeStarted,
    GateDecided,
    Layer,
    Payload,
    TaskQueued,
    TriageDecided,
)
from habitat_core.gate import ArmSummary, GateOutcome, PairedSummary, Reason
from habitat_core.jsonl import Loaded, load
from habitat_core.workspace import Workspace

from habitat_control.core.episode import run_started
from habitat_control.shell.store import JsonlEventStore

RUN = "commerce-demo"
SYSTEM = Actor(kind="system", id="control")
GATE = Actor(kind="system", id="gate")
LEARNER = Actor(kind="learner", id="gepa")
KINDS = {"context": "context", "harness": "harness", "model": "model"}


def art(layer: str, n: int) -> str:
    return artifact_id(KINDS[layer], 0, canonical_json({"fixture": layer, "n": n}))


class RunWriter:
    """Appends to `<data>/<run>/events.jsonl` through the checking store."""

    def __init__(self, data: Path, workspace: Workspace, run: str = RUN) -> None:
        self.path = data / run / "events.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.store = JsonlEventStore(self.path, run)
        self.store.append(run_started(workspace, run, "local", 0), SYSTEM, datetime.now(UTC))

    def add(self, payload: Payload, actor: Actor = SYSTEM) -> int:
        return self.store.append(payload, actor, datetime.now(UTC)).seq

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def log(self):  # type: ignore[no-untyped-def]
        loaded = load(self.text())
        assert isinstance(loaded, Loaded), loaded
        return loaded.log


def summary(gain: float) -> PairedSummary:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.1, tokens=1000, episodes=6, alarms=0)

    return PairedSummary(
        n=3, repeats=1, confidence=0.95, candidate=arm(0.5 + gain), incumbent=arm(0.5),
        diff=gain, low=gain - 0.1, high=gain + 0.1, excluded=0,
    )  # fmt: skip


def decision(writer: RunWriter, agent: str, layer: Layer, outcome: GateOutcome) -> int:
    """Seed the layer, propose a candidate and record the gate's decision on it."""
    seed, candidate = art(layer, 1), art(layer, 2)
    writer.add(ArtefactRegistered(artefact_id=seed, kind=KINDS[layer], level=0, parents=()))
    writer.add(
        ArtefactPromoted(
            agent=agent, layer=layer, artefact=seed, previous=None, gate=None, reason=SEED_REASON
        )
    )
    writer.add(
        ArtefactRegistered(artefact_id=candidate, kind=KINDS[layer], level=0, parents=(seed,))
    )
    writer.add(
        CandidateProposed(
            agent=agent, layer=layer, candidate=candidate, parent=seed, improver="gepa",
            round="r1",
        ),
        LEARNER,
    )  # fmt: skip
    gain = 0.1 if outcome != "reject" else -0.1
    return writer.add(
        GateDecided(
            agent=agent, layer=layer, candidate=candidate, incumbent=seed, outcome=outcome,
            mode="supervised",
            reasons=(Reason(rule="validation", verdict="pass" if gain > 0 else "reject",
                            text=f"validation {gain:+.2f}"),),
            validation=summary(gain), sealed=None,
        ),
        GATE,
    )  # fmt: skip


def train_episodes(writer: RunWriter, agent: str, department: str, n: int) -> None:
    for i in range(n):
        task = str(i % 5)
        writer.add(TaskQueued(department=department, task_id=task))
        writer.add(
            EpisodeStarted(agent=agent, department=department, task_id=task, split="train", seed=i)
        )
        writer.add(
            EpisodeCompleted(
                agent=agent, department=department, task_id=task, passed=i % 2 == 0,
                reward_basis=("DB",),
            )
        )  # fmt: skip


def triage_decisions(writer: RunWriter, agent: str, n: int) -> None:
    route = art("model", 1)
    writer.add(ArtefactRegistered(artefact_id=route, kind="model", level=0, parents=()))
    for i in range(n):
        writer.add(
            TriageDecided(
                agent=agent, department="retail", task_id=str(i), split="train", seed=0,
                route=route, backend="rented", label="return", correct=True,
                purpose="collect", round="m0",
            )
        )  # fmt: skip
