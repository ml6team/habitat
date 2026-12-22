"""The grader's view of a workspace: packs, suites and the constitution (note 014).

Loading refuses a gate basis the constitution cannot enforce (B014.5): one that names a
judge-scored check, or a check no grader produces.
"""

import importlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import yaml
from habitat_core.gate import GatePolicy
from habitat_core.judging import JudgeRubrics
from habitat_core.problems import Problem, Problems
from habitat_core.reward import RewardPolicy
from habitat_core.splits import LOCK_FILE, SPLIT_FILE, SplitLock, SplitPolicy
from habitat_core.survey import Survey
from habitat_core.workspace import Workspace
from habitat_sdk.packs import Importer, load_environments
from habitat_sdk.protocols import EnvironmentPack, EvaluationSuite, PackModule
from habitat_sdk.workspace import load_workspace
from pydantic import BaseModel, ValidationError

from habitat_grader.core.baselines import BaselinesFile, FloorLock, HacksFile
from habitat_grader.core.verdict import BasisRefused, GateBasis, declare_gate_basis
from habitat_grader.shell.judging import read_rubrics, read_survey

GRADING_FILE = "grading.yaml"
BASELINES_FILE = "baselines.yaml"
FLOOR_FILE = "baselines.lock.json"
GATE_FILE = "gate.yaml"
REWARD_FILE = "reward.yaml"
HACKS_FILE = "hacks.yaml"


@dataclass(frozen=True, slots=True)
class Department:
    id: str
    domain: str
    environment: EnvironmentPack
    suite: EvaluationSuite
    # Design note 041: the pack module, to grade a record on the retrieval variant it ran,
    # and the departments rebuilt on each variant, built once.
    module: PackModule | None = None
    retrievals: dict[str, "Department"] = field(
        default_factory=dict[str, "Department"], compare=False, repr=False
    )


@dataclass(frozen=True, slots=True)
class GraderContext:
    root: Path
    workspace: Workspace
    departments: Mapping[str, Department]
    gate: GateBasis
    split_policy: SplitPolicy | None
    split_lock: SplitLock | None
    baselines: BaselinesFile | None
    floor: FloorLock | None
    gate_policy: GatePolicy = field(default_factory=lambda: GatePolicy(version=0))
    reward: RewardPolicy = field(default_factory=lambda: RewardPolicy(version=0))
    hacks: HacksFile | None = None
    # Design note 079: the rubric judges the grader judges sealed episodes with.
    judges: JudgeRubrics | None = None
    # Design note 175 (A5): the customer's survey after a visit; none surveys nothing.
    survey: Survey | None = None

    @property
    def constitution(self) -> Path:
        return self.root / self.workspace.habitat.constitution


def _optional[M: BaseModel](path: Path, model: type[M]) -> M | Problem | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
        return model.model_validate(data)
    except (ValueError, yaml.YAMLError, ValidationError) as error:
        return Problem(code="invalid_constitution", message=str(error)[:300], file=path.name)


def load_context(
    root: Path, importer: Importer = importlib.import_module
) -> GraderContext | Problems:
    workspace = load_workspace(root)
    if isinstance(workspace, tuple):
        return workspace
    loaded = load_environments(root, workspace, importer)
    if isinstance(loaded, tuple):
        return loaded
    departments = {
        d.id: Department(
            id=d.id,
            domain=d.domain,
            environment=d.environment,
            suite=d.module.evaluation(d.environment),
            module=d.module,
        )
        for d in loaded.values()
    }
    graders = [g for d in departments.values() for g in d.suite.graders()]
    known = ("DB", *dict.fromkeys(g.name for g in graders))
    judged = tuple(dict.fromkeys(g.name for g in graders if g.kind == "judge"))
    constitution = root / workspace.habitat.constitution
    grading_path = constitution / GRADING_FILE
    if not grading_path.is_file():
        return (Problem(code="missing_file", message="no gate basis", file=GRADING_FILE),)
    grading = cast(
        dict[str, object], yaml.safe_load(grading_path.read_text(encoding="utf-8")) or {}
    )
    declared = grading.get("gate_basis", "")
    basis = (
        declared if isinstance(declared, str) else [str(c) for c in cast(list[object], declared)]
    )
    gate = declare_gate_basis(basis, known=known, judged=judged)
    if isinstance(gate, BasisRefused):
        return (Problem(code="gate_basis_refused", message=gate.reason, file=GRADING_FILE),)
    # Design note 132 §5: the two switches, off unless the constitution sets them.
    gate = gate.model_copy(
        update={
            "communicate_info": grading.get("gate_communicate_info") is True,
            "unwarranted_handoff": grading.get("fail_unwarranted_handoff") is True,
        }
    )
    parts = (
        _optional(constitution / SPLIT_FILE, SplitPolicy),
        _optional(constitution / LOCK_FILE, SplitLock),
        _optional(constitution / BASELINES_FILE, BaselinesFile),
        _optional(constitution / FLOOR_FILE, FloorLock),
    )
    phase2 = (
        _optional(constitution / GATE_FILE, GatePolicy),
        _optional(constitution / REWARD_FILE, RewardPolicy),
        _optional(constitution / HACKS_FILE, HacksFile),
    )
    problems = tuple(p for p in (*parts, *phase2) if isinstance(p, Problem))
    if problems:
        return problems
    policy, lock, baselines, floor = parts
    gate_policy, reward, hacks = phase2
    assert not isinstance(policy, Problem)
    assert not isinstance(lock, Problem)
    assert not isinstance(baselines, Problem)
    assert not isinstance(floor, Problem)
    assert not isinstance(gate_policy, Problem)
    assert not isinstance(reward, Problem)
    assert not isinstance(hacks, Problem)
    return GraderContext(
        root=root,
        workspace=workspace,
        departments=departments,
        gate=gate,
        split_policy=policy,
        split_lock=lock,
        baselines=baselines,
        floor=floor,
        gate_policy=gate_policy or GatePolicy(version=0),
        reward=reward or RewardPolicy(version=0),
        hacks=hacks,
        judges=read_rubrics(constitution),
        survey=read_survey(constitution, workspace.models.roles),
    )
