"""Step definitions for features/organisation_cli.feature (design note 110): the commands on a
copy of the reference workspace, and the baseline's organisation field."""

from pathlib import Path

import pytest
import yaml
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.organisation import load_organisation, organisation_digest
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control.cli import app
from habitat_control.shell.organisation import organisation_field, organisation_path

from .fake_services import copy_reference

scenarios("organisation_cli.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.result: Result | None = None
        self.written = ""

    def workspace(self) -> Workspace:
        found = load_workspace(self.root)
        assert isinstance(found, Workspace), found
        return found

    def cli(self, *args: str) -> Result:
        return CliRunner().invoke(app, [*args, "--workspace", str(self.root)])

    def path(self) -> Path:
        return organisation_path(self.root, self.workspace())


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a copy of the reference workspace without an organisation document")
def without(ctx: Ctx) -> None:
    assert not ctx.path().exists()


@given("a copy of the reference workspace with its seed written")
def with_seed(ctx: Ctx) -> None:
    result = ctx.cli("organisation", "seed", "--write")
    assert result.exit_code == 0, result.output


@given(
    "a copy of the reference workspace whose organisation gives retail's supervisor a step "
    "without a packet"
)
def broken(ctx: Ctx) -> None:
    with_seed(ctx)
    data = yaml.safe_load(ctx.path().read_text(encoding="utf-8"))
    data["units"]["retail"]["steps"].append(
        {"id": "approve", "role": "supervisor", "after": "resolve"}
    )
    ctx.path().write_text(yaml.safe_dump(data), encoding="utf-8")


@when(parsers.parse('"habitat {command}" runs'))
def runs(ctx: Ctx, command: str) -> None:
    ctx.result = ctx.cli(*command.split())


@then('constitution/organisation.yaml exists and "habitat organisation check" passes')
def exists_and_checks(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    assert ctx.path().is_file()
    ctx.written = ctx.path().read_text(encoding="utf-8")
    checked = ctx.cli("organisation", "check")
    assert checked.exit_code == 0, checked.output
    assert "ok    organisation" in checked.output


@then('running "habitat organisation seed --write" again is refused and changes nothing')
def refused_again(ctx: Ctx) -> None:
    again = ctx.cli("organisation", "seed", "--write")
    assert again.exit_code == 2
    assert ctx.path().read_text(encoding="utf-8") == ctx.written


@then(parsers.parse('it fails naming "{name}"'))
def fails(ctx: Ctx, name: str) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 2, ctx.result.output
    assert name in ctx.result.output


@when("its organisation is exported to BPMN and the file imported back")
def export_import(ctx: Ctx) -> None:
    exported = ctx.cli("organisation", "export")
    assert exported.exit_code == 0, exported.output
    bpmn = ctx.tmp / "organisation.bpmn"
    bpmn.write_text(exported.output, encoding="utf-8")
    ctx.result = CliRunner().invoke(
        app, ["organisation", "import", str(bpmn), "--workspace", str(ctx.root)]
    )


@then("the imported document equals the written one")
def equals(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    imported = load_organisation(yaml.safe_load(ctx.result.output), "imported")
    written = load_organisation(yaml.safe_load(ctx.path().read_text(encoding="utf-8")), "written")
    assert imported == written


def org_digest(workspace: Workspace) -> str:
    body = {"kind": "organisation", "body": workspace.org.model_dump(mode="json")}
    return "sha256:" + sha256_hex(canonical_json(body))


@then("the baseline's organisation field is the organisation file's digest, as before")
def field_before(ctx: Ctx) -> None:
    workspace = ctx.workspace()
    assert organisation_field(ctx.root, workspace, org_digest(workspace)) == org_digest(workspace)


@then("the baseline's organisation field is the written document's digest")
def field_after(ctx: Ctx) -> None:
    workspace = ctx.workspace()
    written = load_organisation(yaml.safe_load(ctx.path().read_text(encoding="utf-8")), "written")
    assert not isinstance(written, tuple), written
    assert organisation_field(ctx.root, workspace, org_digest(workspace)) == organisation_digest(
        written
    )
