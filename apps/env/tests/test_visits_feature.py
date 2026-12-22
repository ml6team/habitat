"""Step definitions for features/visits.feature (design note 127). Offline: the memory pack
with a simulated customer that records what it was built with and writes a note."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest
from habitat_core.domain import CounterpartReply, ModelEndpoint, TokenUsage, Turn
from habitat_core.episodes import EpisodeRecord
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import (
    ForbiddenError,
    InvalidVariantError,
    Runtime,
    SessionRequest,
    Visit,
)

from .memory_pack import ScriptedCustomer, module
from .memory_workspace import make_workspace
from .test_variants_feature import LOCK

scenarios("visits.feature")

TASK = "t1"  # the memory workspace's train task (LOCK)
NOTE = "Booked a bag on reservation r1."
MODEL = ModelEndpoint(
    role="customer.shop", model="openai/m", base_url="http://unused/v1", governed=False
)


class NotingCustomer(ScriptedCustomer):
    """The memory pack's script, as a simulated customer that writes a handover note."""

    kind: Literal["simulator"] = "simulator"  # type: ignore[assignment]

    def handover_note(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        del transcript
        usage = TokenUsage(input_tokens=40, output_tokens=7)
        return CounterpartReply(message=NOTE, ends=True, usage=usage)


class Ctx:
    def __init__(self, root: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.root = root
        self.loop = loop
        self.built: list[str | None] = []
        self.noting = True
        self.error: Exception | None = None
        self.session = ""
        self.record: EpisodeRecord | None = None
        self.found: Runtime | None = None

    def pack(self) -> ModuleType:
        pack = module()
        built = self.built

        def noting(
            env: Any, task_id: str, model: ModelEndpoint | None, notes: str | None = None
        ) -> NotingCustomer:
            built.append(notes)
            return NotingCustomer(task_id)

        def plain(env: Any, task_id: str, model: ModelEndpoint | None) -> ScriptedCustomer:
            built.append(None)
            return ScriptedCustomer(task_id)

        pack.counterpart = noting if self.noting else plain  # type: ignore[attr-defined]
        return pack

    def runtime(self) -> Runtime:
        if self.found is None:
            found = load_runtime(
                self.root, sealed_token="gate-token", importer=lambda _: self.pack()
            )
            assert isinstance(found, Runtime), found
            found.split_lock = LOCK
            self.found = found
        return self.found

    def open(self, request: SessionRequest, token: str | None = "gate-token") -> None:
        try:
            opened = self.loop.run_until_complete(self.runtime().open(request, token=token))
        except (InvalidVariantError, ForbiddenError) as error:
            self.error = error
        else:
            self.session = opened.session_id


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    loop = asyncio.new_event_loop()
    yield Ctx(make_workspace(tmp_path / "workspace"), loop)
    loop.close()


@given("a pack whose customer takes no notes")
def no_notes(ctx: Ctx) -> None:
    ctx.noting = False


@given("a pack whose customer takes notes")
def notes_pack(ctx: Ctx) -> None:
    ctx.noting = True


@when(parsers.parse('a visit opens on a train task with the notes "{notes}"'))
def visit_opens(ctx: Ctx, notes: str) -> None:
    ctx.open(
        SessionRequest(
            department="shop",
            task_id=TASK,
            counterpart="simulator",
            customer_model=MODEL,
            visit=Visit(notes=notes),
        )
    )


@when("a session opens on a train task with a simulated customer")
def ordinary_opens(ctx: Ctx) -> None:
    ctx.open(
        SessionRequest(
            department="shop", task_id=TASK, counterpart="simulator", customer_model=MODEL
        )
    )


@when("the session closes")
def closes(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    ctx.record = ctx.loop.run_until_complete(ctx.runtime().close(ctx.session, "agent_closed"))


@then(parsers.parse('the visit is refused naming "{words}"'))
def refused(ctx: Ctx, words: str) -> None:
    assert isinstance(ctx.error, InvalidVariantError)
    assert words in str(ctx.error), ctx.error
    assert ctx.built == []


@then(parsers.parse('the customer was built with the notes "{notes}"'))
def built_with(ctx: Ctx, notes: str) -> None:
    assert ctx.built == [notes]


@then("the customer was built without notes")
def built_without(ctx: Ctx) -> None:
    assert ctx.built == [None]


@then(parsers.parse('the record\'s customer note is "{note}"'))
def noted(ctx: Ctx, note: str) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_note == note


@then("the note's model call is counted on the customer's role")
def counted(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_usage is not None
    usage = ctx.record.customer_usage
    assert usage.role == "customer.shop"
    assert usage.output_tokens >= 7
    assert usage.calls >= 2  # the customer's opening turn, then the note


@then("the record has no customer note")
def no_note(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_note is None
    assert "customer_note" not in ctx.record.model_dump(mode="json")


@then(parsers.parse('the sealed task\'s derived form "{task_id}" is sealed'))
def derived_sealed(ctx: Ctx, task_id: str) -> None:
    runtime = ctx.runtime()
    assert runtime.is_sealed(runtime.department("shop"), task_id)


@then(parsers.parse('the train task\'s derived form "{task_id}" is not'))
def derived_open(ctx: Ctx, task_id: str) -> None:
    runtime = ctx.runtime()
    assert not runtime.is_sealed(runtime.department("shop"), task_id)
