"""Loading the runtime's workspace: packs, departments and the split lock (note 013)."""

import json
from pathlib import Path

import yaml
from habitat_core.problems import Problem, Problems
from habitat_core.reward import RewardPolicy
from habitat_core.splits import LOCK_FILE, SplitLock
from habitat_sdk.packs import Importer, load_environments
from habitat_sdk.workspace import load_workspace
from pydantic import ValidationError

from habitat_env.shell.components import ComponentHost
from habitat_env.shell.runtime import Runtime

REWARD_FILE = "reward.yaml"


def load_runtime(
    root: Path,
    sealed_token: str | None,
    importer: Importer | None = None,
    *,
    components: ComponentHost | None = None,
    allow_exposed: bool = False,
    gateway_token: str | None = None,
) -> Runtime | Problems:
    workspace = load_workspace(root)
    if isinstance(workspace, tuple):
        return workspace
    departments = (
        load_environments(root, workspace, importer)
        if importer is not None
        else load_environments(root, workspace)
    )
    if isinstance(departments, tuple):
        return departments
    lock_path = root / workspace.habitat.constitution / LOCK_FILE
    lock: SplitLock | None = None
    if lock_path.is_file():
        try:
            lock = SplitLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))
        except (ValueError, ValidationError) as error:
            return (Problem(code="invalid_lock", message=str(error)[:300], file=LOCK_FILE),)
    reward_path = root / workspace.habitat.constitution / REWARD_FILE
    reward = RewardPolicy(version=0)
    if reward_path.is_file():
        try:
            reward = RewardPolicy.model_validate(
                yaml.safe_load(reward_path.read_text(encoding="utf-8"))
            )
        except (ValueError, yaml.YAMLError, ValidationError) as error:
            return (Problem(code="invalid_reward", message=str(error)[:300], file=REWARD_FILE),)
    return Runtime(
        departments,
        lock,
        sealed_token,
        components,
        allow_exposed,
        gateway_token,
        handoff_tools=frozenset(reward.handoff_tools),
    )
