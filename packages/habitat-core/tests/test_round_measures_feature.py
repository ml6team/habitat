"""Step definitions for features/round_measures.feature (design note 082): new optional
fields keep recorded evaluations' hashes."""

from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_core.events import CandidateEvaluated, Envelope, TaskScore, computed_hash
from habitat_core.jsonl import parse_jsonl

scenarios("round_measures.feature")

SAMPLE_RUN = Path(__file__).resolve().parents[3] / "fixtures" / "sample-run" / "events.jsonl"


class Ctx:
    def __init__(self) -> None:
        self.envelopes: list[Envelope] = []
        self.evaluated: CandidateEvaluated | None = None
        self.dumped: dict[str, object] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def evaluated(**measures: object) -> CandidateEvaluated:
    environment = measures.pop("environment", None)
    return CandidateEvaluated.model_validate(
        {
            "agent": "ava",
            "layer": "context",
            "candidate": "sha256:c",
            "split": "train",
            "tasks": [
                TaskScore(
                    department="retail",
                    task_id="1",
                    proxy=1.0,
                    verified=1.0,
                    episodes=1,
                    environment=environment,  # type: ignore[arg-type]
                ).model_dump()
            ],
            "proxy": 1.0,
            "verified": 1.0,
            "episodes": 1,
            "round": "context-1",
            **measures,
        }
    )


@given("a CandidateEvaluated envelope recorded before note 082")
def recorded(ctx: Ctx) -> None:
    log = parse_jsonl(SAMPLE_RUN.read_text(encoding="utf-8"))
    assert isinstance(log, tuple)
    ctx.envelopes = [e for e in log if isinstance(e.payload, CandidateEvaluated)]
    assert ctx.envelopes


@given('a CandidateEvaluated with completion 0.8 and a task score on variant "sha256:v1"')
def with_measures(ctx: Ctx) -> None:
    ctx.evaluated = evaluated(completion=0.8, environment="sha256:v1")


@when("it is loaded and its hash recomputed")
def recompute(ctx: Ctx) -> None:
    pass


@when("it is dumped")
def dump(ctx: Ctx) -> None:
    assert ctx.evaluated is not None
    ctx.dumped = ctx.evaluated.model_dump(mode="json")


@then("the hash is unchanged")
def unchanged(ctx: Ctx) -> None:
    for envelope in ctx.envelopes:
        assert computed_hash(envelope) == envelope.hash


@then('the payload holds "completion" and the task score holds "environment"')
def holds(ctx: Ctx) -> None:
    assert ctx.dumped["completion"] == 0.8
    tasks = ctx.dumped["tasks"]
    assert isinstance(tasks, list)
    assert tasks[0]["environment"] == "sha256:v1"  # pyright: ignore[reportUnknownMemberType]


@then("a CandidateEvaluated without measures holds neither")
def neither(ctx: Ctx) -> None:
    plain = evaluated().model_dump(mode="json")
    added = {
        "input_tokens", "cached_input_tokens", "output_tokens", "seconds", "closure",
        "handoffs", "unwarranted_handoffs", "completion", "quality", "unjudged",
    }  # fmt: skip
    assert not added & plain.keys()
    assert "environment" not in plain["tasks"][0]
