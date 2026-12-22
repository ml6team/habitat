"""Step definitions for features/offers.feature (design note 065). Offline: the in-memory pack."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime

from .memory_pack import MemoryEnvironment, module
from .memory_workspace import make_workspace

scenarios("offers.feature")


class Ctx:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.status = 0
        self.body: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    root = make_workspace(tmp_path / "workspace")
    runtime = load_runtime(root, sealed_token="gate-token", importer=lambda _: module())
    assert isinstance(runtime, Runtime), runtime
    return Ctx(TestClient(create_app(runtime)))


def names(text: str) -> list[str]:
    return [part.strip().strip('"') for part in text.replace(" and ", ", ").split(",")]


def ask(ctx: Ctx, department: str, retrieval: str | None) -> None:
    params = {"retrieval": retrieval} if retrieval is not None else {}
    response = ctx.client.get(f"/departments/{department}/offer", params=params)
    ctx.status, ctx.body = response.status_code, response.json()


@when(parsers.parse('the {department}\'s offer is asked under the retrieval variant "{variant}"'))
def asked_variant(ctx: Ctx, department: str, variant: str) -> None:
    ask(ctx, department, variant)


@when(parsers.parse("the {department}'s offer is asked under no retrieval variant"))
def asked_own(ctx: Ctx, department: str) -> None:
    ask(ctx, department, None)


@when(parsers.parse('the offer of a department "{department}" is asked'))
def asked_unknown(ctx: Ctx, department: str) -> None:
    ask(ctx, department, None)


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.status == 422, ctx.body
    assert text in str(ctx.body["detail"])


@then("it is not found")
def not_found(ctx: Ctx) -> None:
    assert ctx.status == 404, ctx.body


@then(parsers.parse("the offer names the tools {tools}"))
def offer_tools(ctx: Ctx, tools: str) -> None:
    assert ctx.status == 200, ctx.body
    assert ctx.body["tools"] == sorted(names(tools))


@then("the offer applies no variant")
def no_variant(ctx: Ctx) -> None:
    assert ctx.body["retrieval"] is None


@then(parsers.parse('the offer applies the variant "{variant}"'))
def applies(ctx: Ctx, variant: str) -> None:
    assert ctx.body["retrieval"] == variant


@then("the offer's policy length is the shop's policy length")
def policy_length(ctx: Ctx) -> None:
    assert ctx.body["policy_chars"] == len(MemoryEnvironment("shop").policy())


@then(parsers.parse("the offer lists the variants {variants}"))
def lists(ctx: Ctx, variants: str) -> None:
    assert ctx.body["retrievals"] == names(variants)


@then("the offer lists no variants")
def lists_none(ctx: Ctx) -> None:
    assert ctx.body["retrievals"] == []
