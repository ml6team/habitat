"""Step definitions for features/adopt_from_the_page.feature (note 119 and 055 amendments of
21 Oct 2026). Offline: the API in-process, the journey fakes behind the adoption."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.events import Actor, BaselineVersionAdopted
from habitat_core.study_types import BaselineReason
from pytest_bdd import given, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.shell.adoptions import BaselineDesk
from habitat_control.shell.baselines import BaselineError, adopt, baselines_log

from .fake_services import REGISTRY, copy_reference, settings_for
from .journey_fakes import JourneyServices
from .test_journey_baseline_feature import LINEAGES

scenarios("adopt_from_the_page.feature")

TOKEN = "the-decisions-token"
PERSON = Actor(kind="human", id="jonas")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        root = copy_reference(tmp)
        path = root / "constitution" / "baseline-conditions.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["baselines"] = {"commerce": LINEAGES["commerce-demo"]}
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        self.settings = settings_for(root, tmp / "runs")
        self.fakes = JourneyServices()
        self.client: TestClient | None = None
        self.responses: list[Any] = []
        self.refuse = ""

    def adopt(
        self, name: str, reason: BaselineReason, cites: Sequence[str], note: str, person: Actor
    ) -> BaselineVersionAdopted | tuple[Literal["unknown", "refused"], str]:
        if name != "commerce":
            return "unknown", f"the workspace has no baseline {name!r}"
        if self.refuse:
            return "refused", self.refuse
        try:
            return adopt(self.settings, REGISTRY, name, reason, actor=person, cites=tuple(cites),
                         note=note, client=self.fakes.client)  # fmt: skip
        except BaselineError as error:
            return "refused", str(error)

    def post(self, name: str, body: dict[str, Any], token: str | None) -> Any:
        assert self.client is not None
        headers = {"X-Habitat-Person": token} if token is not None else {}
        return self.client.post(f"/api/baselines/{name}/adopt", json=body, headers=headers)

    def adopted(self) -> list[Any]:
        return [
            e for e in baselines_log(self.settings) if e.payload.type == "BaselineVersionAdopted"
        ]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a replay of a log")
def replay(ctx: Ctx) -> None:
    ctx.client = TestClient(create_app((), web_dir=None))


@given("a live control holding the decisions token")
def live(ctx: Ctx) -> None:
    desk = BaselineDesk(ctx.adopt, token=TOKEN, person=PERSON)
    ctx.client = TestClient(create_app((), web_dir=None, adoptions=desk))


@when("the page posts an adoption of commerce")
def post_on_replay(ctx: Ctx) -> None:
    ctx.responses = [ctx.post("commerce", {"reason": "new_scan"}, TOKEN)]


@then("it is refused as read-only")
def read_only(ctx: Ctx) -> None:
    assert ctx.responses[0].status_code == 405


@when("the page posts an adoption of commerce without the token, and with another")
def post_without(ctx: Ctx) -> None:
    ctx.responses = [
        ctx.post("commerce", {"reason": "new_scan"}, None),
        ctx.post("commerce", {"reason": "new_scan"}, "not-the-token"),
    ]


@then("both are refused as needing the person's token, and nothing was adopted")
def needs_token(ctx: Ctx) -> None:
    assert [r.status_code for r in ctx.responses] == [401, 401]
    assert ctx.adopted() == []


@when("the page posts an adoption of a lineage the workspace does not have")
def post_unknown(ctx: Ctx) -> None:
    ctx.responses = [ctx.post("nowhere", {"reason": "new_scan"}, TOKEN)]


@then("it is refused as not found")
def not_found(ctx: Ctx) -> None:
    assert ctx.responses[0].status_code == 404


@when("the adoption is refused by the baseline's rules")
def refused_by_rules(ctx: Ctx) -> None:
    ctx.refuse = "the version's parent is not the current version"
    ctx.responses = [ctx.post("commerce", {"reason": "new_scan"}, TOKEN)]


@then("the page gets the reason, as a conflict")
def conflict(ctx: Ctx) -> None:
    assert ctx.responses[0].status_code == 409
    assert "parent" in ctx.responses[0].json()["detail"]


@when("the page posts an adoption of commerce with reason new_scan and a note, with the token")
def post_adoption(ctx: Ctx) -> None:
    ctx.responses = [ctx.post("commerce", {"reason": "new_scan", "note": "first scan"}, TOKEN)]


@then("the version was adopted by the token's holder, with the reason and the note")
def adopted(ctx: Ctx) -> None:
    response = ctx.responses[0]
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 1
    assert response.json()["person"] == "jonas"
    [envelope] = ctx.adopted()
    assert envelope.actor == PERSON
    assert (envelope.payload.reason, envelope.payload.note) == ("new_scan", "first scan")
