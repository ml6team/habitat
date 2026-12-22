"""The model frontier's spec and the pure parts of its run (design note 106): the loader's
structural problems, the workspace's and profile's (B106.1), the draw, the arms' model choice
(B106.10), the batch's estimate and the stop."""

from typing import Any

import pytest

from habitat_core.events import FrontierBatchPlayed
from habitat_core.frontier import Elimination
from habitat_core.frontier_spec import (
    BASELINE,
    FrontierSpec,
    RoleRun,
    arm_outcomes,
    arms_of,
    draw_digest,
    episode_estimate,
    fits,
    frontier_problems,
    frontier_roles,
    frontier_run_name,
    load_frontier_spec,
    model_choice,
    next_stop,
    selection_order,
)
from habitat_core.lab_types import SpendTotal
from habitat_core.problems import Problems
from habitat_core.study_types import FrontierOutcome
from habitat_core.workspace import AgentManifest

FILE = "experiments/frontier-retail.yaml"
GUS = AgentManifest(
    version=0,
    id="gus",
    name="Gus",
    role_card="Retail.",
    badges=("retail",),
    harness="habitat.dspy_react",
    modules=("triage", "resolve"),
)
OPTIONS = ("lite-low", "lite-high", "flash-low", "flash-medium")


def data(**changes: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "version": 0,
        "kind": "frontier",
        "agent": "gus",
        "department": "retail",
        "roles": [{"role": "resolve", "options": ["lite-low", "lite-high", "flash-low"]}],
        "batch": 6,
        "budget": {"eur": 2.0, "usd_per_eur": 1.10, "rate_date": "2026-10-15"},
        "seeds": [0],
    }
    found.update(changes)
    return found


def spec(**changes: Any) -> FrontierSpec:
    found = load_frontier_spec(data(**changes), FILE)
    assert isinstance(found, FrontierSpec), found
    return found


def problems(**changes: Any) -> Problems:
    found = load_frontier_spec(data(**changes), FILE)
    assert isinstance(found, tuple), found
    assert all(p.file == FILE for p in found)
    return found


# --- The loader: structure only -------------------------------------------------------------


def test_a_spec_loads_with_its_defaults() -> None:
    found = load_frontier_spec({k: v for k, v in data().items() if k != "batch"}, FILE)
    assert isinstance(found, FrontierSpec), found
    assert found.batch == 6
    assert found.budget.headroom == 0.1
    assert found.budget.usd == pytest.approx(2.2)
    assert [r.role for r in found.roles] == ["resolve"]


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"kind": "layers"}, "kind"),
        ({"version": 1}, "version"),
        ({"roles": []}, "roles"),
        ({"batch": 0}, "batch"),
        ({"budget": {"eur": 0}}, "budget"),
        ({"seeds": []}, "seeds"),
        ({"roles": [{"role": "resolve", "options": []}]}, "roles"),
        ({"surprise": True}, "surprise"),
    ],
)
def test_a_malformed_spec_is_refused_naming_the_field(changes: dict[str, Any], path: str) -> None:
    found = problems(**changes)
    assert any((p.path or "").split(".")[0] == path for p in found), found


def test_a_role_named_twice_is_refused() -> None:
    twice = [{"role": "resolve", "options": ["lite-low"]}, {"role": "resolve", "options": ["x"]}]
    found = problems(roles=twice)
    assert any("resolve" in p.message for p in found), found


def test_an_option_named_twice_or_named_baseline_is_refused() -> None:
    assert problems(roles=[{"role": "resolve", "options": ["lite-low", "lite-low"]}])
    found = problems(roles=[{"role": "resolve", "options": [BASELINE]}])
    assert any(BASELINE in p.message for p in found), found


# --- B106.1: against the workspace and the profile ------------------------------------------


def test_a_spec_the_workspace_and_profile_hold_has_no_problem() -> None:
    assert frontier_problems(spec(), FILE, agent=GUS, options=OPTIONS) == ()


def test_a_module_the_agent_lacks_is_refused_naming_it() -> None:
    found = frontier_problems(
        spec(roles=[{"role": "planner", "options": ["lite-low"]}]), FILE, agent=GUS, options=OPTIONS
    )
    assert [p.path for p in found] == ["roles.0.role"]
    assert "'planner'" in found[0].message


def test_an_option_the_profile_does_not_declare_is_refused_naming_it() -> None:
    found = frontier_problems(
        spec(roles=[{"role": "resolve", "options": ["lite-low", "giant"]}]),
        FILE,
        agent=GUS,
        options=OPTIONS,
    )
    assert [p.path for p in found] == ["roles.0.options"]
    assert "'giant'" in found[0].message


def test_an_unknown_agent_a_department_without_badge_and_an_unpriced_role_are_refused() -> None:
    assert [p.path for p in frontier_problems(spec(), FILE, agent=None, options=OPTIONS)] == [
        "agent"
    ]
    found = frontier_problems(spec(department="airline"), FILE, agent=GUS, options=OPTIONS)
    assert [p.path for p in found] == ["department"]
    found = frontier_problems(
        spec(), FILE, agent=GUS, options=OPTIONS, unpriced=("agent.gus.resolve@flash-low",)
    )
    assert [p.path for p in found] == ["budget.eur"]
    assert "agent.gus.resolve@flash-low" in found[0].message


def test_the_roles_a_run_calls_are_every_module_each_searched_option_and_the_customer() -> None:
    assert frontier_roles(spec(), GUS) == (
        "agent.gus.triage",
        "agent.gus.resolve",
        "agent.gus.resolve@lite-low",
        "agent.gus.resolve@lite-high",
        "agent.gus.resolve@flash-low",
        "customer.retail",
    )


# --- The draw ---------------------------------------------------------------------------------

TASKS = tuple(str(n) for n in (7, 8, 16, 19, 35, 44, 67, 69, 72, 73, 82, 89, 104, 106, 110))


def test_the_selection_order_is_a_permutation_fixed_by_the_seed() -> None:
    first = selection_order(TASKS, seed=0, department="retail")
    assert sorted(first) == sorted(TASKS)
    assert selection_order(reversed(TASKS), seed=0, department="retail") == first
    assert selection_order(TASKS, seed=1, department="retail") != first


def test_the_draw_digest_names_the_lock_and_the_order() -> None:
    ordered = selection_order(TASKS, seed=0, department="retail")
    digest = draw_digest(ordered, lock="sha256:a", department="retail", seed=0, batch=6)
    assert digest.startswith("sha256:")
    assert digest == draw_digest(ordered, lock="sha256:a", department="retail", seed=0, batch=6)
    assert digest != draw_digest(ordered, lock="sha256:b", department="retail", seed=0, batch=6)
    swapped = (ordered[1], ordered[0], *ordered[2:])
    assert digest != draw_digest(swapped, lock="sha256:a", department="retail", seed=0, batch=6)


def test_the_run_is_named_as_an_experiment_arm() -> None:
    assert frontier_run_name("frontier-retail", 2) == "exp-frontier-retail-frontier-s2"


# --- B106.10: the arms' model choice ---------------------------------------------------------


def test_the_arms_are_the_baseline_then_the_options() -> None:
    assert arms_of(spec().roles[0]) == (BASELINE, "lite-low", "lite-high", "flash-low")


def test_a_later_role_runs_on_the_earlier_picks_and_later_roles_on_the_profile() -> None:
    two = spec(
        roles=[
            {"role": "triage", "options": ["lite-low", "flash-low"]},
            {"role": "resolve", "options": ["lite-low", "flash-low"]},
        ]
    )
    assert model_choice(two, 0, "lite-low", {}) == {"triage": "lite-low"}
    assert model_choice(two, 0, BASELINE, {}) == {}
    assert model_choice(two, 1, "lite-low", {"triage": "flash-low"}) == {
        "triage": "flash-low",
        "resolve": "lite-low",
    }
    assert model_choice(two, 1, BASELINE, {"triage": BASELINE}) == {}


# --- The estimate, the stop and the pick's inputs ----------------------------------------------


def outcome(arm: str, task: str, passed: bool, cost: float | None, handoffs: int = 0) -> Any:
    return FrontierOutcome(
        arm=arm, task_id=task, episode_id=f"{arm}-{task}", passed=passed, cost_usd=cost,
        handoffs=handoffs,
    )  # fmt: skip


def batch(index: int, outcomes: list[FrontierOutcome], usd: float) -> FrontierBatchPlayed:
    return FrontierBatchPlayed(
        role="resolve", batch=index, outcomes=tuple(outcomes), spend=SpendTotal(usd=usd)
    )


def test_the_episode_estimate_is_the_prior_until_episodes_are_measured() -> None:
    assert episode_estimate((), 0.08) == 0.08
    played = RoleRun(
        role="resolve",
        batches=(batch(0, [outcome("a", "1", True, 0.01), outcome("b", "1", False, 0.03)], 0.06),),
    )
    assert episode_estimate((played,), 0.08) == pytest.approx(0.03)


def test_a_batch_fits_when_spend_and_estimate_hold_with_the_headroom() -> None:
    budget = spec().budget  # 2.2 dollars, 10% headroom: 2.0 dollars usable
    assert fits(1.0, 1.0, budget)
    assert not fits(1.0, 1.01, budget)


def test_the_search_stops_on_one_arm_a_settled_frontier_or_no_tasks() -> None:
    settled = Elimination(probabilities={"a": 1.0, "b": 0.0}, survivors=("a", "b"), drops=())
    uncertain = Elimination(probabilities={"a": 1.0, "b": 0.5}, survivors=("a", "b"), drops=())
    assert next_stop(survivors=2, last=None, remaining=6) is None
    assert next_stop(survivors=2, last=None, remaining=0) == "tasks"
    assert next_stop(survivors=1, last=settled, remaining=6) == "one_arm"
    assert next_stop(survivors=2, last=settled, remaining=6) == "settled"
    assert next_stop(survivors=2, last=uncertain, remaining=6) is None
    assert next_stop(survivors=2, last=uncertain, remaining=0) == "tasks"


def test_an_arms_outcome_is_its_posterior_success_and_its_mean_cost_in_euros() -> None:
    played = RoleRun(
        role="resolve",
        batches=(
            batch(
                0,
                [
                    outcome("a", "1", True, 0.011, 1),
                    outcome("a", "2", True, 0.033),
                    outcome("b", "1", False, None),
                    outcome("b", "2", False, None),
                ],
                0.05,
            ),
        ),
    )
    a, b = arm_outcomes(played, ("a", "b"), usd_per_eur=1.1)
    assert (a.arm, a.success, a.cost, a.handoffs) == (
        "a",
        pytest.approx(0.75),
        pytest.approx(0.02),
        0.5,
    )
    assert (b.arm, b.success, b.cost) == ("b", pytest.approx(0.25), 0.0)
