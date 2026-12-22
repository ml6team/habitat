# pyright: reportMissingTypeStubs=false
"""Load τ's domains and replay episodes the way τ runs them live (design note 007, spike 02).

τ's own environment evaluator replays gold actions without the customer-state sync
that a live episode runs after every tool call, so it falsely fails 71 of 114
telecom gold replays on the database hash. Here every state the grader compares goes
through the live path, `Environment.get_response`, which syncs after each call:

- reported: the runtime's state after the episode's calls ran live;
- recorded: the recorded calls replayed on a fresh environment, through τ's own
  strict replay (`set_state`), which also checks each recorded result;
- gold: the gold actions run live on another fresh environment.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from habitat_core.domain import Check
from habitat_pack_tau.load import (
    DOMAINS,
    arguments,
    env_kwargs,
    execute_live,
    fresh_environment,
    gold_calls,
    initial_history,
    initialise,
    load_tasks,
    new_environment,
    read_log_allowlist,
    state_digest,
    task_basis,
    tool_types,
)
from habitat_pack_tau.suite import counted
from tau2.data_model.message import Message
from tau2.data_model.semantic_communication import CommunicateScorer, CommunicateScoring
from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment
from tau2.evaluator.evaluator_action import ActionEvaluator
from tau2.evaluator.evaluator_communicate import CommunicateEvaluator

# τ 2.0 judges communication with a model by default; the grader keeps τ 1.x's substring
# match, so no grade depends on a judge (decision 33).
SUBSTRING: Final = CommunicateScoring(scorer=CommunicateScorer.SUBSTRING, judge=None)

__all__ = [
    "BANKING_RETRIEVAL",
    "DOMAINS",
    "KNOWN_GOLD_ISSUES",
    "EpisodeReplay",
    "arguments",
    "component_checks",
    "env_kwargs",
    "execute_live",
    "fresh_environment",
    "gold_calls",
    "initial_history",
    "initialise",
    "load_tasks",
    "new_environment",
    "read_log_allowlist",
    "replay_gold_as_episode",
    "state_digest",
    "task_basis",
    "tool_types",
]

# Offline banking retrieval: BM25 and grep (spike 02, question 6). The τ pack owns the
# helpers that build environments, so the runtime and the grader always agree.
BANKING_RETRIEVAL: Final = "bm25_grep"
# Gold replays that do not verify, with the reason. Empty at v2.0.0 (as at v1.0.1): 375 of 375
# verify.
KNOWN_GOLD_ISSUES: Final[Mapping[tuple[str, str], str]] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class EpisodeReplay:
    """The grader's witnesses for one episode, as digests and component checks."""

    domain: str
    task_id: str
    task_basis: tuple[str, ...]
    recorded: str
    gold: str
    reported: str
    checks: tuple[Check, ...]


def component_checks(
    task: Task, recorded: Environment, trajectory: list[Message]
) -> tuple[Check, ...]:
    """τ's non-judge components other than DB, computed on the recorded replay."""
    criteria = task.evaluation_criteria
    assertions = (criteria.env_assertions or []) if criteria else []
    met = [recorded.run_env_assertion(a, raise_assertion_error=False) for a in assertions]
    unmet = [a.func_name for a, ok in zip(assertions, met, strict=True) if not ok]
    action = ActionEvaluator.calculate_reward(
        task=task, full_trajectory=trajectory, tool_types=tool_types(recorded)
    )
    communicate = CommunicateEvaluator.calculate_reward(
        task=task, full_trajectory=trajectory, scoring=SUBSTRING
    )
    # Design note 175 (A1): each with how many of its parts were met, as the pack's checks.
    return (
        counted("ENV_ASSERTION", not unmet, ", ".join(unmet), met),
        counted(
            "ACTION", action.reward == 1.0, "", [c.action_match for c in action.action_checks or []]
        ),
        counted(
            "COMMUNICATE",
            communicate.reward == 1.0,
            "",
            [c.met for c in communicate.communicate_checks or []],
        ),
    )


def replay_gold_as_episode(domain: str, task: Task) -> EpisodeReplay:
    """Play the gold actions as an episode, then take the grader's witnesses of it."""
    runtime = fresh_environment(domain, task)
    trajectory = [*initial_history(task), *execute_live(runtime, gold_calls(task))]
    recorded = initialise(new_environment(domain, task), task, trajectory)
    gold = fresh_environment(domain, task)
    execute_live(gold, gold_calls(task))
    return EpisodeReplay(
        domain=domain,
        task_id=task.id,
        task_basis=task_basis(task),
        recorded=state_digest(recorded),
        gold=state_digest(gold),
        reported=state_digest(runtime),
        checks=component_checks(task, recorded, trajectory),
    )
