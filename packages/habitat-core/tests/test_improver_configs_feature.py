"""Step definitions for features/improver_configs.feature (design note 048)."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.envelope import EnvelopePolicy, improver_envelope_problems
from habitat_core.events import (
    SEED_REASON,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    Log,
)
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    IMPROVER_CONFIG_KIND,
    ImproverConfig,
    config_level,
    config_text,
    improver_config_id,
    parse_config,
    scaled_budget,
    seed_config,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import ContextRequest
from habitat_core.problems import Problem
from habitat_core.state import check
from tests.factories import add
from tests.registry_logs import LEARNER, SYSTEM, started

scenarios("improver_configs.feature")

ROOT = Path(__file__).resolve().parents[3]
OLD_LOGS = (
    ROOT / "fixtures" / "sample-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "desk-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "environment-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "registry-run" / "events.jsonl",
    ROOT / "packages" / "habitat-core" / "tests" / "fixtures" / "model-run-before-121.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "floor-run" / "events.jsonl",
)


class Ctx:
    def __init__(self) -> None:
        self.policy = EnvelopePolicy(version=0)
        self.caps: dict[ImproverKind, int] = {}
        self.incumbent: ImproverConfig = seed_config("gepa")
        self.problems: tuple[str, ...] = ()
        self.log: Log = ()
        self.built: ImproverConfig | None = None
        self.ids: list[str] = []
        self.parsed: ImproverConfig | Problem | None = None
        self.texts: list[str] = []
        self.loaded: list[Loaded] = []
        self.checked: tuple[Problem, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def config(kind: str, **fields: Any) -> ImproverConfig:
    return CONFIG_ADAPTER.validate_python({"kind": kind, **fields})


@given("the default envelope and no caps")
def default_no_caps(ctx: Ctx) -> None:
    ctx.policy = EnvelopePolicy(version=0)


@given("an envelope whose improvers may change nothing")
def frozen_improvers(ctx: Ctx) -> None:
    ctx.policy = EnvelopePolicy.model_validate({"version": 0, "improvers": {"may_change": []}})


@given(parsers.parse('the default envelope and a cap of {cap:d} episodes per "{kind}" round'))
def capped(ctx: Ctx, cap: int, kind: ImproverKind) -> None:
    ctx.caps = {kind: cap}


@given(parsers.parse('the seed "{kind}" config as the incumbent'))
def seed_incumbent(ctx: Ctx, kind: ImproverKind) -> None:
    ctx.incumbent = seed_config(kind)


def check_candidate(ctx: Ctx, candidate: ImproverConfig) -> None:
    ctx.problems = improver_envelope_problems(candidate, ctx.incumbent, ctx.policy, ctx.caps)


@when(parsers.parse('the seed "{kind}" config is checked as its candidate'))
def seed_candidate(ctx: Ctx, kind: ImproverKind) -> None:
    check_candidate(ctx, seed_config(kind))


@when(parsers.parse('a "{kind}" candidate with minibatch {size:d} is checked'))
def minibatch_candidate(ctx: Ctx, kind: str, size: int) -> None:
    check_candidate(ctx, config(kind, minibatch=size))


@when(
    parsers.parse(
        'a "{kind}" candidate with budget {budget:d} and probe episodes {episodes:d} is checked'
    )
)
def meta_candidate(ctx: Ctx, kind: str, budget: int, episodes: int) -> None:
    check_candidate(ctx, config(kind, budget=budget, probe_episodes=episodes))


@when(parsers.parse('an "{kind}" candidate with {rollouts:d} rollouts is checked'))
def search_candidate(ctx: Ctx, kind: str, rollouts: int) -> None:
    check_candidate(ctx, config(kind, rollouts=rollouts))


@then(parsers.parse('the envelope names "{text}"'))
def names(ctx: Ctx, text: str) -> None:
    assert any(text in problem for problem in ctx.problems), ctx.problems


@then("the envelope names nothing")
def names_nothing(ctx: Ctx) -> None:
    assert ctx.problems == ()


# --- The log's rules on the improver layer ------------------------------------------------------


def register(log: Log, found: ImproverConfig, parents: tuple[str, ...] = ()) -> Log:
    return add(
        log,
        ArtefactRegistered(
            artefact_id=improver_config_id(found),
            kind=IMPROVER_CONFIG_KIND,
            level=config_level(found.kind),
            parents=parents,
        ),
        SYSTEM,
    )


@given(parsers.parse('a run with the seed "{kind}" config promoted on the improver layer'))
def seeded_run(ctx: Ctx, kind: ImproverKind) -> None:
    seed = seed_config(kind)
    log = register(started(), seed)
    ctx.log = add(
        log,
        ArtefactPromoted(
            agent=kind,
            layer="improver",
            artefact=improver_config_id(seed),
            previous=None,
            gate=None,
            reason=SEED_REASON,
        ),
        SYSTEM,
    )
    assert check(ctx.log) == ()


@when(parsers.parse('a candidate is proposed on the improver layer for the agent "{agent}"'))
def proposed_for_agent(ctx: Ctx, agent: str) -> None:
    candidate = config("gepa", minibatch=5)
    seed = improver_config_id(seed_config("gepa"))
    log = register(ctx.log, candidate, (seed,))
    ctx.log = add(
        log,
        CandidateProposed(
            agent=agent,
            layer="improver",
            candidate=improver_config_id(candidate),
            parent=seed,
            improver="meta",
            round="m1",
        ),
        LEARNER,
    )


@when(
    parsers.parse(
        'a "{kind}" candidate with minibatch {size:d} is proposed by "{improver}" and promoted '
        "without a gate"
    )
)
def promoted_without_gate(ctx: Ctx, kind: ImproverKind, size: int, improver: str) -> None:
    candidate = config(kind, minibatch=size)
    seed = improver_config_id(seed_config(kind))
    log = register(ctx.log, candidate, (seed,))
    log = add(
        log,
        CandidateProposed(
            agent=kind,
            layer="improver",
            candidate=improver_config_id(candidate),
            parent=seed,
            improver=improver,
            round="m1",
        ),
        LEARNER,
    )
    assert check(log) == ()
    ctx.log = add(
        log,
        ArtefactPromoted(
            agent=kind,
            layer="improver",
            artefact=improver_config_id(candidate),
            previous=seed,
            gate=None,
            reason=SEED_REASON,
        ),
        SYSTEM,
    )


@given(
    parsers.parse(
        'a run in which a "{kind}" config was promoted on the improver layer before note 121'
    )
)
def retired_run(ctx: Ctx, kind: str) -> None:
    """A retired kind's config as a recorded log holds it: its id only, never its content."""
    recorded = "sha256:" + "4" * 64
    log = add(
        started(),
        ArtefactRegistered(artefact_id=recorded, kind="improver_config", level=1, parents=()),
        SYSTEM,
    )
    ctx.log = add(
        log,
        ArtefactPromoted(
            agent=kind,
            layer="improver",
            artefact=recorded,
            previous=None,
            gate=None,
            reason=SEED_REASON,
        ),
        SYSTEM,
    )


@when("the log is checked")
def log_checked(ctx: Ctx) -> None:
    ctx.checked = check(ctx.log)


@then("it reports no problem")
def no_problem(ctx: Ctx) -> None:
    assert ctx.checked == ()


@then(parsers.parse('the log check reports "{code}"'))
def reports(ctx: Ctx, code: str) -> None:
    assert code in {problem.code for problem in check(ctx.log)}, check(ctx.log)


# --- Seeds and ids -------------------------------------------------------------------------


@when(parsers.parse('the seed "{kind}" config is built'))
def build_seed(ctx: Ctx, kind: ImproverKind) -> None:
    ctx.built = seed_config(kind)


def todays_defaults(kind: str) -> dict[str, Any]:
    """What each improver hard-coded before Phase 7, read from where it was hard-coded."""
    context_request = ContextRequest.model_fields
    return {
        "gepa": {
            "kind": "gepa",
            "minibatch": context_request["minibatch"].default,
            "selection": context_request["selection"].default,
            "validation_limit": None,
            "budget_share": 1.0,
            "reflection_preamble": None,
        },
        "optimize_anything": {
            "kind": "optimize_anything",
            "minibatch": 3,
            "selection": "pareto",
            "validation_limit": None,
            "budget_share": 1.0,
            "objective_addition": None,
            "background_addition": None,
        },
        "envsearch": {
            "kind": "envsearch",
            "rollouts": 16,
            "designs": 8,
            "k": 4,
            "keep": 1,
            "band": [0.3, 0.7],
        },
    }[kind]


@then(parsers.parse('it equals today\'s defaults for "{kind}"'))
def equals_defaults(ctx: Ctx, kind: str) -> None:
    assert ctx.built is not None
    assert ctx.built.model_dump(mode="json") == todays_defaults(kind)


@when(parsers.parse('the ids of two equal "{kind}" configs are computed'))
def two_ids(ctx: Ctx, kind: str) -> None:
    ctx.ids = [improver_config_id(config(kind)), improver_config_id(config(kind))]


@then("they are equal")
def ids_equal(ctx: Ctx) -> None:
    assert ctx.ids[0] == ctx.ids[1]


@then(parsers.parse('a "{kind}" config with minibatch {size:d} has another id'))
def other_id(ctx: Ctx, kind: str, size: int) -> None:
    assert improver_config_id(config(kind, minibatch=size)) != ctx.ids[0]


@then(parsers.parse('a "{one}" config is level {a:d} and a "{other}" config is level {b:d}'))
def levels(one: ImproverKind, a: int, other: ImproverKind, b: int) -> None:
    assert (config_level(one), config_level(other)) == (a, b)


@when(parsers.parse('the seed "{kind}" config is written as text and parsed'))
def round_trip(ctx: Ctx, kind: ImproverKind) -> None:
    ctx.built = seed_config(kind)
    ctx.parsed = parse_config(config_text(ctx.built), kind)


@then("it is the same config")
def same_config(ctx: Ctx) -> None:
    assert ctx.parsed == ctx.built


@then(parsers.parse('parsing it as a "{kind}" config names "{text}"'))
def other_kind(ctx: Ctx, kind: ImproverKind, text: str) -> None:
    assert ctx.built is not None
    found = parse_config(config_text(ctx.built), kind)
    assert isinstance(found, Problem), found
    assert text in found.message, found


@then(parsers.parse('parsing "{text}" as a "{kind}" config names "{name}"'))
def misspelled(text: str, kind: ImproverKind, name: str) -> None:
    found = parse_config(text.replace('\\"', '"'), kind)
    assert isinstance(found, Problem), found
    assert name in found.message, found


@then(parsers.parse("a share of {share:f} of {budget:d} episodes is {episodes:d}"))
def share_of(share: float, budget: int, episodes: int) -> None:
    assert scaled_budget(budget, share) == episodes


def test_a_meta_config_names_its_fields_and_refuses_unknown_kinds() -> None:
    with pytest.raises(ValidationError):
        CONFIG_ADAPTER.validate_python({"kind": "weights"})


# --- Old logs ------------------------------------------------------------------------------------


@given("the logs recorded before Phase 7")
def old_logs(ctx: Ctx) -> None:
    ctx.texts = [path.read_text(encoding="utf-8") for path in OLD_LOGS]


@when("they are loaded")
def they_load(ctx: Ctx) -> None:
    for text in ctx.texts:
        result = load(text)
        assert isinstance(result, Loaded), result
        ctx.loaded.append(result)


@then("every hash verifies")
def hashes_verify(ctx: Ctx) -> None:
    assert len(ctx.loaded) == len(OLD_LOGS)
    assert all(found.log for found in ctx.loaded)
