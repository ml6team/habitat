# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core", "pyyaml"]
#
# [tool.uv]
# exclude-newer = "2026-09-30T00:00:00Z"
#
# [tool.uv.sources]
# habitat-core = { path = "../../packages/habitat-core", editable = true }
# ///
"""Generate the back office's small run (design note 145 §2f): a batch of documents worked by
the ledger office and the yard office, with no requester.

The batch arrives in the departments' trays. Invoice matches go from Mira to Pell inside the
ledger office; change requests from Odo in the yard office to Mira; a payment release stops at
the controller's desk and waits there. Outcomes are fixed fiction: verified right, verified
wrong, and not verified (a document no check graded: `reward_basis` empty). Then a short
learning loop for Mira shows every state an agent can be in on the floor: studied, on trial,
graded under seal, at your door, back at her desk. Writes
`events.jsonl` and `organisation.json`, the organisation the page reads for this environment.

    uv run --script fixtures/back-office/generate.py
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from habitat_core.comparison import (
    ComparisonSpec,
    PinnedBaseline,
    Registration,
    calibrate,
    register,
    registration_digest,
)
from habitat_core.events import (
    Actor,
    AgentRef,
    CandidateFrozen,
    CaseHandedOff,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonLayerStarted,
    ComparisonRegistered,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeReviewed,
    EpisodeStarted,
    ExperimentStarted,
    Log,
    Payload,
    PersonRequested,
    RequestSubject,
    RunStarted,
    SealedMeasurementEnded,
    SealedMeasurementStarted,
    TaskQueued,
    append,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.lab_types import LabConfig, SpendTotal
from habitat_core.pools import DrawSpec, PoolDraw, PoolTask, draw
from habitat_core.study_types import ComparisonPair
from habitat_core.town import office_floor
from habitat_core.utility import UtilityManifest

HERE = Path(__file__).resolve().parent
RUN = "back-office-sample"
T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
ENGINE = Actor(kind="system", id="back-office-generator")
GRADER = Actor(kind="grader", id="back-office-generator")
CHECK = ("ledger_balance",)

# (process, case number, its steps' outcomes): True verified right, False verified wrong, None
# not verified. A step's agent and department come from the process's declaration.
BATCH: tuple[tuple[str, int, tuple[bool | None, ...]], ...] = (
    ("invoice_match", 1, (True, True)),
    ("invoice_match", 2, (True, False)),
    ("invoice_match", 3, (None, True)),
    ("change_request", 1, (True, True)),
    ("change_request", 2, (True, None)),
    ("payment_release", 1, (True,)),
)


def declared(name: str) -> dict[str, Any]:
    data: object = yaml.safe_load((HERE / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return dict(data)  # pyright: ignore[reportUnknownArgumentType]


class Writer:
    def __init__(self) -> None:
        self.log: Log = ()
        self.at = T0

    def add(self, payload: Payload, actor: Actor = ENGINE, minutes: float = 1) -> None:
        self.log = append(self.log, run=RUN, at=self.at, actor=actor, payload=payload)
        self.at += timedelta(minutes=minutes)


def department_of(agent: str, org: dict[str, Any]) -> str:
    env = org["environments"][0]
    for unit, served in env["agents"].items():
        if served == agent:
            return str(unit)
    for unit, team in org.get("teams", {}).items():
        if any(role["agent"] == agent for role in team["roles"]):
            return str(unit)
    raise ValueError(agent)


LEARNER = Actor(kind="learner", id="back-office-generator")


def registration() -> Registration:
    """A comparison's registration for Mira's context, as the comparison registers one (design
    note 105): blocks of three held-out documents, at most four blocks."""
    spec = ComparisonSpec.model_validate(
        {
            "version": 0,
            "kind": "comparison",
            "agent": "mira",
            "department": "ledger_office",
            "baseline": "ledger_office",
            "held_out": {"split": "evaluation"},
            "budget": {"eur": 3.0, "evaluation_eur": 1.5, "reserve_eur": 0.3},
            "layers": {"prompt": {"eur": 0.5}},
            "statistics": {"block": 3, "cap": 12},
        }
    )
    listing = [PoolTask(id=f"held_out:{i:02d}", case_type="all") for i in range(12)]
    drawn = draw("ledger_office:evaluation", listing, DrawSpec(seed=7, size=12, block=3))
    assert isinstance(drawn, PoolDraw), drawn
    found = register(
        spec,
        experiment="back-office-context",
        seed=0,
        spec_digest="sha256:" + "0b" * 32,
        baseline=PinnedBaseline(
            name="ledger_office",
            version=1,
            content_id="sha256:content",
            behaviour_id="sha256:behaviour",
            condition="sha256:condition",
            profile="synthetic",
        ),
        start=LabConfig(context="sha256:" + "4a" * 32),
        lock="sha256:lock",
        draw=drawn,
        department="ledger_office",
        calibration=calibrate(
            block=3, cap=12, futility=0.1, candidates=1, discordance=0.28, worlds=200, seed=1
        ),
        utility=UtilityManifest.model_validate(
            {
                "version": 0,
                "h": {"eur": 4.0, "low": 2.0, "high": 8.0},
                "w": {"eur": 0.75, "low": 0.375, "high": 1.5},
                "handoff_minutes": 8,
            }
        ),
        condition={"sentinel_episodes": 8, "drift_tolerance": 0.03},
        options={},
    )
    assert isinstance(found, Registration), found
    return found


REGISTRATION = registration()
PERSON = Actor(kind="human", id="controller")
NEW_CONTEXT = "sha256:" + "5a" * 32


def learning(out: Writer) -> None:
    """A short learning loop for Mira (design note 145 §2a): studied while the lab runner writes
    her context change, on trial for two blocks against her old version on the same documents, a
    verdict, graded under seal, and at your door until a person approves the promotion. Every
    figure is fixed fiction, so the floor shows every state an agent can be in."""
    # The loop is an experiment's: its comparison events belong to an experiment's run.
    out.add(
        ExperimentStarted(
            experiment="back-office-context",
            arm="prompt",
            seed=0,
            spec="back-office-context",
            overrides={},
        )
    )
    out.add(
        ComparisonRegistered(
            experiment="back-office-context",
            seed=0,
            registration=REGISTRATION.model_dump(mode="json"),
            digest=registration_digest(REGISTRATION),
        )
    )
    out.add(
        ComparisonLayerStarted(
            layer="prompt", agent="mira", department="ledger_office", lab_runner="claude-code"
        ),
        LEARNER,
        minutes=6,
    )
    out.add(
        CandidateFrozen(
            layer="prompt",
            candidate=LabConfig(context=NEW_CONTEXT),
            spend=SpendTotal(),
            note="Match every invoice line to its order line before posting.",
        ),
        LEARNER,
    )
    wins = (2, 1)
    for block, won in enumerate(wins):
        out.add(
            ComparisonBlockStarted(block=block, blocks=4, tasks=3, layers=("prompt",)), minutes=5
        )
        pairs = tuple(
            ComparisonPair(
                layer="prompt",
                department="ledger_office",
                task_id=f"held_out:{block}/{i}",
                candidate_episode=f"held_out:{block}/{i}#new",
                candidate_passed=i < won or i == 2,
                condition_episode=f"held_out:{block}/{i}#old",
                condition_passed=i == 2,
            )
            for i in range(3)
        )
        out.add(ComparisonBlockPlayed(block=block, pairs=pairs, spend=SpendTotal()), GRADER)
    out.add(
        ComparisonArmStopped(
            layer="prompt",
            block=1,
            decision="graduated",
            tasks=6,
            wins=sum(wins),
            losses=0,
            p_better=0.97,
        ),
        GRADER,
    )
    out.add(
        SealedMeasurementStarted(agent="mira", purpose="gate", departments=("ledger_office",)),
        minutes=8,
    )
    out.add(SealedMeasurementEnded(agent="mira", outcome="measured"), GRADER)
    # The gate holds one of the new version's documents for a person before it may go on.
    held = "held_out:1/0#new"
    out.add(
        PersonRequested(
            route="review_desk",
            loop="in",
            purpose="decision",
            reason="guard_hold",
            subject=RequestSubject(kind="episode", id=held),
            answerers=("human",),
            agent="mira",
            department="ledger_office",
            note="Approve Mira's new context",
        ),
        minutes=4,
    )
    out.add(
        EpisodeReviewed(
            episode_id=held,
            agent="mira",
            department="ledger_office",
            task_id="held_out:1/0",
            verdict="ok",
            request=len(out.log) - 1,
        ),
        PERSON,
    )


def generate() -> tuple[Log, dict[str, Any]]:
    org = declared("org.yaml")
    processes = declared("processes.yaml")["processes"]
    agents = [declared(f"agents/{p.name}") for p in sorted((HERE / "agents").glob("*.yaml"))]
    departments = org["departments"]
    out = Writer()
    out.add(
        RunStarted(
            run_id=RUN,
            workspace="back-office",
            profile="synthetic",
            seed=0,
            departments=tuple(
                DepartmentRef(id=d["id"], name=d["name"], domain=d["domain"], title=d["title"])
                for d in departments
            ),
            agents=tuple(
                AgentRef(id=a["id"], name=a["name"], badges=tuple(a["badges"])) for a in agents
            ),
            layout=office_floor(tuple((d["id"], int(d["seats"])) for d in departments)),
        )
    )
    by_id = {p["id"]: p for p in processes}
    for process, number, outcomes in BATCH:
        steps = [s for s in by_id[process]["steps"] if "agent" in s]
        for index, (step, outcome) in enumerate(zip(steps, outcomes, strict=False)):
            # Each step is a case of its own at the step's desk; the record keeps the process
            # in the task's id, `<process>:<number>/<step>`.
            agent = step["agent"]
            department = department_of(agent, org)
            case = f"{process}:{number}/{index}"
            episode = f"{case}#0"
            out.add(TaskQueued(department=department, task_id=case, case=case))
            out.add(
                EpisodeStarted(
                    agent=agent,
                    department=department,
                    task_id=case,
                    split="free_play",
                    seed=0,
                    case=case,
                    episode_id=episode,
                ),
                minutes=4,
            )
            if index + 1 < len(steps):
                out.add(CaseHandedOff(agent=agent, department=department, task_id=case, case=case))
            out.add(
                EpisodeCompleted(
                    agent=agent,
                    department=department,
                    task_id=case,
                    passed=outcome is True,
                    reward_basis=() if outcome is None else CHECK,
                    handed_off=index + 1 < len(steps),
                    case=case,
                    episode_id=episode,
                ),
                GRADER,
            )
    learning(out)
    # The payment release's person step: it waits at the controller's desk.
    out.add(
        PersonRequested(
            route="review_desk",
            loop="in",
            purpose="decision",
            reason="handoff",
            subject=RequestSubject(kind="case", id="payment_release:1/0"),
            answerers=("human",),
            agent="pell",
            department=department_of("pell", org),
            note="Release the payment batch",
        )
    )
    env = org["environments"][0]
    organisation = {
        "environments": [env],
        "teams": org.get("teams", {}),
        "departments": [
            {
                k: d[k]
                for k in ("id", "name", "title", "icon", "function", "requester", "organisation")
                if k in d
            }
            for d in departments
        ],
        "scenarios": [],
        "processes": processes,
        "agents": [{"id": a["id"], "name": a["name"]} for a in agents],
    }
    return out.log, organisation


def main() -> None:
    log, organisation = generate()
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    (HERE / "events.jsonl").write_text(text, encoding="utf-8")
    (HERE / "organisation.json").write_text(
        json.dumps(organisation, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"{len(log)} events, head {loaded.state.head[:12]}")


if __name__ == "__main__":
    main()
