"""Banking's retrieval variants as a session choice (design note 041, B041.16). Under `tau`."""

from pathlib import Path

import pytest
from habitat_sdk.protocols import Retrievable

from habitat_pack_tau import environment, evaluation
from habitat_pack_tau.load import OFFLINE_RETRIEVAL

pytestmark = pytest.mark.tau


def test_banking_offers_its_offline_variants_and_the_others_none(tau_data_dir: Path) -> None:
    banking = environment("banking_knowledge", {})
    assert isinstance(banking, Retrievable)
    assert banking.retrievals() == OFFLINE_RETRIEVAL
    assert environment("retail", {}).retrievals() == ()
    with pytest.raises(ValueError, match="no retrieval variant"):
        environment("retail", {}).with_retrieval("bm25")


def test_a_variant_changes_the_search_tools_never_the_verified_state(tau_data_dir: Path) -> None:
    base = environment("banking_knowledge", {})  # bm25_grep, the workspace default
    variant = base.with_retrieval("bm25")
    names = {t.name for t in variant.tools("task_002")}
    assert "KB_search" in names
    assert "grep" not in names
    assert "grep" in {t.name for t in base.tools("task_002")}
    assert variant.reset("task_002", 0).digest == base.reset("task_002", 0).digest
    assert evaluation(variant).gold("task_002") == evaluation(base).gold("task_002")
