"""Step definitions for features/note145_declaration.feature (design note 145 §2f)."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then

from habitat_core.workspace import AgentManifest, Department, EnvironmentDecl, OrgManifest

scenarios("note145_declaration.feature")

BACK_OFFICE = Path(__file__).resolve().parents[3] / "fixtures" / "back-office"
DEPARTMENT: dict[str, Any] = {
    "id": "ledger_office",
    "name": "Ledger office",
    "pack": "p",
    "domain": "d",
}
AGENT: dict[str, Any] = {
    "version": 0,
    "id": "mira",
    "name": "Mira",
    "role_card": "Intake.",
    "badges": ["ledger_office"],
    "harness": "habitat.dspy_react",
    "modules": ["resolve"],
}


class Ctx:
    def __init__(self) -> None:
        self.department: Department | None = None
        self.environment: EnvironmentDecl | None = None
        self.refused = False
        self.agent: AgentManifest | None = None
        self.org: OrgManifest | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        'a department declaring the function "{function}", no requester and the organisation '
        '"{organisation}"'
    )
)
def declared_department(ctx: Ctx, function: str, organisation: str) -> None:
    ctx.department = Department.model_validate(
        {**DEPARTMENT, "function": function, "requester": False, "organisation": organisation}
    )


@given("a department declaring none of the new fields")
def older_department(ctx: Ctx) -> None:
    ctx.department = Department.model_validate(DEPARTMENT)


@then(
    parsers.parse(
        'the department reads the function "{function}", no requester and the organisation '
        '"{organisation}"'
    )
)
def reads_department(ctx: Ctx, function: str, organisation: str) -> None:
    assert ctx.department is not None
    assert ctx.department.function == function
    assert ctx.department.requester is False
    assert ctx.department.organisation == organisation


@then("the department reads no function, a requester and no organisation")
def reads_defaults(ctx: Ctx) -> None:
    assert ctx.department is not None
    assert ctx.department.function is None
    assert ctx.department.requester is True
    assert ctx.department.organisation is None


def _environment(ctx: Ctx, vocabulary: dict[str, str]) -> None:
    try:
        ctx.environment = EnvironmentDecl.model_validate(
            {
                "id": "back-office",
                "name": "Back office",
                "units": ["ledger_office"],
                "vocabulary": vocabulary,
            }
        )
    except ValidationError:
        ctx.refused = True


@given(parsers.parse('an environment declaring the vocabulary case "{case}" and source "{source}"'))
def declared_vocabulary(ctx: Ctx, case: str, source: str) -> None:
    _environment(ctx, {"case": case, "source": source})


@given(parsers.parse('an environment declaring the vocabulary agent "{agent}"'))
def renamed_agent(ctx: Ctx, agent: str) -> None:
    _environment(ctx, {"agent": agent})


@then(parsers.parse('the environment\'s vocabulary reads case "{case}" and source "{source}"'))
def reads_vocabulary(ctx: Ctx, case: str, source: str) -> None:
    assert ctx.environment is not None
    assert ctx.environment.vocabulary is not None
    assert ctx.environment.vocabulary.case == case
    assert ctx.environment.vocabulary.source == source
    assert ctx.environment.vocabulary.person is None


@then("the declaration is refused")
def refused(ctx: Ctx) -> None:
    assert ctx.refused


@given(parsers.parse('an agent manifest with the look "{look}"'))
def agent_with_look(ctx: Ctx, look: str) -> None:
    ctx.agent = AgentManifest.model_validate({**AGENT, "look": look})


@given("an agent manifest without a look")
def agent_without_look(ctx: Ctx) -> None:
    ctx.agent = AgentManifest.model_validate(AGENT)


@then(parsers.parse('the agent\'s look is "{look}"'))
def agent_look(ctx: Ctx, look: str) -> None:
    assert ctx.agent is not None
    assert ctx.agent.look == look


@then("the agent has no look")
def no_look(ctx: Ctx) -> None:
    assert ctx.agent is not None
    assert ctx.agent.look is None


@given("the back office fixture's org.yaml and agents")
def back_office(ctx: Ctx) -> None:
    data: object = yaml.safe_load((BACK_OFFICE / "org.yaml").read_text(encoding="utf-8"))
    ctx.org = OrgManifest.model_validate(data)
    for path in sorted((BACK_OFFICE / "agents").glob("*.yaml")):
        AgentManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@then("every department declares a function and no requester")
def functions_declared(ctx: Ctx) -> None:
    assert ctx.org is not None
    assert all(d.function and not d.requester for d in ctx.org.departments)


@then(parsers.parse('its environment\'s vocabulary names its case "{case}"'))
def environment_case(ctx: Ctx, case: str) -> None:
    assert ctx.org is not None
    vocabulary = ctx.org.environments[0].vocabulary
    assert vocabulary is not None
    assert vocabulary.case == case
