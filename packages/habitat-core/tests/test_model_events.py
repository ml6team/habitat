"""The owned model layer's events in a log recorded before note 121 removed the layer (design
notes 044, 045 and 121): they still load and check the same way. Ids are literal, as a
recorded log holds them."""

from habitat_core.events import AdapterTrained, ArtefactRegistered, TriageDecided
from habitat_core.gate import ArmSummary, PairedSummary, SealedEvidence
from habitat_core.registry import registry
from habitat_core.state import check
from tests.factories import add
from tests.registry_logs import SYSTEM, started

MODEL_KIND = "model"
SEED = "sha256:" + "1" * 64
OWNED = "sha256:" + "2" * 64
ADAPTER = "sha256:" + "3" * 64


def decision(route: str) -> TriageDecided:
    return TriageDecided(
        agent="ava",
        department="retail",
        task_id="1",
        split="train",
        seed=0,
        route=route,
        backend="rented",
        label="cancel_order",
        correct=True,
        purpose="collect",
        round="model-1",
        tokens=120,
    )


def trained(route: str) -> AdapterTrained:
    return AdapterTrained(
        agent="ava",
        module="triage",
        route=route,
        adapter=ADAPTER,
        base_model="Qwen/Qwen3-0.6B",
        revision="r",
        round="model-1",
        examples=8,
        held_out=2,
        loss=(2.1, 1.4, 0.9),
        held_out_accuracy=0.5,
        steps=3,
        seconds=12.5,
        device="mps",
    )


def test_a_decision_on_an_unregistered_route_is_a_problem() -> None:
    log = add(started(), decision(SEED), SYSTEM)
    assert [p.code for p in check(log)] == ["unknown_artefact"]


def test_decisions_and_adapters_on_registered_routes_pass_the_check() -> None:
    log = started()
    for route in (SEED, OWNED):
        log = add(
            log,
            ArtefactRegistered(artefact_id=route, kind=MODEL_KIND, level=0, parents=()),
            SYSTEM,
        )
    log = add(log, decision(SEED), SYSTEM)
    log = add(log, trained(OWNED), SYSTEM)
    assert check(log) == ()
    assert {a.kind for a in registry(log).artefacts} == {MODEL_KIND}


def test_sealed_evidence_without_triage_keeps_its_shape() -> None:
    """B044.11: the optional field is absent when unset, so recorded decisions keep their hash."""
    arm = ArmSummary(rate=0.5, handoff_rate=0.0, tokens=0, episodes=2, alarms=0)
    pooled = PairedSummary(
        n=1, repeats=1, confidence=0.95, candidate=arm, incumbent=arm, diff=0, low=-1, high=1,
        excluded=0,
    )  # fmt: skip
    plain = SealedEvidence(pooled=pooled, departments=())
    assert "triage" not in plain.model_dump(mode="json")
    assert plain.model_copy(update={"triage": pooled}).model_dump(mode="json")["triage"] == (
        pooled.model_dump(mode="json")
    )


def test_fields_added_after_the_first_live_round_are_omitted_when_unset() -> None:
    """Recorded decisions and adapters keep their hash (note 045 and 046, amended)."""
    plain = decision("sha256:x").model_dump(mode="json")
    assert "temperature" not in plain
    assert "sample" not in plain
    sampled = decision("sha256:x").model_copy(update={"temperature": 0.8, "sample": 2})
    assert sampled.model_dump(mode="json")["sample"] == 2
    trained_plain = trained("sha256:x").model_dump(mode="json")
    assert "base_held_out_accuracy" not in trained_plain
    assert "best_step" not in trained_plain
