"""Step definitions for features/customer_style.feature (design note 122 §4). Offline: the
memory pack with a counterpart that records what it was built with."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.environment import CustomerVariant, EnvVariant
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import InvalidVariantError, Runtime, SessionRequest

from .memory_pack import ScriptedCustomer, module
from .memory_workspace import make_workspace
from .test_variants_feature import LOCK

scenarios("customer_style.feature")

TASK = "t1"  # the memory workspace's train task (LOCK)
MISSING = object()


class Ctx:
    def __init__(self, root: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.root = root
        self.loop = loop
        self.built: list[object] = []
        self.styled = True
        self.variant: EnvVariant | None = None
        self.error: Exception | None = None

    def pack(self) -> ModuleType:
        pack = module()
        built = self.built

        def styled(
            env: Any, task_id: str, model: ModelEndpoint | None, style: str | None = None
        ) -> ScriptedCustomer:
            built.append(style)
            return ScriptedCustomer(task_id)

        def plain(env: Any, task_id: str, model: ModelEndpoint | None) -> ScriptedCustomer:
            built.append(MISSING)
            return ScriptedCustomer(task_id)

        pack.counterpart = styled if self.styled else plain  # type: ignore[attr-defined]
        return pack

    def runtime(self) -> Runtime:
        found = load_runtime(self.root, sealed_token="gate-token", importer=lambda _: self.pack())
        assert isinstance(found, Runtime), found
        found.split_lock = LOCK
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    loop = asyncio.new_event_loop()
    yield Ctx(make_workspace(tmp_path / "workspace"), loop)
    loop.close()


@given("a pack whose customer takes no style")
def no_style_pack(ctx: Ctx) -> None:
    ctx.styled = False


@given("a pack whose customer takes a style")
def style_pack(ctx: Ctx) -> None:
    ctx.styled = True


@given(parsers.parse('a variant of a train task with the customer style "{style}"'))
def styled_variant(ctx: Ctx, style: str) -> None:
    ctx.variant = EnvVariant(department="shop", task_id=TASK, customer=CustomerVariant(style=style))


@given(parsers.parse("a variant of a train task with a patience of {patience:d} and no style"))
def plain_variant(ctx: Ctx, patience: int) -> None:
    ctx.variant = EnvVariant(
        department="shop", task_id=TASK, customer=CustomerVariant(patience=patience)
    )


@when("a session opens on the variant with a simulated customer")
def opens(ctx: Ctx) -> None:
    assert ctx.variant is not None
    model = ModelEndpoint(
        role="customer.shop", model="openai/m", base_url="http://unused/v1", governed=False
    )
    request = SessionRequest(
        department="shop", task_id=TASK, counterpart="simulator", customer_model=model,
        environment=ctx.variant,
    )  # fmt: skip
    try:
        ctx.loop.run_until_complete(ctx.runtime().open(request, token="gate-token"))
    except InvalidVariantError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.error is not None
    assert name in str(ctx.error), ctx.error


@then("no customer was built")
def none_built(ctx: Ctx) -> None:
    assert ctx.built == []


@then(parsers.parse('the customer was built with the style "{style}"'))
def built_with(ctx: Ctx, style: str) -> None:
    assert ctx.built == [style]


@then("the customer was built without a style")
def built_without(ctx: Ctx) -> None:
    assert ctx.built == [None]
