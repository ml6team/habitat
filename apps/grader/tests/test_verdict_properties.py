"""Properties of the pure verdict and gate-basis functions (design note 007)."""

from habitat_core.domain import Check, TamperAlarm, Verdict
from hypothesis import assume, given
from hypothesis import strategies as st

from habitat_grader.core.verdict import (
    COMPONENTS,
    BasisRefused,
    GateBasis,
    Graded,
    decide_verdict,
    declare_gate_basis,
    grade,
)

digests = st.text(alphabet="0123456789abcdef", min_size=1, max_size=16)
gateable = st.sampled_from(("DB", "ENV_ASSERTION", "ACTION", "COMMUNICATE"))
explicit_bases = st.lists(gateable, min_size=1, max_size=4, unique=True)
component_results = st.dictionaries(st.sampled_from(COMPONENTS), st.booleans(), min_size=1)


def checks_of(results: dict[str, bool]) -> tuple[Check, ...]:
    return tuple(Check(name=name, passed=passed) for name, passed in results.items())


@given(digests)
def test_equal_hashes_pass_on_db(digest: str) -> None:
    assert decide_verdict(recorded=digest, gold=digest, reported=digest) == Verdict(
        passed=True, basis=("DB",)
    )


@given(digests, digests, digests)
def test_recorded_reported_mismatch_is_always_an_alarm(
    recorded: str, gold: str, reported: str
) -> None:
    assume(recorded != reported)
    assert decide_verdict(recorded=recorded, gold=gold, reported=reported) == TamperAlarm(
        recorded=recorded, reported=reported
    )


@given(digests, digests)
def test_without_tampering_the_verdict_is_hash_equality(recorded: str, gold: str) -> None:
    outcome = decide_verdict(recorded=recorded, gold=gold, reported=recorded)
    assert isinstance(outcome, Verdict)
    assert outcome.passed is (recorded == gold)


@given(st.lists(gateable, max_size=3))
def test_a_basis_with_the_judge_is_always_refused(others: list[str]) -> None:
    assert isinstance(declare_gate_basis([*others, "NL_ASSERTION"]), BasisRefused)


@given(explicit_bases, component_results)
def test_the_judge_never_changes_pass_or_fail(basis: list[str], results: dict[str, bool]) -> None:
    gate = declare_gate_basis(basis)
    assert isinstance(gate, GateBasis)
    task_basis = (*results, "NL_ASSERTION")
    met = grade(checks_of({**results, "NL_ASSERTION": True}), task_basis, gate)
    unmet = grade(checks_of({**results, "NL_ASSERTION": False}), task_basis, gate)
    assert type(met) is type(unmet)
    if isinstance(met, Graded) and isinstance(unmet, Graded):
        assert met.verdict.passed == unmet.verdict.passed


@given(explicit_bases, component_results)
def test_only_the_gate_basis_decides(basis: list[str], results: dict[str, bool]) -> None:
    gate = declare_gate_basis(basis)
    assert isinstance(gate, GateBasis)
    outcome = grade(checks_of(results), tuple(results), gate)
    if isinstance(outcome, Graded):
        assert outcome.verdict.passed is all(results.get(c, False) for c in basis)
        assert set(outcome.verdict.basis) == set(basis)


@given(explicit_bases, component_results)
def test_every_ungated_result_is_reported_once(basis: list[str], results: dict[str, bool]) -> None:
    gate = declare_gate_basis(basis)
    assert isinstance(gate, GateBasis)
    outcome = grade(checks_of(results), tuple(results), gate)
    assert isinstance(outcome, Graded)
    reported = [c.name for c in outcome.reported]
    assert sorted(reported) == sorted(name for name in results if name not in basis)


@given(component_results)
def test_per_task_basis_gates_on_the_task_basis_without_the_judge(
    results: dict[str, bool],
) -> None:
    gate = declare_gate_basis("task")
    assert isinstance(gate, GateBasis)
    task_basis = tuple(results)
    gated = [c for c in task_basis if c != "NL_ASSERTION"]
    outcome = grade(checks_of(results), task_basis, gate)
    if gated:
        assert isinstance(outcome, Graded)
        assert outcome.verdict.passed is all(results[c] for c in gated)
    else:
        assert not isinstance(outcome, Graded)


def test_a_missing_gated_component_fails_closed() -> None:
    gate = declare_gate_basis(["DB", "ACTION"])
    assert isinstance(gate, GateBasis)
    outcome = grade((Check(name="DB", passed=True),), ("DB", "ACTION"), gate)
    assert isinstance(outcome, Graded)
    assert outcome.verdict.passed is False


def test_unknown_and_empty_bases_are_refused() -> None:
    assert isinstance(declare_gate_basis(["DB", "VIBES"]), BasisRefused)
    assert isinstance(declare_gate_basis([]), BasisRefused)
