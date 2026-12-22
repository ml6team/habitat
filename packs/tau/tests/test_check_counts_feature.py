"""Step definitions for features/check_counts.feature (design note 175, A1 and A2). Needs the
τ clone."""

# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from habitat_core.domain import Check, EnvState, TaskRef, Trajectory
from pytest_bdd import given, parsers, scenarios, then, when

pytestmark = pytest.mark.tau

scenarios("check_counts.feature")

DOMAINS = ("retail", "telecom", "airline")
PARTS = {
    "env assertions": "env_assertions",
    "gold actions": "actions",
    "items to tell": "communicate_info",
}


@pytest.fixture(scope="module")
def packs(tau_data_dir: Path) -> dict[str, Any]:
    from habitat_pack_tau import environment

    return {d: environment(d, {}) for d in DOMAINS}


@dataclass
class Ctx:
    domain: str = ""
    task_id: str = ""
    checks: dict[str, Check] = field(default_factory=dict)
    # Every check of a whole play: (task, check, τ's own reward for it was 1).
    played: list[tuple[str, Check, bool]] = field(default_factory=list)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _parts(task: Any, name: str) -> list[Any]:
    criteria = task.evaluation_criteria
    return list(getattr(criteria, name, None) or []) if criteria is not None else []


def _play(pack: Any, task_id: str, drop_last: bool) -> tuple[EnvState, Trajectory]:
    from habitat_pack_tau import evaluation

    suite = evaluation(pack)
    calls = suite.gold(task_id)
    if drop_last:
        calls = calls[:-1]
    state: EnvState = pack.reset(task_id, 0)
    turns: list[Any] = []
    for call in calls:
        stepped = pack.step(state, call)
        turns.extend((call, stepped.result))
        state = stepped.state
    ref = TaskRef(id=task_id, department=pack.domain, split="train")
    return state, Trajectory(task=ref, turns=tuple(turns))


def _checked(pack: Any, task_id: str, drop_last: bool) -> dict[str, Check]:
    from habitat_pack_tau import evaluation

    state, trajectory = _play(pack, task_id, drop_last)
    return {g.name: g.verify(task_id, state, trajectory) for g in evaluation(pack).graders()}


def _rewards(pack: Any, task_id: str, drop_last: bool) -> dict[str, bool]:
    """τ's own reward for each component, from τ's evaluators, not the pack's checks."""
    from tau2.evaluator.evaluator_action import ActionEvaluator
    from tau2.evaluator.evaluator_communicate import CommunicateEvaluator

    from habitat_pack_tau import load
    from habitat_pack_tau.convert import to_tau_messages
    from habitat_pack_tau.suite import SUBSTRING

    task = pack.task(task_id)
    state, trajectory = _play(pack, task_id, drop_last)
    messages = to_tau_messages(trajectory.turns)
    env = pack.live(state)
    assertions = _parts(task, "env_assertions")
    types = load.tool_types(load.new_environment(pack.domain, task, pack.retrieval))
    action = ActionEvaluator.calculate_reward(task=task, full_trajectory=messages, tool_types=types)
    told = CommunicateEvaluator.calculate_reward(
        task=task, full_trajectory=messages, scoring=SUBSTRING
    )
    return {
        "ENV_ASSERTION": all(
            env.run_env_assertion(a, raise_assertion_error=False) for a in assertions
        ),
        "ACTION": action.reward == 1.0,
        "COMMUNICATE": told.reward == 1.0,
    }


@given(parsers.parse("the first {domain} catalogue task with no {parts}"))
def task_without(ctx: Ctx, packs: dict[str, Any], domain: str, parts: str) -> None:
    pack = packs[domain]
    ctx.domain = domain
    ctx.task_id = next(t.id for t in pack.catalogue() if not _parts(pack.task(t.id), PARTS[parts]))


@given("the first telecom catalogue task with 3 env assertions and 3 different gold actions")
def three_and_three(ctx: Ctx, packs: dict[str, Any]) -> None:
    pack = packs["telecom"]
    ctx.domain = "telecom"

    def fits(task: Any) -> bool:
        actions = _parts(task, "actions")
        names = {(a.name, str(sorted(a.arguments.items()))) for a in actions}
        return len(_parts(task, "env_assertions")) == 3 and len(actions) == len(names) == 3

    ctx.task_id = next(t.id for t in pack.catalogue() if fits(pack.task(t.id)))


@when("its gold is played and the pack checks it")
def whole(ctx: Ctx, packs: dict[str, Any]) -> None:
    ctx.checks = _checked(packs[ctx.domain], ctx.task_id, drop_last=False)


@when("its gold is played without its last gold call and the pack checks it")
def short(ctx: Ctx, packs: dict[str, Any]) -> None:
    ctx.checks = _checked(packs[ctx.domain], ctx.task_id, drop_last=True)


@then(parsers.parse("its {component} check holds no counts"))
def no_counts(ctx: Ctx, component: str) -> None:
    check = ctx.checks[component]
    assert (check.met, check.total) == (None, None), check
    assert set(check.model_dump(mode="json")) == {"name", "passed", "detail"}


@then(parsers.parse("its {component} check reads {met:d} of {total:d}"))
def reads(ctx: Ctx, component: str, met: int, total: int) -> None:
    check = ctx.checks[component]
    assert (check.met, check.total) == (met, total), check
    assert check.passed is (met == total)


@when(
    parsers.parse(
        "every {domain} catalogue task is played with its gold, whole and without its last "
        "gold call, and the pack checks it"
    )
)
def every(ctx: Ctx, packs: dict[str, Any], domain: str) -> None:
    pack = packs[domain]
    for info in pack.catalogue():
        for drop_last in (False, True):
            rewards = _rewards(pack, info.id, drop_last)
            for name, check in _checked(pack, info.id, drop_last).items():
                ctx.played.append((info.id, check, rewards[name]))


@then("every check with counts passed exactly when its met equals its total")
def consistent(ctx: Ctx) -> None:
    counted = [(task, c) for task, c, _ in ctx.played if c.total is not None]
    assert counted
    assert [(t, c) for t, c in counted if c.passed is not (c.met == c.total)] == []


@then("every check passed exactly when τ's own reward for it is 1")
def unchanged(ctx: Ctx) -> None:
    assert [(t, c, r) for t, c, r in ctx.played if c.passed is not r] == []
