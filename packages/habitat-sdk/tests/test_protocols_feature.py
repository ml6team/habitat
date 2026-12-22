"""Step definitions for features/extension_protocols.feature (design notes 002, 012)."""

import shutil
from pathlib import Path
from types import ModuleType

import pytest
import yaml
from habitat_core.problems import Problem
from habitat_core.workspace import Workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sdk.packs import Department, load_environments
from habitat_sdk.protocols import EnvironmentPack, Processes, missing_members
from habitat_sdk.workspace import load_workspace

scenarios("extension_protocols.feature")

REFERENCE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
DOMAINS = ["retail", "telecom", "airline", "banking_knowledge", "commerce"]


class CompletePack:
    name = "example"
    domain = "retail"
    mode = "twin"

    def catalogue(self) -> tuple[()]:
        return ()

    def policy(self) -> str:
        return ""

    def tools(self, task_id: str) -> tuple[()]:
        return ()

    def reset(self, task_id: str, seed: int) -> None: ...
    def step(self, state: object, call: object) -> None: ...
    def snapshot(self, state: object) -> None: ...
    def restore(self, snapshot: object) -> None: ...


class PartialPack:
    name = "partial"
    domain = "retail"
    mode = "twin"

    def catalogue(self) -> tuple[()]:
        return ()

    def policy(self) -> str:
        return ""

    def tools(self, task_id: str) -> tuple[()]:
        return ()

    def reset(self, task_id: str, seed: int) -> None: ...
    def restore(self, snapshot: object) -> None: ...


def module_building(pack: type) -> ModuleType:
    module = ModuleType("fake_pack")
    module.environment = lambda domain, options: pack()  # type: ignore[attr-defined]
    module.counterpart = lambda pack_, task_id, model: None  # type: ignore[attr-defined]
    module.evaluation = lambda pack_: None  # type: ignore[attr-defined]
    return module


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.module: ModuleType = module_building(CompletePack)
        self.result: dict[str, Department] | tuple[Problem, ...] | None = None
        self.capable: bool | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    root = tmp_path / "workspace"
    shutil.copytree(REFERENCE, root)
    pack = tmp_path / "pack"
    pack.mkdir()
    manifest = {"version": 0, "name": "fake", "module": "fake_pack", "domains": DOMAINS}
    (pack / "habitat-pack.yaml").write_text(yaml.safe_dump(manifest))
    habitat = yaml.safe_load((root / "habitat.yaml").read_text())
    habitat["packs"]["tau"]["source"] = "../pack"
    (root / "habitat.yaml").write_text(yaml.safe_dump(habitat))
    return Ctx(root)


@given('an environment pack object without "step" and "snapshot"', target_fixture="pack")
def partial() -> object:
    return PartialPack()


@given("an environment pack object with every member", target_fixture="pack")
def complete() -> object:
    return CompletePack()


@when("it is checked against the EnvironmentPack protocol", target_fixture="missing")
def check(pack: object) -> tuple[str, ...]:
    return missing_members(pack, EnvironmentPack)


@then(parsers.parse('the missing members "{first}" and "{second}" are reported'))
def reported(missing: tuple[str, ...], first: str, second: str) -> None:
    assert missing == tuple(sorted((first, second)))


@then("nothing is reported")
def nothing(missing: tuple[str, ...]) -> None:
    assert missing == ()


@given('a workspace whose pack builds environments without "step" and "snapshot"')
def partial_module(ctx: Ctx) -> None:
    ctx.module = module_building(PartialPack)


@given(
    parsers.parse(
        'a workspace whose department "{department}" uses domain "{domain}" '
        'of a pack that declares "{declared}"'
    )
)
def undeclared_domain(ctx: Ctx, department: str, domain: str, declared: str) -> None:
    org = yaml.safe_load((ctx.root / "org.yaml").read_text())
    for entry in org["departments"]:
        if entry["id"] == department:
            entry["domain"] = domain
    (ctx.root / "org.yaml").write_text(yaml.safe_dump(org))


@given("a workspace whose pack builds complete environments")
def complete_module(ctx: Ctx) -> None:
    ctx.module = module_building(CompletePack)


@when("its environments are loaded")
def load(ctx: Ctx) -> None:
    workspace = load_workspace(ctx.root)
    assert isinstance(workspace, Workspace), workspace
    ctx.result = load_environments(ctx.root, workspace, importer=lambda name: ctx.module)


def problems(ctx: Ctx) -> tuple[Problem, ...]:
    assert isinstance(ctx.result, tuple), "expected loading to be refused"
    return ctx.result


@then(parsers.parse('loading is refused naming "{first}" and "{second}"'))
def refused_members(ctx: Ctx, first: str, second: str) -> None:
    assert any(first in p.message and second in p.message for p in problems(ctx))


@then(
    parsers.parse(
        'loading is refused naming the department "{department}" and the domain "{domain}"'
    )
)
def refused_domain(ctx: Ctx, department: str, domain: str) -> None:
    assert any(department in p.message and domain in p.message for p in problems(ctx))


@then("every department has an environment")
def loaded(ctx: Ctx) -> None:
    assert isinstance(ctx.result, dict)
    assert sorted(ctx.result) == sorted(DOMAINS)


class ProcessPack(CompletePack):
    def processes(self) -> tuple[()]:
        return ()

    def process_of(self, gold: tuple[object, ...]) -> str:
        return "inform"


@when("it is checked for the optional Processes capability")
def checked_for_processes(ctx: Ctx) -> None:
    ctx.capable = isinstance(CompletePack(), Processes)


@then("it has none, and is still a complete pack")
def no_processes(ctx: Ctx) -> None:
    assert ctx.capable is False
    assert missing_members(CompletePack(), EnvironmentPack) == ()


@then("a pack that also declares processes and labels gold calls has the capability")
def has_processes() -> None:
    assert isinstance(ProcessPack(), Processes)
    assert missing_members(ProcessPack(), Processes) == ()
