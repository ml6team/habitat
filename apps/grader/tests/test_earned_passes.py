"""Design note 132 §5 (B132.5): read-only tasks gate on what the customer was told, and an
unwarranted handoff fails a task whose gold writes nothing."""

from habitat_core.domain import Check, ToolCall, Verdict

from habitat_grader.core.grading import HANDOFF, handed_over_unwarranted
from habitat_grader.core.verdict import GateBasis, Graded, grade
from habitat_grader.shell.replay import gated_basis


class Suite:
    """A suite with τ's per-task basis and what each task must communicate."""

    name = "fake"

    def __init__(self, info: dict[str, tuple[str, ...]], basis: tuple[str, ...]) -> None:
        self.info = info
        self._basis = basis

    def basis(self, task_id: str) -> tuple[str, ...]:
        return self._basis

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        return ()

    def graders(self) -> tuple[()]:
        return ()

    def communicate_info(self, task_id: str) -> tuple[str, ...]:
        return self.info.get(task_id, ())


ON = GateBasis(per_task=True, communicate_info=True, unwarranted_handoff=True)
OFF = GateBasis(per_task=True)
SUITE = Suite({"67": ("829.43",)}, ("DB", "NL_ASSERTION"))


def test_communicate_gates_where_the_task_names_what_to_tell() -> None:
    assert gated_basis(SUITE, "67", ON) == ("DB", "NL_ASSERTION", "COMMUNICATE")  # type: ignore[arg-type]


def test_a_task_with_nothing_to_tell_keeps_its_basis() -> None:
    assert gated_basis(SUITE, "105", ON) == ("DB", "NL_ASSERTION")  # type: ignore[arg-type]


def test_without_the_switch_the_basis_is_taus() -> None:
    assert gated_basis(SUITE, "67", OFF) == ("DB", "NL_ASSERTION")  # type: ignore[arg-type]


def test_an_untold_total_fails_a_read_only_task() -> None:
    checks = (
        Check(name="DB", passed=True),
        Check(name="COMMUNICATE", passed=False, detail="829.43"),
    )
    graded = grade(checks, gated_basis(SUITE, "67", ON), ON)  # type: ignore[arg-type]
    assert isinstance(graded, Graded)
    assert not graded.verdict.passed


def test_an_unwarranted_handoff_fails_and_keeps_every_check() -> None:
    verdict = Verdict(passed=True, basis=("DB",), checks=(Check(name="DB", passed=True),))
    failed = handed_over_unwarranted(verdict)
    assert not failed.passed
    assert failed.basis == (HANDOFF, "DB")
    assert [c.name for c in failed.checks] == [HANDOFF, "DB"]
