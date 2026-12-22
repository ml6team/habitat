"""Generate two small runs for the map's browser scenarios (design note 146, B146.8).

- `journey-run/`: the commerce demo's shopping trip played twice as journeys: the customer's
  own agent starts the journey, then visits the shop and the airline, each visit an episode
  that carries the journey's id; the first journey passes, the second fails at the airline.
- `library-run/`: one question at the library front desk, answered and graded.

Both are synthetic (`profile: synthetic`): every verdict is a fixed fiction. The events are
appended through the log's own `append`, so the chain holds; times are fixed, so the runs are
the same every time.

    uv run --project apps/control python web/tests/fixtures/make_environment_runs.py
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from habitat_core.canonical import sha256_hex
from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    JourneyCompleted,
    JourneyStarted,
    Log,
    Payload,
    RunStarted,
    TaskQueued,
    append,
)
from habitat_core.jsonl import export_jsonl
from habitat_core.town import office_floor

HERE = Path(__file__).resolve().parent
T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="grader")


class Writer:
    def __init__(self, run: str) -> None:
        self.run = run
        self.log: Log = ()

    def add(self, payload: Payload, actor: Actor = CONTROL) -> None:
        at = T0 + timedelta(seconds=20 * len(self.log))
        self.log = append(self.log, run=self.run, at=at, actor=actor, payload=payload)

    def episode(
        self, agent: str, department: str, task: str, episode: str, passed: bool,
        journey: str | None = None,
    ) -> None:  # fmt: skip
        """One graded episode: queued, started, graded, completed."""
        self.add(TaskQueued(department=department, task_id=task))
        self.add(
            EpisodeStarted(
                agent=agent, department=department, task_id=task, split="evaluation", seed=0,
                episode_id=episode, journey=journey,
            )
        )  # fmt: skip
        self.add(
            EpisodeGraded(
                episode_id=episode, agent=agent, department=department, task_id=task,
                outcome="pass" if passed else "fail", basis=("DB",), checks=(), reported=(),
                termination="agent_closed", governed=True,
                trajectory="sha256:" + sha256_hex(episode),
            ),
            GRADER,
        )  # fmt: skip
        self.add(
            EpisodeCompleted(
                agent=agent, department=department, task_id=task, passed=passed,
                reward_basis=("DB",), episode_id=episode, seconds=40.0,
            )
        )  # fmt: skip

    def write(self, folder: str) -> None:
        out = HERE / folder / "events.jsonl"
        out.parent.mkdir(exist_ok=True)
        out.write_text(export_jsonl(self.log), encoding="utf-8")
        print(f"wrote {folder}/events.jsonl: {len(self.log)} events")


def journey_run() -> None:
    """The commerce demo's shopping trip, twice: a customer's agent visits two companies."""
    departments = (
        DepartmentRef(id="retail", name="Web shop customer service", domain="retail"),
        DepartmentRef(id="airline", name="Airline customer service", domain="airline"),
        DepartmentRef(id="telecom", name="Telecom customer service", domain="telecom"),
        DepartmentRef(id="banking_knowledge", name="Bank customer service", domain="banking"),
        DepartmentRef(id="commerce", name="Commerce", domain="commerce"),
    )
    agents = (
        AgentRef(id="gus", name="Gus", badges=("retail",)),
        AgentRef(id="dev", name="Dev", badges=("airline",)),
        AgentRef(id="kai", name="Kai", badges=("telecom",)),
        AgentRef(id="fatima", name="Fatima", badges=("banking_knowledge",)),
        AgentRef(id="mira", name="Mira", badges=("commerce",)),
    )
    w = Writer("sim-journey-fixture")
    w.add(
        RunStarted(
            run_id=w.run, workspace="commerce-demo", profile="synthetic", seed=0,
            departments=departments, agents=agents,
            layout=office_floor(tuple((d.id, 3) for d in departments)),
        )
    )  # fmt: skip
    visits = (("retail", "22", "gus"), ("airline", "20", "dev"))
    for number, verdicts in enumerate(((True, True), (True, False)), start=1):
        journey = f"shopping_trip~j{number}"
        w.add(
            JourneyStarted(
                journey=journey, template="shopping_trip", seed=0,
                steps=tuple({"company": c, "task": t, "agent": a} for c, t, a in visits),
            )
        )  # fmt: skip
        # The customer's own agent plays the journey; its episode is no visit.
        w.add(TaskQueued(department="commerce", task_id=journey))
        w.add(
            EpisodeStarted(
                agent="mira", department="commerce", task_id=journey, split="evaluation",
                seed=0, episode_id=f"j{number}-own", journey=journey,
            )
        )  # fmt: skip
        episodes = []
        played = zip(visits, verdicts, strict=True)
        for index, ((company, task, agent), passed) in enumerate(played):
            episode = f"j{number}-{index}"
            episodes.append(episode)
            w.episode(agent, company, task, episode, passed, journey)
        w.add(
            EpisodeCompleted(
                agent="mira", department="commerce", task_id=journey, passed=all(verdicts),
                reward_basis=("DB",), episode_id=f"j{number}-own", seconds=90.0,
            )
        )  # fmt: skip
        w.add(
            JourneyCompleted(
                journey=journey, episodes=tuple(episodes),
                outcomes=tuple("pass" if v else "fail" for v in verdicts),
                outcome="pass" if all(verdicts) else "fail",
            )
        )  # fmt: skip
    w.write("journey-run")


def library_run() -> None:
    """One question at the library front desk."""
    departments = (DepartmentRef(id="desk", name="Library front desk", domain="library"),)
    w = Writer("sim-library-fixture")
    w.add(
        RunStarted(
            run_id=w.run, workspace="library-desk", profile="synthetic", seed=0,
            departments=departments, agents=(AgentRef(id="quill", name="Quill", badges=("desk",)),),
            layout=office_floor((("desk", 3),)),
        )
    )  # fmt: skip
    w.episode("quill", "desk", "renewal-1", "lib-1", True)
    w.episode("quill", "desk", "renewal-2", "lib-2", False)
    w.write("library-run")


if __name__ == "__main__":
    journey_run()
    library_run()
