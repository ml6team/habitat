"""Step definitions for features/frontier.feature (design note 106). Offline: the reference
workspace on the stub profile, directly, and Phase 2's fake services, whose rollout ends an
episode by the models its modules ran on and records each module's usage under its endpoint's
role, so an option changes both the outcome and the price."""

import dataclasses
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import EpisodeSummary, Usage
from habitat_core.events import (
    EpisodeStarted,
    ExperimentStarted,
    FrontierArmDropped,
    FrontierBatchPlayed,
    FrontierChosen,
    Log,
)
from habitat_core.frontier_spec import (
    BASELINE,
    FRONTIER_WORK,
    draw_digest,
    episode_estimate,
    fits,
    frontier_run_name,
    load_frontier_spec,
    role_runs,
    selection_order,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.meter import parse_tag, purpose_of, tag_part
from habitat_core.model_arms import resolve_choices
from habitat_core.splits import lock_digest, open_tasks
from habitat_core.traces import meter_tag_of
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import run_frontier as cli_frontier
from habitat_control.lab_cli import run_meter
from habitat_control.shell.frontier import (
    FrontierRefusedError,
    FrontierResult,
    LoadedFrontier,
    load_frontier,
    run_frontier,
)
from habitat_control.shell.lab import spec_file
from habitat_control.shell.meter import EVERYTHING, RunMeter, Units
from habitat_control.shell.runner import (
    CandidateRefusedError,
    Settings,
    manifest,
    resolve,
    run_episode,
    split_lock,
)

from .fake_services import (
    REGISTRY,
    TEST_SPECS,
    FakeServices,
    copy_reference,
    model_choice,
    reference_models,
    settings_for,
)

scenarios("frontier.feature")

RUN = "commerce-demo"
STUB_URL = "http://stub:8080/v1"
AGENT = "gus"
DEPARTMENT = "retail"
SPEC = "frontier-check"
SEED = 0
# Each module's call in the fake world: its input tokens (of which cached) and its output
# tokens by reasoning effort. Priced on the stub, an episode costs about 0.0016 dollars with
# both modules on the small model at low effort and 0.0034 with resolve on the larger one.
INPUT, CACHED = 2_000, 1_600
OUTPUT = {"low": 150, "medium": 300, "high": 600}
# What a test spec assumes an episode costs before the run has measured one: the fake world's.
PRIOR_USD = 0.0025

# Whether an episode resolves its task, from the models its modules ran on (the rollout's
# `models`, by module).
World = Callable[[Mapping[str, Any]], bool]


@dataclass
class FrontierFakes:
    """Phase 2's fakes behind a lock (the runner plays a batch's episodes in parallel), with
    the episode's outcome set by `world` and each module's usage recorded under its endpoint's
    role (`<role>@<option>` on an option), as the real rollout records it (note 099)."""

    world: World
    inner: FakeServices = field(default_factory=FakeServices)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            answer = self.inner.handle(request)
            if request.url.path != "/episodes" or answer.status_code != 200:
                return answer
            body: dict[str, Any] = json.loads(request.content)
            models: dict[str, Any] = body["models"]
            session = self.inner.sessions[body["session_id"]]
            session["outcome"] = "pass" if self.world(models) else "fail"
            usage = tuple(
                Usage(
                    role=found["role"],
                    calls=1,
                    input_tokens=INPUT,
                    cached_input_tokens=CACHED,
                    output_tokens=OUTPUT[found["params"].get("reasoning_effort", "medium")],
                )
                for found in models.values()
            )
            summary = EpisodeSummary.model_validate(answer.json())
            found_summary = summary.model_copy(update={"usage": usage})
            return httpx.Response(200, json=found_summary.model_dump(mode="json"))


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        base = settings_for(self.root, self.data)
        self.settings: Settings = dataclasses.replace(
            base, profile="stub", environ={"FAKE_LLM_BASE_URL": STUB_URL}
        )
        self.fakes = FrontierFakes(world=self.resolve_unless_larger)
        self.refusal = ""
        self.result: FrontierResult | None = None
        self.meter: RunMeter | None = None
        self.budget_eur = 1.0

    def option_model(self, option: str) -> str:
        """The model the rollout is sent for a module on `option` (the stub's, directly)."""
        return resolve(self.settings, f"agent.{AGENT}.resolve", option).model

    def resolve_unless_larger(self, models: Mapping[str, Any]) -> bool:
        """The default world: resolve fails on the larger model and resolves on the others, so
        the larger model is both costlier and less successful, and the rule drops it."""
        return models["resolve"]["model"] != self.option_model("flash-low")

    def write_spec(self, roles: list[tuple[str, list[str]]], eur: float | None = None) -> None:
        spec = {
            "version": 0,
            "kind": "frontier",
            "profile": self.settings.profile,
            "agent": AGENT,
            "department": DEPARTMENT,
            "roles": [
                {"role": role, **model_choice(self.settings, AGENT, options)}
                for role, options in roles
            ],
            "batch": 6,
            "budget": {
                "eur": eur or self.budget_eur,
                "usd_per_eur": 1.10,
                "rate_date": "2026-10-15",
            },
            "seeds": [SEED],
            "priors": {"episode_usd": PRIOR_USD},
        }
        path = self.spec_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")

    def spec_path(self) -> Path:
        return spec_file(self.root, self.settings.workspace.habitat.constitution, SPEC)

    def loaded(self) -> LoadedFrontier:
        found = load_frontier(
            self.spec_path(), SPEC, models=self.settings.workspace.models,
            profile=self.settings.profile,
        )  # fmt: skip
        assert isinstance(found, LoadedFrontier), found
        return found

    def run_id(self) -> str:
        return frontier_run_name(SPEC, SEED)

    def run(self) -> None:
        self.meter = run_meter(self.settings, self.run_id())
        settings = dataclasses.replace(self.settings, meter=self.meter)
        self.result = run_frontier(
            settings, REGISTRY, self.loaded(), SEED, client=self.fakes.client
        )

    def refused_run(self) -> None:
        """Refused when the file loads (note 123: a model the profile does not serve) or when
        the run starts (B106.1)."""
        found = load_frontier(
            self.spec_path(), SPEC, models=self.settings.workspace.models,
            profile=self.settings.profile,
        )  # fmt: skip
        if isinstance(found, tuple):
            self.refusal = "; ".join(p.render() for p in found)
            return
        with pytest.raises(FrontierRefusedError) as raised:
            self.run()
        self.refusal = str(raised.value)

    def log(self, run: str | None = None) -> Log:
        found = load((self.data / (run or self.run_id()) / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found.log


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def payloads[T](log: Log, kind: type[T]) -> list[T]:
    return [e.payload for e in log if isinstance(e.payload, kind)]


# --- B106.1 and B106.4: a model choice per module ------------------------------------------


@given(parsers.parse('the agent "{agent}" with modules triage and resolve'))
def the_agent(ctx: Ctx, agent: str) -> None:
    assert manifest(ctx.settings, agent).modules == ("triage", "resolve")


@when(
    parsers.parse('an episode is asked to run with the option "{option}" for the module "{module}"')
)
def asked_for_module(ctx: Ctx, option: str, module: str) -> None:
    with pytest.raises(CandidateRefusedError) as raised:
        run_episode(
            ctx.settings, REGISTRY, department=DEPARTMENT, task_id="16", agent=AGENT, seed=SEED,
            run_id=RUN, client=ctx.fakes.client, model_options={module: option},
        )  # fmt: skip
    ctx.refusal = str(raised.value)


@then(parsers.parse('it is refused naming the module "{module}"'))
def refused_module(ctx: Ctx, module: str) -> None:
    assert module in ctx.refusal, ctx.refusal


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.fakes.inner.sessions == {}
    assert ctx.fakes.inner.rollouts == []


@when(parsers.parse('a frontier spec names the option "{option}" for the role "{role}"'))
def spec_names_option(ctx: Ctx, option: str, role: str) -> None:
    ctx.write_spec([(role, [option])])
    ctx.refused_run()


@then(parsers.parse('it is refused naming the option "{option}"'))
def refused_option(ctx: Ctx, option: str) -> None:
    assert f"'{option}'" in ctx.refusal, ctx.refusal
    no_session(ctx)
    assert not (ctx.data / ctx.run_id()).exists(), "a refused run records nothing"


@when(
    parsers.parse(
        'an episode runs with the option "{option}" for "{module}" and none for "{other}"'
    )
)
def episode_with_options(ctx: Ctx, option: str, module: str, other: str) -> None:
    assert other in manifest(ctx.settings, AGENT).modules
    run_episode(
        ctx.settings, REGISTRY, department=DEPARTMENT, task_id="16", agent=AGENT, seed=SEED,
        run_id=RUN, client=ctx.fakes.client, model_options={module: option},
    )  # fmt: skip


@then(
    parsers.parse(
        'the triage endpoint is the role "{role}" and the resolve endpoint the profile\'s own'
    )
)
def endpoints(ctx: Ctx, role: str) -> None:
    (body,) = ctx.fakes.inner.rollouts
    models: dict[str, Any] = body["models"]
    triage = ModelEndpoint.model_validate(models["triage"])
    assert triage.role == role
    assert triage.model == ctx.option_model(role.split("@", 1)[1])
    own = resolve(ctx.settings, f"agent.{AGENT}.resolve")
    found = ModelEndpoint.model_validate(models["resolve"])
    assert (found.role, found.model, found.base_url) == (own.role, own.model, own.base_url)
    assert found.params.get("reasoning_effort") == own.params.get("reasoning_effort")


@then(parsers.parse("the episode's start records the options {options}"))
def start_records(ctx: Ctx, options: str) -> None:
    (started,) = payloads(ctx.log(RUN), EpisodeStarted)
    assert started.model_options == json.loads(options)


# --- B106.2: the utility people own -----------------------------------------------------------


@given("a workspace without constitution/utility.yaml")
def without_utility(ctx: Ctx) -> None:
    (ctx.root / ctx.settings.workspace.habitat.constitution / "utility.yaml").unlink()


@when("a frontier run starts")
def run_starts(ctx: Ctx) -> None:
    ctx.write_spec([("resolve", ["lite-low", "flash-low"])])
    ctx.refused_run()


@then(parsers.parse('it is refused naming "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    assert name in ctx.refusal, ctx.refusal
    no_session(ctx)
    assert not (ctx.data / ctx.run_id()).exists(), "a refused run records nothing"


# --- B106.10, B106.3 and B106.11: the run ------------------------------------------------------


@given(
    parsers.parse(
        'a frontier spec over the roles "{first}" then "{second}" with options "{a}" and "{b}"'
    )
)
def spec_two_roles(ctx: Ctx, first: str, second: str, a: str, b: str) -> None:
    ctx.write_spec([(first, [a, b]), (second, [a, b])])


@given(parsers.parse('the fake rollout resolves every task when triage runs on "{option}"'))
def triage_world(ctx: Ctx, option: str) -> None:
    model = ctx.option_model(option)
    ctx.fakes.world = lambda models: models["triage"]["model"] == model


@given(
    parsers.parse(
        'a frontier spec over the role "{role}" with options "{a}" and "{b}" and a budget of '
        "{eur:g} euros"
    )
)
def spec_with_budget(ctx: Ctx, role: str, a: str, b: str, eur: float) -> None:
    ctx.budget_eur = eur
    ctx.write_spec([(role, [a, b])], eur)


@given(parsers.parse('a frontier spec over the role "{role}" with options "{a}" and "{b}"'))
def spec_one_role(ctx: Ctx, role: str, a: str, b: str) -> None:
    ctx.write_spec([(role, [a, b])])


@when("the frontier run finishes")
def run_finishes(ctx: Ctx) -> None:
    ctx.run()
    assert ctx.result is not None
    assert all(r.pick is not None for r in ctx.result.roles), ctx.result


@when("the frontier run plays")
def run_plays(ctx: Ctx) -> None:
    ctx.run()


def chosen(ctx: Ctx, role: str) -> FrontierChosen:
    (found,) = [c for c in payloads(ctx.log(), FrontierChosen) if c.role == role]
    return found


@then(parsers.parse('{role}\'s pick is "{option}"'))
def pick_is(ctx: Ctx, role: str, option: str) -> None:
    assert chosen(ctx, role).pick == option


@then(parsers.parse('every episode of {role}\'s search ran {earlier} on "{option}"'))
def searched_on_pick(ctx: Ctx, role: str, earlier: str, option: str) -> None:
    log = ctx.log()
    starts = {s.episode_id: s for s in payloads(log, EpisodeStarted)}
    episodes = [
        o.episode_id
        for b in payloads(log, FrontierBatchPlayed)
        if b.role == role
        for o in b.outcomes
    ]
    assert episodes, f"{role}'s search played nothing"
    for episode in episodes:
        options = starts[episode].model_options
        assert options.get(earlier) == option, options
    # The earlier role's own search ran the later role on the profile's route.
    for batch in payloads(log, FrontierBatchPlayed):
        if batch.role == earlier:
            assert all(role not in starts[o.episode_id].model_options for o in batch.outcomes)


def survivors(ctx: Ctx, role: str) -> set[str]:
    spec = ctx.loaded().spec
    (found,) = [r for r in spec.roles if r.role == role]
    dropped = {d.arm for d in payloads(ctx.log(), FrontierArmDropped) if d.role == role}
    return {BASELINE, *found.options} - dropped


@then("it stops for its budget before a batch the cap cannot hold")
def stops_for_budget(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.meter is not None
    (role,) = ctx.result.roles
    assert role.stopped == "budget", role
    spec = ctx.loaded().spec
    runs = role_runs(ctx.log())
    batches = runs["resolve"].batches
    assert batches, "the first batch fits the cap and is played"
    played = sum(len({o.task_id for o in b.outcomes}) for b in batches)
    lock = split_lock(ctx.settings)
    assert lock is not None
    assert played < len(open_tasks(lock, DEPARTMENT, "validation")), "tasks were left"
    spent = ctx.meter.total().usd
    assert spent <= spec.budget.usd
    remaining = min(spec.batch, len(open_tasks(lock, DEPARTMENT, "validation")) - played)
    estimate = episode_estimate(runs.values(), spec.priors.episode_usd)
    assert not fits(spent, estimate * len(survivors(ctx, "resolve")) * remaining, spec.budget)


@then("it picks among the arms that survived")
def picks_survivor(ctx: Ctx) -> None:
    found = chosen(ctx, "resolve")
    alive = survivors(ctx, "resolve")
    assert found.pick in alive
    assert set(found.utility) == alive


@then(
    "the run holds each batch, each drop and the pick, naming the split lock's and the draw's "
    "digests"
)
def holds_everything(ctx: Ctx) -> None:
    log = ctx.log()
    assert isinstance(log[1].payload, ExperimentStarted), "the run is an experiment's"
    batches = payloads(log, FrontierBatchPlayed)
    drops = payloads(log, FrontierArmDropped)
    assert [b.batch for b in batches] == list(range(len(batches)))
    assert drops, "the default world drops the costlier, less successful arm"
    assert {d.arm for d in drops} == {"flash-low"}
    assert all(d.reason in ("probability", "dominated") for d in drops)
    for drop in drops:
        later = [b for b in batches if b.batch > drop.batch]
        assert all(o.arm != drop.arm for b in later for o in b.outcomes), "a dropped arm plays on"
    starts = {s.episode_id: s for s in payloads(log, EpisodeStarted)}
    assert all(starts[o.episode_id].split == "validation" for b in batches for o in b.outcomes)
    lock = split_lock(ctx.settings)
    assert lock is not None
    ordered = selection_order(
        open_tasks(lock, DEPARTMENT, "validation"), seed=SEED, department=DEPARTMENT
    )
    played = [o.task_id for b in batches for o in b.outcomes if o.arm == BASELINE]
    assert played == list(ordered[: len(played)])
    found = chosen(ctx, "resolve")
    assert found.lock == lock_digest(lock)
    assert found.draw == draw_digest(
        ordered, lock=lock_digest(lock), department=DEPARTMENT, seed=SEED, batch=6
    )
    assert found.pick in found.utility
    assert set(found.h_ranges) <= set(found.utility)


@then("every episode's spend is on the meter under the model layer's work")
def on_the_meter(ctx: Ctx) -> None:
    assert ctx.meter is not None
    rollouts = ctx.fakes.inner.rollouts
    assert rollouts
    for body in rollouts:
        for found in body["models"].values():
            tag = parse_tag(meter_tag_of(ModelEndpoint.model_validate(found)))
            assert tag is not None
            assert (tag.account, tag.work) == (tag_part(ctx.run_id()), FRONTIER_WORK)
    assert purpose_of(FRONTIER_WORK) == "discovery"
    total = ctx.meter.spend(EVERYTHING).usd
    assert total > 0
    assert ctx.meter.spend(Units(works=(FRONTIER_WORK,))).usd == pytest.approx(total)
    recorded = sum(b.spend.usd for b in payloads(ctx.log(), FrontierBatchPlayed))
    assert recorded == pytest.approx(total, abs=1e-6)


# --- `habitat experiment <name> --plan` -------------------------------------------------------


def test_the_plan_names_the_arms_and_the_batch_and_spends_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """B106.3's numbers before a run: every role's arms, the batch, an estimate per batch and
    whether it fits the budget; nothing is played and no run is made."""
    ctx = Ctx(tmp_path)
    ctx.write_spec([("resolve", ["lite-low", "flash-low"])])
    cli_frontier(ctx.settings, SPEC, seed=None, report_only=False, plan_only=True)
    out = capsys.readouterr().out
    assert "resolve" in out
    for arm in (BASELINE, "lite-low", "flash-low"):
        assert arm in out
    assert "18 episodes" in out  # 3 arms x 6 tasks
    assert "€1.00" in out
    assert ctx.fakes.inner.calls == []
    assert not (ctx.data / ctx.run_id()).exists()


def test_the_reference_live_check_loads_and_fits_its_first_batch() -> None:
    """The L1 live check's spec is a frontier spec of the reference workspace."""
    path = TEST_SPECS / "constitution"
    data = yaml.safe_load((path / "experiments" / "frontier-retail.yaml").read_text())
    resolved = resolve_choices(data, reference_models(), "fast", "experiments/frontier-retail.yaml")
    assert not isinstance(resolved, tuple), resolved
    spec = load_frontier_spec(resolved.data, "experiments/frontier-retail.yaml")
    assert not isinstance(spec, tuple), spec
    assert (spec.agent, spec.department, spec.batch, spec.budget.eur) == ("gus", "retail", 6, 2.0)
    assert [(r.role, r.options) for r in spec.roles] == [
        ("resolve", ("lite-low", "lite-high", "flash-low"))
    ]
    arms = 1 + len(spec.roles[0].options)
    assert fits(0.0, spec.priors.episode_usd * arms * spec.batch, spec.budget)
