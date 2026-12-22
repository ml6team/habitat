"""The configuration frontier's values that its events carry (design note 123). Pure."""

from typing import Self

from pydantic import Field, model_validator

from .domain import Value
from .lab_types import LabConfig
from .model_arms import ResolvedArm


class TuningRound(Value):
    """One tuning round per arm: its episodes (equal for every arm, the equal budget on a local
    profile), the train minibatch each iteration reflects on and the selection tasks it
    chooses on."""

    episodes: int = Field(ge=1)
    minibatch: int = Field(default=2, ge=1)
    validation_limit: int = Field(default=1, ge=1)


class Tuning(Value):
    """An arm's tuning: a context round (GEPA, note 107), then a harness round (note 109) from
    its result. At least one."""

    context: TuningRound | None = None
    harness: TuningRound | None = None

    @model_validator(mode="after")
    def _some(self) -> Self:
        if self.context is None and self.harness is None:
            raise ValueError("tuning names a context round, a harness round or both")
        return self


class CfStatistics(Value):
    """The registered rule (note 123 §5): alpha for the agent's family of substitution claims,
    the non-inferiority margin, the futility threshold on the frontier probability, the block
    of held-out tasks and the cap."""

    alpha: float = Field(default=0.05, gt=0, lt=0.5)
    margin: float = Field(default=0.10, gt=0, lt=1)
    futility: float = Field(default=0.1, ge=0, lt=1)
    block: int = Field(default=5, ge=1)
    cap: int = Field(default=15, ge=1)
    samples: int = Field(default=4000, ge=1)

    @model_validator(mode="after")
    def _whole_blocks(self) -> Self:
        if self.cap % self.block:
            raise ValueError(
                f"the cap of {self.cap} tasks is not a whole number of blocks of {self.block}"
            )
        return self


class RegisteredAgent(Value):
    """One agent as registered: its department, its arms (the baseline first), its held-out
    tasks in the run's order, the start configuration every tuning begins from, its tuning and
    its share of the budget."""

    agent: str
    department: str
    arms: tuple[ResolvedArm, ...] = Field(min_length=1)
    tasks: tuple[str, ...] = Field(min_length=1)
    start: LabConfig
    tuning: Tuning
    budget_share: float = Field(gt=0, le=1)
    # Design note 122 §2: each held-out task's drawn simulator member, in the tasks' order;
    # empty without a pool (and omitted, so a registration without one keeps its digest).
    members: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)

    def member(self, task: str) -> str | None:
        """The member `task` meets; none without a pool."""
        if not self.members:
            return None
        return self.members[self.tasks.index(task)]


class CfPlay(Value):
    """One configuration's held-out episode on one task: its verdict (none: ungradable), its
    agent tokens, their priced cost (none: unpriced) and the agent's call seconds."""

    config: str
    task_id: str
    episode: str
    passed: bool | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    usd: float | None = Field(default=None, ge=0)
    seconds: float = Field(default=0.0, ge=0)
    other_tokens: int = Field(default=0, ge=0)
    # Design note 122 §2: the simulator pool's member the episode met; none without a pool.
    member: str | None = Field(default=None, exclude_if=lambda v: v is None)
