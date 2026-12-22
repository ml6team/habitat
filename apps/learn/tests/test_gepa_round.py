"""A context round against the real GEPA engine, with a scripted job API and reflection model.

The job client passes an episode only when the resolve instructions mention the order id's
'#'; the reflection model proposes exactly that. GEPA must find it, keep the seed as
candidate 0, and name the new candidate best (design note 023).
"""

from pathlib import Path

from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.learning import ContextRequest, JobResult, LearnTask

from habitat_learn.shell.gepa_round import run_round

from .archives import ACTIVE, job

BETTER = "Follow the policy. Order ids start with '#': always include it, as in '#W2378156'."


class ScriptedJobs:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        self.seen.append((task.task_id, context.instructions["resolve"]))
        passed = "'#'" in context.instructions["resolve"]
        return job(task.task_id, task.split, "pass" if passed else "fail")


def reflection(prompt: object) -> str:
    assert "orders.#W2378156.status" in str(prompt)
    return f"```\n{BETTER}\n```"


def test_a_round_finds_the_order_id_instruction(tmp_path: Path) -> None:
    jobs = ScriptedJobs()
    request = ContextRequest(
        agent="ava",
        round="r1",
        active=ACTIVE,
        modules=("resolve",),
        train=tuple(
            LearnTask(department="retail", task_id=str(i), split="train") for i in range(4)
        ),
        validation=tuple(
            LearnTask(department="retail", task_id=str(i), split="validation") for i in (7, 8)
        ),
        budget=14,
        minibatch=2,
        reflection=ModelEndpoint(
            role="reflect.gepa", model="scripted", base_url="http://x", governed=False
        ),
        jobs_url="http://jobs.invalid",
        run_dir=str(tmp_path / "round"),
    )
    result = run_round(request, jobs, reflection=reflection, log=lambda _: None)  # type: ignore[arg-type]
    assert result.candidates[0].instructions == {"resolve": ACTIVE.instructions["resolve"]}
    assert result.best != 0
    assert result.candidates[result.best].instructions == {"resolve": BETTER}
    assert result.candidates[result.best].parents == (0,)
    assert result.episodes == len(jobs.seen)
    assert all(
        instructions in (ACTIVE.instructions["resolve"], BETTER) for _, instructions in jobs.seen
    )
