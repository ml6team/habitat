# pyright: reportMissingTypeStubs=false
"""Load τ's domains and build their environments the way τ runs them live (spike 02).

The environment runtime and the grader both build environments here, so a task's
retrieval variant and read-log allow-list, which change banking's database hash, are
always the same on both sides.
"""

import re
from collections.abc import Container, Iterable, Mapping, Sequence
from typing import Final, cast

from tau2.data_model.message import AssistantMessage, Message, ToolCall, UserMessage
from tau2.data_model.tasks import Action, Task
from tau2.environment.environment import Environment
from tau2.environment.toolkit import ToolType, get_tool_types
from tau2.registry import registry

DOMAINS: Final = ("retail", "telecom", "airline", "banking_knowledge")
BASE_SPLIT: Final = "base"
# Banking retrieval variants that run offline: no embedding key, no host shell (spike 02 §6).
OFFLINE_RETRIEVAL: Final = ("bm25", "bm25_grep", "grep_only", "full_kb", "no_knowledge")
DEFAULT_RETRIEVAL: Final = "bm25_grep"
# Design note 104: a τ telecom task's case type is its id's leading bracket.
CASE_TYPE: Final = re.compile(r"^\[([^\]]+)\]")


def load_tasks(domain: str) -> tuple[Task, ...]:
    """The domain's base tasks. τ's loaders default to "base"; banking has no splits."""
    return tuple(registry.get_tasks_loader(domain)(BASE_SPLIT))


def split_file(domain: str) -> Mapping[str, Sequence[str]]:
    """τ's split file for the domain: set name to task ids; empty where τ has none."""
    try:
        loader = registry.get_task_splits_loader(domain)
    except (KeyError, ValueError):
        return {}
    return loader() if loader is not None else {}


def native_splits(domain: str) -> dict[str, str]:
    """Task id to "train" or "test" from τ's own split file; empty where τ has none."""
    splits = split_file(domain)
    return {task_id: split for split in ("train", "test") for task_id in splits.get(split, [])}


def task_sets(domain: str) -> tuple[str, ...]:
    """The domain's task sets, base first (design note 104): the names τ's split file
    declares, which are the names its tasks loader accepts. A domain without a split file
    (banking) has its base set only: its loader ignores the name it is given."""
    return tuple(dict.fromkeys((BASE_SPLIT, *split_file(domain))))


def task_set(domain: str, name: str) -> tuple[Task, ...]:
    """One of the domain's task sets; a set the domain does not have is refused naming it."""
    sets = task_sets(domain)
    if name not in sets:
        raise ValueError(f"{domain} has no task set {name!r}; its sets: {', '.join(sets)}")
    return tuple(registry.get_tasks_loader(domain)(name))


def case_type(domain: str, task_id: str) -> str:
    """A task's case type (design note 104): a τ telecom id's leading bracket, so
    "[mms_issue]..." is "mms_issue"; a domain whose ids have none has one, its own name."""
    found = CASE_TYPE.match(task_id)
    return found.group(1) if found else domain


def outside(
    domain: str, task_ids: Iterable[str], catalogue: Container[str]
) -> tuple[tuple[str, str], ...]:
    """A set's tasks outside the catalogue as (id, case type) pairs, in the set's order."""
    return tuple(
        (task_id, case_type(domain, task_id)) for task_id in task_ids if task_id not in catalogue
    )


def task_basis(task: Task) -> tuple[str, ...]:
    criteria = task.evaluation_criteria
    return tuple(r.value for r in criteria.reward_basis) if criteria else ()


def arguments(action: Action) -> dict[str, object]:
    """An action's arguments; τ types them as a bare dict."""
    return cast(dict[str, object], action.model_dump()["arguments"])


def read_log_allowlist(task: Task) -> frozenset[str]:
    """Banking's discoverable read tools whose calls the gold trajectory logs.

    Mirrors `tau2.runner.build._derive_read_log_allowlist`; a test checks they agree.
    """
    actions = task.evaluation_criteria.actions if task.evaluation_criteria else None
    names = (
        arguments(action).get("agent_tool_name")
        for action in actions or ()
        if action.name == "call_discoverable_agent_tool"
    )
    return frozenset(str(name) for name in names if name)


def env_kwargs(domain: str, task: Task, retrieval: str = DEFAULT_RETRIEVAL) -> dict[str, object]:
    if domain == "banking_knowledge":
        return {"retrieval_variant": retrieval, "read_log_allowlist": set(read_log_allowlist(task))}
    return {}


def initial_history(task: Task) -> list[Message]:
    state = task.initial_state
    return list(state.message_history or []) if state else []


def new_environment(domain: str, task: Task, retrieval: str = DEFAULT_RETRIEVAL) -> Environment:
    return registry.get_env_constructor(domain)(**env_kwargs(domain, task, retrieval))


def initialise(env: Environment, task: Task, history: Sequence[Message]) -> Environment:
    """Apply the task's initial data and actions, then replay `history` strictly."""
    state = task.initial_state
    env.set_state(
        initialization_data=state.initialization_data if state else None,
        initialization_actions=state.initialization_actions if state else None,
        message_history=list(history),
        strict=True,
    )
    return env


def fresh_environment(domain: str, task: Task, retrieval: str = DEFAULT_RETRIEVAL) -> Environment:
    return initialise(new_environment(domain, task, retrieval), task, initial_history(task))


def gold_calls(task: Task) -> tuple[ToolCall, ...]:
    actions = task.evaluation_criteria.actions if task.evaluation_criteria else None
    return tuple(
        ToolCall(id=f"gold-{i}", name=a.name, arguments=arguments(a), requestor=a.requestor)
        for i, a in enumerate(actions or ())
    )


def execute_live(env: Environment, calls: Sequence[ToolCall]) -> list[Message]:
    """Run calls through τ's live path; return the messages an episode records."""
    messages: list[Message] = []
    for call in calls:
        caller = (
            UserMessage(role="user", content=None, tool_calls=[call])
            if call.requestor == "user"
            else AssistantMessage(role="assistant", content=None, tool_calls=[call])
        )
        messages.extend((caller, env.get_response(call)))
    return messages


def state_digest(env: Environment) -> str:
    """τ's database hashes, agent side and customer side, as one digest."""
    return f"{env.get_db_hash() or '-'}/{env.get_user_db_hash() or '-'}"


def tool_types(env: Environment) -> dict[str, ToolType]:
    types: dict[str, ToolType] = {}
    for toolkit in (env.tools, env.user_tools):
        if toolkit is not None:
            types.update(get_tool_types(toolkit))
    return types
