"""The reference workspace declares a gate basis the grader accepts (design note 007)."""

from pathlib import Path

import yaml

from habitat_grader.core.verdict import GateBasis, declare_gate_basis

GRADING = Path(__file__).parents[3] / "examples" / "commerce-demo" / "constitution" / "grading.yaml"


def test_reference_gate_basis_is_accepted() -> None:
    grading = yaml.safe_load(GRADING.read_text(encoding="utf-8"))
    assert grading["version"] == 0
    assert declare_gate_basis(grading["gate_basis"]) == GateBasis(per_task=True)
