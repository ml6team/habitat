"""The library's reward basis, gold calls and SQL assertions as an `EvaluationSuite`.

The basis is `DB` and `SQL_ASSERTION`. `DB` is not a pack grader: the grader app compares
the replayed digest with gold's (note 014). `SQL_ASSERTION` runs each task's queries on a
read-only copy of the final state.
"""

from typing import Final

from habitat_core.domain import Check, EnvState, ToolCall, Trajectory
from habitat_sdk.protocols import GraderKind

from habitat_pack_library import store
from habitat_pack_library.core.grading import unmet
from habitat_pack_library.core.tasks import BASIS, task
from habitat_pack_library.pack import DOMAIN, PACK, LibraryEnvironment

SQL_ASSERTION: Final = "SQL_ASSERTION"


class SqlAssertionGrader:
    name: str = SQL_ASSERTION
    kind: GraderKind = "state"

    def verify(
        self,
        task_id: str,
        final_state: EnvState,
        trajectory: Trajectory,  # noqa: ARG002 - a state check reads only the state
    ) -> Check:
        assertions = task(task_id).assertions
        observed = store.scalars(final_state.content, tuple(a.query for a in assertions))
        failures = unmet(assertions, observed)
        return Check(name=SQL_ASSERTION, passed=not failures, detail="; ".join(failures))


class LibrarySuite:
    name: str = PACK
    domain: str = DOMAIN

    def __init__(self) -> None:
        self._graders = (SqlAssertionGrader(),)

    def basis(self, task_id: str) -> tuple[str, ...]:
        task(task_id)
        return BASIS

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        return task(task_id).gold

    def graders(self) -> tuple[SqlAssertionGrader, ...]:
        return self._graders


def evaluation(pack: LibraryEnvironment) -> LibrarySuite:
    if pack.name != PACK:
        raise ValueError(f"the library's suite needs the library pack, not {pack.name!r}")
    return LibrarySuite()
