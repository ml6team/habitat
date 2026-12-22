"""What the compose stack needs before it queues a layers run's rounds (notes 072, 100 and
121). Pure.

Rounds run only inside experiments (note 121). In the stack a prompt, harness or environment
layer runs its learner in the learn service, and the environment layer's search runs in the
envsearch app's environment, which control's image must name. A run that needs either is
refused at submission when the stack lacks it, so nothing is queued that cannot run.
"""

from collections.abc import Iterable
from typing import Final

from habitat_core.lab import LabSpec

NO_LEARN: Final = (
    "a layers run's rounds need the learn app's service, which this stack's services "
    "(HABITAT_SERVICES) do not name; run it with `habitat up` outside compose (note 072)"
)
NO_ENVSEARCH: Final = (
    "an environment layer's search needs the envsearch app's environment, which this image "
    "does not name in HABITAT_ENVSEARCH_PYTHON (note 100); run it with `habitat up` outside "
    "compose"
)


def learns(spec: LabSpec) -> bool:
    """Whether a layers run starts a learner: a prompt, harness or environment layer."""
    layers = spec.layers
    return any(layer is not None for layer in (layers.prompt, layers.harness, layers.environment))


def stack_refusal(specs: Iterable[LabSpec], *, learn: bool, envsearch: bool) -> str | None:
    """Why the stack cannot run these layers runs; none when it can (B121.4)."""
    chosen = tuple(specs)
    if not learn and any(learns(s) for s in chosen):
        return NO_LEARN
    if not envsearch and any(s.layers.environment is not None for s in chosen):
        return NO_ENVSEARCH
    return None
