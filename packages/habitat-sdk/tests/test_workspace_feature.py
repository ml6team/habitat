"""Step definitions for features/workspace.feature (design note 002)."""

import json
import shutil
from pathlib import Path

import pytest
import yaml
from habitat_core.problems import Problem
from habitat_core.workspace import Workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sdk.schemas import export_schemas
from habitat_sdk.workspace import load_workspace

REPO = Path(__file__).resolve().parents[3]
REFERENCE = REPO / "examples" / "commerce-demo"
SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
FAKE_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"

scenarios("workspace.feature")


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.result: Workspace | tuple[Problem, ...] | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    root = tmp_path / "commerce-demo"
    shutil.copytree(REFERENCE, root)
    return Ctx(root)


def edit(path: Path, change: object) -> None:
    data = yaml.safe_load(path.read_text())
    change(data)  # type: ignore[operator]
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def problems(ctx: Ctx) -> tuple[Problem, ...]:
    assert isinstance(ctx.result, tuple), "expected the workspace to be refused"
    return ctx.result


def rendered(ctx: Ctx) -> list[str]:
    return [p.render() for p in problems(ctx)]


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    assert (ctx.root / "habitat.yaml").exists()


@given("the reference workspace without its constitution directory")
def no_constitution(ctx: Ctx) -> None:
    shutil.rmtree(ctx.root / "constitution")


@given(parsers.parse('the reference workspace where agent "{agent}" holds a badge for "{badge}"'))
def bad_badge(ctx: Ctx, agent: str, badge: str) -> None:
    edit(ctx.root / "agents" / f"{agent}.yaml", lambda d: d["badges"].append(badge))


@given(parsers.parse('the reference workspace where department "{dept}" uses pack "{pack}"'))
def bad_pack(ctx: Ctx, dept: str, pack: str) -> None:
    def change(data: dict) -> None:  # type: ignore[type-arg]
        next(d for d in data["departments"] if d["id"] == dept)["pack"] = pack

    edit(ctx.root / "org.yaml", change)


@given(parsers.parse('the reference workspace with a declared role "{role}"'))
def bad_role(ctx: Ctx, role: str) -> None:
    edit(ctx.root / "models.yaml", lambda d: d["roles"].append(role))


@given("the reference workspace whose models file holds a literal API key")
def literal_key(ctx: Ctx) -> None:
    edit(ctx.root / "models.yaml", lambda d: d["backends"]["ollama"].update({"api_key": FAKE_KEY}))


@given(parsers.parse('the reference workspace with two agents both named "{agent}"'))
def duplicate_agent(ctx: Ctx, agent: str) -> None:
    shutil.copy(ctx.root / "agents" / f"{agent}.yaml", ctx.root / "agents" / f"{agent}-copy.yaml")


@given(
    parsers.parse('the reference workspace whose organisation file has an unknown field "{field}"')
)
def unknown_field(ctx: Ctx, field: str) -> None:
    edit(ctx.root / "org.yaml", lambda d: d.update({field: "orange"}))


@given(
    parsers.parse(
        'the reference workspace where agent "{agent}" has a module "{module}"'
        " without a declared role"
    )
)
def undeclared_module(ctx: Ctx, agent: str, module: str) -> None:
    edit(ctx.root / "agents" / f"{agent}.yaml", lambda d: d["modules"].append(module))


@given("the reference workspace with a bad badge, an unknown field and a bad role name")
def three_problems(ctx: Ctx) -> None:
    edit(ctx.root / "agents" / "ava.yaml", lambda d: d["badges"].append("casino"))
    edit(ctx.root / "telemetry.yaml", lambda d: d.update({"colour": "orange"}))
    edit(ctx.root / "models.yaml", lambda d: d["roles"].append("Agent-Ava"))


@when("the workspace is loaded")
def load(ctx: Ctx) -> None:
    ctx.result = load_workspace(ctx.root)


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert problems(ctx)


@then("a problem names the missing constitution path")
def names_constitution(ctx: Ctx) -> None:
    assert any(p.code == "missing_constitution" and p.file == "constitution" for p in problems(ctx))


@then(parsers.parse('a problem names the agent file and the badge "{badge}"'))
def names_badge(ctx: Ctx, badge: str) -> None:
    assert any(p.file == "agents/ava.yaml" and badge in p.message for p in problems(ctx))


@then(parsers.parse('a problem names the pack "{pack}"'))
def names_pack(ctx: Ctx, pack: str) -> None:
    assert any(pack in line for line in rendered(ctx))


@then(parsers.parse('a problem names the role "{role}"'))
def names_role(ctx: Ctx, role: str) -> None:
    assert any(role in line for line in rendered(ctx))


@then("no problem message contains the key")
def no_key(ctx: Ctx) -> None:
    assert any(p.code == "credential_in_manifest" for p in problems(ctx))
    assert not any(FAKE_KEY in line for line in rendered(ctx))


@then(parsers.parse('a problem names the duplicate id "{agent}"'))
def names_duplicate(ctx: Ctx, agent: str) -> None:
    assert any(p.code == "duplicate_id" and agent in p.message for p in problems(ctx))


@then(parsers.parse('a problem names the field "{field}" and its file'))
def names_field(ctx: Ctx, field: str) -> None:
    assert any(p.file == "org.yaml" and p.path == field for p in problems(ctx))


@then("three problems are reported")
def three(ctx: Ctx) -> None:
    assert len(problems(ctx)) == 3, rendered(ctx)


@then("it has the departments retail, telecom, airline, banking_knowledge and commerce")
def departments(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Workspace), ctx.result
    ids = {d.id for d in ctx.result.org.departments}
    assert ids == {"retail", "telecom", "airline", "banking_knowledge", "commerce"}


@then("it has twelve agents")
def twelve(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Workspace)
    assert len(ctx.result.agents) == 12


@then("every agent's roles are declared")
def roles_declared(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Workspace)
    workspace = ctx.result
    assert all(
        role in workspace.models.roles
        for a in workspace.agents
        for role in workspace.agent_roles(a)
    )


@when("the manifest JSON Schemas are exported", target_fixture="exported")
def exported() -> dict[str, str]:
    return export_schemas()


@then("they equal the committed schema files")
def schemas_match(exported: dict[str, str]) -> None:
    committed = {p.name: p.read_text() for p in SCHEMAS.glob("*.schema.json")}
    assert committed == exported
    assert all(json.loads(text)["title"] for text in exported.values())
