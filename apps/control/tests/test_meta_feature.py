"""Step definitions for features/meta.feature (design note 049). Offline: fake services
behind every job API; scripted context and meta learners call the job APIs over HTTP."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from habitat_core.context import context_id
from habitat_core.events import (
    ArtefactPromoted,
    CandidateProposed,
    EpisodeStarted,
    ExperimentStarted,
    MetaEvaluated,
)
from habitat_core.harness import HarnessProfile, profile_id
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    MetaConfig,
    improver_config_id,
    seed_config,
)
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.meta import MetaRound, ProbeLedger, create_meta_app, improve_meta
from habitat_control.shell.runner import EpisodeError

from .fake_services import HARNESS, REGISTRY
from .meta_steps import (
    ASKS,
    RUN,
    SEED_CONTEXT,
    Ctx,
    activate_context,
    scripted_meta_learner,
    seed_active,
)

scenarios("meta.feature")

TOKEN = "meta-token"
MINIBATCH_5 = CONFIG_ADAPTER.validate_python({"kind": "gepa", "minibatch": 5})


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seeded(ctx: Ctx, agent: str) -> None:
    seed_active(ctx, agent)


@given(parsers.parse('budgets that cap a "{kind}" round at {cap:d} episodes'))
def capped(ctx: Ctx, kind: str, cap: int) -> None:
    ctx.edit_constitution("budgets.yaml", {"rounds": {kind: cap}})


@given(parsers.parse('a meta job API for "{kind}" configs probing "{agent}"'))
def meta_api(ctx: Ctx, kind: ImproverKind, agent: str) -> None:
    app = create_meta_app(
        ctx.settings(), REGISTRY, run_id=RUN, kind=kind, probe_agent=agent, token=TOKEN,
        label="meta-test", meta=MetaConfig(), learners=ctx.learners(), ledger=ProbeLedger(),
        probe_kind="gepa" if kind == "meta" else None, client=ctx.fakes.client,
    )  # fmt: skip
    ctx.result = TestClient(app)


def post(ctx: Ctx, body: dict[str, object], token: str | None = TOKEN) -> None:
    headers = {"authorization": f"Bearer {token}"} if token else {}
    ctx.response = ctx.result.post("/jobs/meta-evaluations", json=body, headers=headers)


@when("a meta-evaluation arrives without the token")
def no_token(ctx: Ctx) -> None:
    post(ctx, {"config": seed_config("gepa").model_dump(mode="json"), "seed": 0}, token=None)


@then("it is refused as unauthorised")
def unauthorised(ctx: Ctx) -> None:
    assert ctx.response.status_code == 401


@when(parsers.parse('a meta-evaluation asks for the seed "{kind}" config on seed {seed:d}'))
def other_kind(ctx: Ctx, kind: ImproverKind, seed: int) -> None:
    post(ctx, {"config": seed_config(kind).model_dump(mode="json"), "seed": seed})


@when(
    parsers.parse(
        'a meta-evaluation asks for a "{kind}" config with budget {budget:d} on seed {seed:d}'
    )
)
def over_cap(ctx: Ctx, kind: str, budget: int, seed: int) -> None:
    config = CONFIG_ADAPTER.validate_python({"kind": kind, "budget": budget})
    post(ctx, {"config": config.model_dump(mode="json"), "seed": seed})


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    if ctx.error is not None:
        assert text in str(ctx.error)
        return
    assert ctx.response.status_code == 422, ctx.response.text
    assert text in ctx.response.text


@then("no probe run was started")
def no_probe_run(ctx: Ctx) -> None:
    assert ctx.probe_runs() == []


@given(
    parsers.parse(
        'a meta learner that evaluates the seed "{kind}" config and one with minibatch 5 on '
        "seeds 0 and 1"
    )
)
def plain_learner(ctx: Ctx, kind: str) -> None:
    ctx.meta_learner = scripted_meta_learner(ctx, layered=False)


@given("a context learner that finds the better instruction only with a minibatch of at least 5")
def finds_better(ctx: Ctx) -> None:
    ctx.finds_better = True


@given("a context learner that never finds a better instruction")
def never_better(ctx: Ctx) -> None:
    ctx.finds_better = False


def meta_round(
    ctx: Ctx, kind: ImproverKind, agent: str, probe_kind: ImproverKind | None = None
) -> None:
    ctx.result = improve_meta(
        ctx.settings(), REGISTRY, kind=kind, probe_agent=agent, run_id=RUN,
        learner=ctx.meta_learner, learners=ctx.learners(), probe_kind=probe_kind,
        client=ctx.fakes.client,
    )  # fmt: skip


@when(parsers.parse('a meta round is asked for "{kind}" probing "{agent}"'))
def asked(ctx: Ctx, kind: ImproverKind, agent: str) -> None:
    try:
        meta_round(ctx, kind, agent)
    except EpisodeError as error:
        ctx.error = error


@when(parsers.parse('a meta round runs for "{kind}" probing "{agent}"'))
def runs(ctx: Ctx, kind: ImproverKind, agent: str) -> None:
    meta_round(ctx, kind, agent)


@then("the meta learner never started")
def learner_never(ctx: Ctx) -> None:
    assert ctx.meta_requests == []


def probes(ctx: Ctx, run: str = RUN) -> list[MetaEvaluated]:
    return [e.payload for e in ctx.log(run) if isinstance(e.payload, MetaEvaluated)]


@then("every probe ran in the probe run of its seed, which starts with ExperimentStarted")
def probe_runs(ctx: Ctx) -> None:
    found = probes(ctx)
    assert found
    for probe in found:
        assert probe.probe_run == f"{probe.round}-s{probe.seed}"
        log = ctx.log(probe.probe_run)
        assert isinstance(log[1].payload, ExperimentStarted)
        assert log[1].payload.arm == "probe"


@then("the probe runs hold train and validation episodes only, and no promotion but seeds")
def quarantined(ctx: Ctx) -> None:
    for run in {p.probe_run for p in probes(ctx)}:
        log = ctx.log(run)
        splits = {e.payload.split for e in log if isinstance(e.payload, EpisodeStarted)}
        assert splits
        assert splits <= {"train", "validation"}
        promotions = [e.payload for e in log if isinstance(e.payload, ArtefactPromoted)]
        assert all(p.gate is None and p.reason == "seed" for p in promotions)


@then("every probe is recorded in the workspace run with its seed, probe run and rollouts")
def recorded(ctx: Ctx) -> None:
    found = probes(ctx)
    configs = {improver_config_id(seed_config("gepa")), improver_config_id(MINIBATCH_5)}
    assert {(p.config, p.seed) for p in found} == {(c, s) for c in configs for s in (0, 1)}
    assert all(p.purpose == "search" and p.rollouts == 2 for p in found)
    assert {p.improver_config for p in found} == {improver_config_id(seed_config("meta"))}


@then(
    "the probes of the config with minibatch 5 gained 1.0 over 2 rollouts and the seed's gained 0"
)
def gains(ctx: Ctx) -> None:
    found = probes(ctx)
    better = [p for p in found if p.config == improver_config_id(MINIBATCH_5)]
    seed = [p for p in found if p.config == improver_config_id(seed_config("gepa"))]
    assert [(p.gain, p.rollouts) for p in better] == [(1.0, 2), (1.0, 2)]
    assert all(p.best is not None for p in better)
    assert [p.gain for p in seed] == [0.0, 0.0]


@then(
    parsers.parse(
        'the config with minibatch 5 is proposed on the improver layer by "{improver}" with the '
        'seed "{meta}" config as its producer'
    )
)
def proposed(ctx: Ctx, improver: str, meta: ImproverKind) -> None:
    found = [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == "improver"
    ]
    assert [(p.agent, p.candidate, p.improver, p.improver_config) for p in found] == [
        ("gepa", improver_config_id(MINIBATCH_5), improver, improver_config_id(seed_config(meta)))
    ]


def outcome(ctx: Ctx) -> MetaRound:
    assert isinstance(ctx.result, MetaRound)
    return ctx.result


@then("the round puts the config with minibatch 5 forward for the gate")
def forward(ctx: Ctx) -> None:
    assert outcome(ctx).best == improver_config_id(MINIBATCH_5)
    assert outcome(ctx).rollouts == 8


@then(
    'the active "gepa" config and the active artefacts of "ava" in the workspace run are unchanged'
)
def unchanged(ctx: Ctx) -> None:
    found = registry(ctx.log())
    assert active_artefact(found, "gepa", "improver") == improver_config_id(seed_config("gepa"))
    assert active_artefact(found, "ava", "context") == context_id(SEED_CONTEXT)
    seed_profile = profile_id(HarnessProfile(agent="ava", harness=HARNESS))
    assert active_artefact(found, "ava", "harness") == seed_profile


@given(parsers.parse('"{agent}"\'s active context in the workspace run is a promoted candidate'))
def promoted_context(ctx: Ctx, agent: str) -> None:
    ctx.error = None
    ctx.promoted = activate_context(ctx, "Follow the policy. Greet the customer by name.")


@then("every probe run starts from that context and the workspace run's active harness")
def starts_from(ctx: Ctx) -> None:
    workspace = registry(ctx.log())
    harness = active_artefact(workspace, "ava", "harness")
    for run in {p.probe_run for p in probes(ctx)}:
        log = ctx.log(run)
        started = next(e.payload for e in log if isinstance(e.payload, ExperimentStarted))
        assert started.overrides["start"] == {"context": ctx.promoted, "harness": harness}
        seeds = [
            e.payload
            for e in log
            if isinstance(e.payload, ArtefactPromoted) and e.payload.gate is None
        ]
        assert {(p.layer, p.artefact) for p in seeds} >= {
            ("context", ctx.promoted),
            ("harness", harness),
        }


@then("every probe round started from that context")
def round_started(ctx: Ctx) -> None:
    assert all(p.start == ctx.promoted for p in probes(ctx))


@then("no config is put forward for the gate")
def nothing_forward(ctx: Ctx) -> None:
    assert outcome(ctx).best is None


# --- Level 3 ------------------------------------------------------------------------------------


@given(
    "a meta learner that, at level 2, proposes a meta config asking for a larger minibatch, and "
    "at level 1, proposes a minibatch of 5 only when asked"
)
def layered(ctx: Ctx) -> None:
    ctx.meta_learner = scripted_meta_learner(ctx, layered=True)


@when(parsers.parse('a meta round runs for "{kind}" probing "{agent}" over "{probe}" configs'))
def level_three(ctx: Ctx, kind: ImproverKind, agent: str, probe: ImproverKind) -> None:
    meta_round(ctx, kind, agent, probe)


ASKING = MetaConfig(objective_addition=ASKS)


@then(
    parsers.parse(
        "the meta config asking for a larger minibatch is proposed on the improver layer for "
        '"{kind}" by "{improver}"'
    )
)
def level_two_proposed(ctx: Ctx, kind: str, improver: str) -> None:
    found = [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == "improver"
    ]
    seed_meta = improver_config_id(seed_config("meta"))
    assert [(p.agent, p.candidate, p.improver, p.parent, p.improver_config) for p in found] == [
        (kind, improver_config_id(ASKING), improver, seed_meta, seed_meta)
    ]
    assert outcome(ctx).best == improver_config_id(ASKING)


@then(
    parsers.parse(
        'its probes are recorded with the kind "{kind}", and each probe run holds a nested meta '
        'round over "{inner}"'
    )
)
def nested(ctx: Ctx, kind: str, inner: str) -> None:
    found = probes(ctx)
    assert {p.kind for p in found} == {kind}
    asking = [p for p in found if p.config == improver_config_id(ASKING)]
    assert asking
    assert all(p.gain > 0 for p in asking)
    for probe in found:
        nested_probes = probes(ctx, probe.probe_run)
        assert nested_probes
        assert {p.kind for p in nested_probes} == {inner}


@then("the nested rounds' own probe runs hold the episodes")
def nested_episodes(ctx: Ctx) -> None:
    for probe in probes(ctx):
        for inner in probes(ctx, probe.probe_run):
            log = ctx.log(inner.probe_run)
            assert any(isinstance(e.payload, EpisodeStarted) for e in log)
    # Only the seed episode of the Given: probe episodes stay out of the workspace run.
    assert sum(isinstance(e.payload, EpisodeStarted) for e in ctx.log()) == 1
