"""Step definitions for features/measure.feature (design note 100). Offline.

The sealed gate's fakes (`test_sealed_gate_feature`): the env runtime and the rollout behind an
httpx mock transport, records scripted through the desk pack and graded by the real grader.
Here the desk's `gate.yaml` may hold a `measure` block, the workspace a price table, and the
env runtime's records the customer simulator's usage.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.episodes import EpisodeArchive, Usage
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell.context import GraderContext, load_context

from .desk_pack import SEALED
from .test_sealed_gate_feature import TOKEN, Ctx, FakeServices, loaded, request

scenarios("measure.feature")

AGENT_USAGE = Usage(
    role="agent.robin.resolve", calls=1, input_tokens=1200, cached_input_tokens=200,
    output_tokens=300,
)  # fmt: skip
CUSTOMER_USAGE = Usage(role="customer.desk", calls=2, input_tokens=400, output_tokens=40)
PRICES = {
    "version": 0,
    "currency": "USD",
    "per_tokens": 1_000_000,
    "retrieved": "2026-10-10",
    "source": "https://cloud.google.com/vertex-ai/generative-ai/pricing",
    "models": {
        "agent-model": {"input": 0.33, "cached_input": 0.033, "output": 2.75},
        "customer-model": {"input": 0.275, "cached_input": 0.0275, "output": 1.65},
    },
}


class CustomerServices(FakeServices):
    """The sealed gate's fakes, whose env runtime reports the customer simulator's usage on
    every record (design note 093)."""

    def __init__(self) -> None:
        super().__init__()
        self.customer: Usage | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        if not request.url.path.endswith("/close") or self.customer is None:
            return response
        record = {**response.json(), "customer_usage": self.customer.model_dump(mode="json")}
        return httpx.Response(response.status_code, json=record)


class MeasureCtx(Ctx):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.services = CustomerServices()
        self.measure: dict[str, int] | None = None
        self.profiles: dict[str, dict[str, object]] = {}
        self.profile: str | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> MeasureCtx:
    return MeasureCtx(tmp_path)


def edit_yaml(path: Path, update: dict[str, Any]) -> None:
    data = yaml.safe_load(path.read_text())
    path.write_text(yaml.safe_dump({**data, **update}, sort_keys=False))


def measured_context(ctx: MeasureCtx) -> GraderContext:
    """The desk workspace with its split lock, then its gate's measure block and its prices."""
    loaded(ctx)
    root = ctx.root / "workspace"
    if ctx.measure is not None:
        edit_yaml(root / "constitution" / "gate.yaml", {"measure": ctx.measure})
    if ctx.profiles:
        (root / "prices.yaml").write_text(yaml.safe_dump(PRICES, sort_keys=False))
        edit_yaml(root / "habitat.yaml", {"prices": "prices.yaml"})
        models = yaml.safe_load((root / "models.yaml").read_text())
        edit_yaml(root / "models.yaml", {"profiles": {**models["profiles"], **ctx.profiles}})
    found = load_context(root, importer=lambda _: ctx.module())
    assert isinstance(found, GraderContext), found
    return found


def post(ctx: MeasureCtx, body: dict[str, object]) -> None:
    app = create_app(
        measured_context(ctx),
        sealed_token=TOKEN,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
        clock=ctx.clock,
    )
    ctx.response = TestClient(app).post("/gate/sealed", json=body)


def answer(ctx: MeasureCtx) -> dict[str, Any]:
    assert ctx.response.status_code == 200, ctx.response.text
    return ctx.response.json()


# --- Background ---------------------------------------------------------------------------------


@given(parsers.parse('a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"'))
def workspace() -> None:
    assert SEALED == ("s1", "s2", "s3")


@given("a candidate that passes every sealed task and an incumbent that passes none")
def arms() -> None:
    """The fake rollout cancels the order for the candidate's context only."""


# --- B100.1: the measurement's size -----------------------------------------------------------


@given(
    parsers.parse(
        "a gate policy with {repeats:d} repeats and a measure block of a sample of {sample:d} "
        "tasks and {measure:d} repeat"
    )
)
def with_measure(ctx: MeasureCtx, repeats: int, sample: int, measure: int) -> None:
    ctx.repeats = repeats
    ctx.measure = {"sample": sample, "repeats": measure}


@given(parsers.parse("a gate policy with {repeats:d} repeats"))
def gate_policy(ctx: MeasureCtx, repeats: int) -> None:
    ctx.repeats = repeats


@when("the grader runs a sealed measurement")
def runs_measurement(ctx: MeasureCtx) -> None:
    post(ctx, request("measure"))


@when("the grader runs the sealed evidence")
def runs_gate(ctx: MeasureCtx) -> None:
    post(ctx, request())


@then(parsers.parse("{n:d} of the sealed tasks ran {k:d} time per arm"))
def sample_ran(ctx: MeasureCtx, n: int, k: int) -> None:
    answer(ctx)
    tasks = {task for task, _ in ctx.services.runs}
    assert len(tasks) == n
    assert tasks <= set(SEALED)
    assert ctx.services.runs == {
        (task, arm): k for task in tasks for arm in ("candidate", "incumbent")
    }


@then(parsers.parse("every sealed task ran {k:d} times per arm"))
def every_task_ran(ctx: MeasureCtx, k: int) -> None:
    answer(ctx)
    assert ctx.services.runs == {
        (task, arm): k for task in SEALED for arm in ("candidate", "incumbent")
    }


@then(parsers.parse("the sessions used the seed {seed:d} only"))
def one_seed(ctx: MeasureCtx, seed: int) -> None:
    answer(ctx)
    assert set(ctx.services.seeds) == {seed}


@then(parsers.parse("the sessions used the seeds {first:d} and {second:d}"))
def two_seeds(ctx: MeasureCtx, first: int, second: int) -> None:
    answer(ctx)
    assert set(ctx.services.seeds) == {first, second}
    assert set(ctx.services.tokens) == {TOKEN}


@then(parsers.parse("the answer says the sealed set was sampled to {n:d}"))
def sampled_to(ctx: MeasureCtx, n: int) -> None:
    found = answer(ctx)
    assert found["sampled"] == n
    assert found["pooled"]["n"] == n
    assert found["pooled"]["repeats"] == 1


@then("the answer says the sealed set was not sampled")
def not_sampled(ctx: MeasureCtx) -> None:
    assert answer(ctx)["sampled"] is None


# --- B100.2 and B100.5: the spend -----------------------------------------------------------


@given(
    parsers.parse(
        "a price table that prices the agent's model and the customer's on the \"{profile}\" "
        "profile"
    )
)
def priced(ctx: MeasureCtx, profile: str) -> None:
    ctx.profiles[profile] = {
        "agent.*": {"backend": "fake", "model": "agent-model"},
        "customer.*": {"backend": "fake", "model": "customer-model"},
    }


@given(
    parsers.parse(
        "a price table that prices the agent's model but not the customer's on the \"{profile}\" "
        "profile"
    )
)
def half_priced(ctx: MeasureCtx, profile: str) -> None:
    ctx.profiles[profile] = {
        "agent.*": {"backend": "fake", "model": "agent-model"},
        "customer.*": {"backend": "fake", "model": "an-unpriced-model"},
    }


@given("every sealed episode reports the agent's and the customer's usage")
def usage_reported(ctx: MeasureCtx) -> None:
    ctx.services.usage = AGENT_USAGE
    ctx.services.customer = CUSTOMER_USAGE


@when(parsers.parse('the grader runs the sealed evidence on the "{profile}" profile'))
def runs_priced(ctx: MeasureCtx, profile: str) -> None:
    post(ctx, request(profile=profile))


@then("neither arm in the answer names a spend")
def no_spend(ctx: MeasureCtx) -> None:
    pooled = answer(ctx)["pooled"]
    assert "spend_usd" not in pooled["candidate"]
    assert "spend_usd" not in pooled["incumbent"]


@then("every sealed archive keeps the customer's usage")
def archives_keep_customer(ctx: MeasureCtx) -> None:
    paths = list((ctx.root / "sealed").glob("*.json"))
    assert len(paths) == len(SEALED) * ctx.repeats * 2
    for path in paths:
        archive = EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8"))
        assert archive.record.customer_usage == CUSTOMER_USAGE


@then(parsers.parse("each arm's spend in the answer is {dollars:g} dollars"))
def arm_spend(ctx: MeasureCtx, dollars: float) -> None:
    pooled = answer(ctx)["pooled"]
    # Per episode: the agent's 1000 uncached, 200 cached and 300 output tokens and the
    # customer's 400 and 40, at the table's prices, each role's to a millionth of a dollar
    # (note 071): 0.001162 + 0.000176 dollars; six episodes per arm.
    assert pooled["candidate"]["spend_usd"] == pytest.approx(dollars, abs=1e-9)
    assert pooled["incumbent"]["spend_usd"] == pytest.approx(dollars, abs=1e-9)


@then("no sealed task id, digest or transcript appears in the answer")
def aggregates_only(ctx: MeasureCtx) -> None:
    text = json.dumps(answer(ctx))
    assert "sha256:" not in text
    assert not any(f'"{task}"' in text for task in SEALED)
    assert "transcript" not in text
