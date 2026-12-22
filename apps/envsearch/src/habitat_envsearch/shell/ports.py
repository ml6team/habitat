"""What the arms need from the world: a designer and an evaluator (design note 027).

The production designer is EnvHarness's agent behind Habitat's model role; the production
evaluator is control's job API, which also admits the designer's calls (design note 103).
Tests script them.
"""

from typing import Protocol

from habitat_core.domain import Value
from habitat_core.environment import EnvVariant
from habitat_core.episodes import Usage
from habitat_core.learning import AdmitRequest, VariantVerdict

from habitat_envsearch.core.search import Decision, Node, Rollouts


class TaskView(Value):
    """What the designer is told about one task: the customer's opening and the baseline."""

    department: str
    task_id: str
    brief: str
    baseline: Rollouts


class Designer(Protocol):
    def write(self, task: TaskView, parent: Node | None) -> EnvVariant | str:
        """A new candidate, informed by the parent's rollouts; a string says why there is none."""
        ...

    def revise(self, task: TaskView, parent: Node) -> EnvVariant | str: ...

    def decide(self, task: TaskView, node: Node) -> Decision: ...

    def usage(self) -> tuple[Usage, ...]:
        """What its model used so far, per role (design note 100)."""
        ...


class Evaluator(Protocol):
    def check(self, variant: EnvVariant, tag: str) -> VariantVerdict: ...

    def rollouts(
        self, task_id: str, variant: EnvVariant | None, k: int, tag: str, start: int = 0
    ) -> Rollouts:
        """K rollouts of the frozen agent on seeds start to start + k - 1; the base when
        `variant` is None."""
        ...


class Admission(Protocol):
    def admit(self, request: AdmitRequest) -> None:
        """Returns when the call is admitted; raises `SearchStopped` when control refuses it
        (design note 103)."""
        ...
