# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""τ's reward basis, gold actions and non-judge checks as an `EvaluationSuite` (note 012).

The database check is not here: the grader computes it by comparing replayed digests.
`NL_ASSERTION` is judge-scored and not computed in Phase 1.
"""

from collections.abc import Callable, Sequence
from typing import Final, Literal

from habitat_core.domain import Check, EnvState, ToolCall, Trajectory
from tau2.data_model.semantic_communication import CommunicateScorer, CommunicateScoring
from tau2.data_model.tasks import Task
from tau2.environment.toolkit import ToolType
from tau2.evaluator.evaluator_action import ActionEvaluator
from tau2.evaluator.evaluator_communicate import CommunicateEvaluator

from habitat_pack_tau import load
from habitat_pack_tau.convert import from_tau_call, to_tau_messages
from habitat_pack_tau.pack import TauEnvironment

# τ 2.0 judges communication with a model by default; the pack keeps τ 1.x's substring match,
# so no check depends on a judge (decision 33).
SUBSTRING: Final = CommunicateScoring(scorer=CommunicateScorer.SUBSTRING, judge=None)

Kind = Literal["state", "trajectory", "output", "judge", "human"]
Verify = Callable[[Task, EnvState, Trajectory], Check]

SUITE: Final = "tau"


def counted(name: str, passed: bool, detail: str, parts: Sequence[bool]) -> Check:
    """A check with how many of its parts were met (design note 175, A1); a check with no
    parts holds no counts, never 0 of 0. Whether it passed is τ's reward's, never the counts'
    (B175.2)."""
    if not parts:
        return Check(name=name, passed=passed, detail=detail)
    return Check(name=name, passed=passed, detail=detail, met=sum(parts), total=len(parts))


class TauGrader:
    def __init__(self, name: str, kind: Kind, verify: Verify, pack: TauEnvironment) -> None:
        self.name = name
        self.kind: Kind = kind
        self._verify = verify
        self._pack = pack

    def verify(self, task_id: str, final_state: EnvState, trajectory: Trajectory) -> Check:
        return self._verify(self._pack.task(task_id), final_state, trajectory)


class TauSuite:
    name: str = SUITE

    def __init__(self, pack: TauEnvironment) -> None:
        self.domain = pack.domain
        self._pack = pack
        self._types: dict[str, dict[str, ToolType]] = {}

    def basis(self, task_id: str) -> tuple[str, ...]:
        return load.task_basis(self._pack.task(task_id))

    def communicate_info(self, task_id: str) -> tuple[str, ...]:
        """What τ's task says the agent must tell the customer (note 132 §5)."""
        criteria = self._pack.task(task_id).evaluation_criteria
        return tuple(criteria.communicate_info or ()) if criteria is not None else ()

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        return tuple(from_tau_call(c) for c in load.gold_calls(self._pack.task(task_id)))

    def graders(self) -> tuple[TauGrader, ...]:
        return (
            TauGrader("ENV_ASSERTION", "state", self._env_assertions, self._pack),
            TauGrader("ACTION", "trajectory", self._actions, self._pack),
            TauGrader("COMMUNICATE", "output", self._communicate, self._pack),
        )

    def _tool_types(self, task: Task) -> dict[str, ToolType]:
        if task.id not in self._types:
            env = load.new_environment(self.domain, task, self._pack.retrieval)
            self._types[task.id] = load.tool_types(env)
        return self._types[task.id]

    def _env_assertions(self, task: Task, final: EnvState, _trajectory: Trajectory) -> Check:
        criteria = task.evaluation_criteria
        assertions = (criteria.env_assertions or []) if criteria else []
        if not assertions:
            return Check(name="ENV_ASSERTION", passed=True, detail="no assertions")
        env = self._pack.live(final)
        met = [env.run_env_assertion(a, raise_assertion_error=False) for a in assertions]
        unmet = [a.func_name for a, ok in zip(assertions, met, strict=True) if not ok]
        return counted("ENV_ASSERTION", not unmet, ", ".join(unmet), met)

    def _actions(self, task: Task, _final: EnvState, trajectory: Trajectory) -> Check:
        info = ActionEvaluator.calculate_reward(
            task=task,
            full_trajectory=to_tau_messages(trajectory.turns),
            tool_types=self._tool_types(task),
        )
        parts = info.action_checks or []
        missed = [c.action.name for c in parts if not c.action_match]
        met = [c.action_match for c in parts]
        return counted("ACTION", info.reward == 1.0, ", ".join(missed), met)

    def _communicate(self, task: Task, _final: EnvState, trajectory: Trajectory) -> Check:
        info = CommunicateEvaluator.calculate_reward(
            task=task, full_trajectory=to_tau_messages(trajectory.turns), scoring=SUBSTRING
        )
        parts = info.communicate_checks or []
        missed = [c.info for c in parts if not c.met]
        met = [c.met for c in parts]
        return counted("COMMUNICATE", info.reward == 1.0, ", ".join(missed), met)
