"""The workshop's parts in a harness round that searches code (design note 109). Offline.

What the scenarios of coding_agent.feature do not reach: the learner's side of B109.1 and B109.2
(a bundle refused locally or at a rung scores 0 and runs no episode, and climbs once), the
profile a passing child runs with, the job client's ladder endpoint, admission's deny cases
(B109.7), retirement (B109.10), the reserve of four minibatches, the action parser, GEPA's own
reflection for the settings, and a round's allowance.
"""

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from gepa.optimize_anything import (
    _build_reflection_prompt_template,  # pyright: ignore[reportPrivateUsage]
)
from gepa.proposer.reflective_mutation.reflection_lm import StatelessReflectionLM
from gepa.strategies.instruction_proposal import InstructionProposalSignature
from habitat_core.broker import AUDIT_START, Allowed, BrokerRequest, audit_entry
from habitat_core.domain import Message, ModelEndpoint, ToolCall
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import (
    HarnessRequest,
    JobResult,
    LadderRequest,
    LadderResult,
    LearnTask,
    ProposedHarness,
)
from habitat_core.plugin_kinds import Manifest
from habitat_core.weakness import Cluster
from habitat_core.workshop import Bundle, BundlePlugin, bundle_text

from habitat_learn.core.acceptance import EpisodeCost
from habitat_learn.core.allowance import WITH_ADMISSION, iteration_fits
from habitat_learn.core.bundles import fired_counts, known_ids, merged_plugins, retirement
from habitat_learn.core.coding import (
    TURN_LIMIT,
    Action,
    draft_problem,
    listing,
    parse_action,
    start,
    step,
)
from habitat_learn.core.harness import background, objective
from habitat_learn.core.workspace import Workspace
from habitat_learn.shell.coding_agent import CodingAgent
from habitat_learn.shell.harness_round import HarnessEvaluator, candidate_key, run_harness_round
from habitat_learn.shell.jobs import (
    JobClient,
    JobDefectError,
    JobError,
    JobsUnavailableError,
    RoundStopped,
)
from habitat_learn.shell.models import Models
from habitat_learn.shell.round_budget import CostLedger, ReservingStopper, SecondMinibatch
from habitat_learn.shell.workshop import Workshop

from .archives import HARNESS
from .workshop_jobs import (
    GUARD,
    GUARD_ID,
    SUITE,
    TOOLS,
    Admissions,
    ScriptedAPI,
    ScriptedLM,
    action,
    drafts_the_guard,
    guard_source,
    manifest_of,
    played,
)

ID = "sha256:" + "b" * 64
V1 = "sha256:" + "c" * 64
FINDER_ID = "sha256:" + "d" * 64
CODING = ModelEndpoint(role="reflect.code", model="scripted", base_url="http://x", governed=False)
SETTINGS = ModelEndpoint(
    role="reflect.harness", model="scripted", base_url="http://x", governed=False
)
NOOP = BundlePlugin.model_validate(
    {
        "source": "def on_call(event, state):\n    return None\n",
        "manifest": {"kind": "error_blocking"},
    }
)


def quiet(_: str) -> None:
    pass


def train(task_id: str) -> LearnTask:
    return LearnTask(department="retail", task_id=task_id, split="train")


def validation(task_id: str) -> LearnTask:
    return LearnTask(department="retail", task_id=task_id, split="validation")


def request(tmp: Path | None = None, **changes: Any) -> HarnessRequest:
    fields: dict[str, Any] = {
        "agent": "ava",
        "round": "h1",
        "active": HarnessProfile(
            agent="ava",
            harness=HARNESS,
            settings=HarnessSettings(plugins={"noop": ID, "legacy": V1}),
        ),
        "envelope": HarnessEnvelope(),
        "train": (train("c1"), train("p1"), train("c2"), train("m1"), train("p2")),
        "validation": (validation("v1"), validation("v2")),
        "budget": 24,
        "minibatch": 2,
        "seed": 3,
        "reflection": SETTINGS,
        "jobs_url": "http://jobs",
        "run_dir": str(tmp / "round") if tmp is not None else None,
        "bundle": {"noop": NOOP},
        "coding": CODING,
        "tools": TOOLS,
        "suites": {GUARD: SUITE},
        **changes,
    }
    return HarnessRequest.model_validate(fields)


def workshop(api: ScriptedAPI, found: HarnessRequest | None = None) -> Workshop:
    """A workshop whose round saw two failed cancels and a failed exchange."""
    shop = Workshop(found or request(), api, log=quiet)
    shop.seen("seed", played(train("c1"), "e-1"))
    shop.seen("seed", played(train("c2"), "e-2"))
    shop.seen("seed", played(train("m1"), "e-3"))
    return shop


def harness_cluster(shop: Workshop) -> Cluster:
    (found,) = shop.harness_clusters()
    return found


def guard_child(
    shop: Workshop,
    *,
    cluster: str | None = None,
    episodes: list[str] | None = None,
    kind: str | None = None,
    name: str = GUARD,
) -> str:
    target = harness_cluster(shop)
    manifest = manifest_of(cluster or target.id, episodes or list(target.episodes))
    if kind is not None:
        manifest = Manifest.model_validate({**manifest.model_dump(mode="json"), "kind": kind})
    plugin = BundlePlugin(source=guard_source(), manifest=manifest)
    return bundle_text(Bundle(plugins={**shop.seed_bundle.plugins, name: plugin}))


def two(shop: Workshop, bundle: str) -> dict[str, str]:
    return {"bundle": bundle, "settings": settings_text(shop.request.active.settings)}


# --- B109.1, B109.2: refused before any episode -----------------------------------------------


def test_a_bundle_that_fails_a_rung_scores_0_with_its_reasons_and_runs_no_episode() -> None:
    api = ScriptedAPI(ladder_fails=True)
    shop = workshop(api)
    child = guard_child(shop)
    shop.proposed(child, shop.seed)
    evaluator = HarnessEvaluator(shop.request, api, log=quiet, workshop=shop)
    found = [evaluator(two(shop, child), train(t)) for t in ("c1", "p1")]
    assert [score for score, _ in found] == [0.0, 0.0]
    error = str(found[0][1]["Error"])
    assert "failed at the suite rung" in error
    assert "a cancel before the lookup went through" in error
    assert api.episodes == []
    assert evaluator.episodes == 0
    assert len(api.ladders) == 1, "a distinct bundle climbs once"
    assert "Failed the ladder" in shop.workspace(shop.seed).files["results/1.md"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"cluster": "DB/missing_write/orders"}, "not a cluster this round routed to harness code"),
        ({"episodes": ["e-1", "e-3"]}, "e-3, an episode outside its cluster"),
        ({"kind": "error_blocking"}, "not a kind its cluster's surface allows"),
        ({"name": "noop"}, "noop is a plugin a person approved"),
    ],
)
def test_a_proposal_the_workshops_rules_refuse_never_reaches_the_ladder(
    change: dict[str, Any], reason: str
) -> None:
    api = ScriptedAPI()
    shop = workshop(api, request(approved=("noop",)))
    child = guard_child(shop, **change)
    shop.proposed(child, shop.seed)
    evaluator = HarnessEvaluator(shop.request, api, log=quiet, workshop=shop)
    score, info = evaluator(two(shop, child), train("c1"))
    assert score == 0.0
    assert reason in str(info["Error"])
    assert api.ladders == []
    assert api.episodes == []


def test_the_seeds_bundle_climbs_nothing_and_runs_with_the_active_plugins() -> None:
    api = ScriptedAPI()
    shop = workshop(api)
    evaluator = HarnessEvaluator(shop.request, api, log=quiet, workshop=shop)
    score, _ = evaluator(two(shop, shop.seed), train("p1"))
    assert score == 1.0
    assert api.ladders == []
    (ran,) = api.episodes
    assert ran.profile is not None
    assert ran.profile.settings.plugins == {"noop": ID, "legacy": V1}


# --- §1: the profile a passing child runs with ------------------------------------------------


def test_a_passing_child_names_its_parents_ids_and_the_one_control_registered() -> None:
    api = ScriptedAPI()
    shop = workshop(api)
    child = guard_child(shop)
    shop.proposed(child, shop.seed)
    found = shop.profile(shop.request.active, child)
    assert isinstance(found, HarnessProfile)
    assert found.settings.plugins == {"noop": ID, "legacy": V1, GUARD: GUARD_ID}
    (asked,) = api.ladders
    assert asked.parent == {"noop": NOOP}
    assert set(asked.bundle) == {"noop", GUARD}


def test_a_plugin_the_child_removed_is_dropped_and_one_without_an_id_is_refused() -> None:
    seed = Bundle(plugins={"noop": NOOP})
    known = known_ids(seed, {"noop": ID})
    assert merged_plugins({"noop": ID, "legacy": V1}, seed, Bundle(), {}, known) == {"legacy": V1}
    other = Bundle(plugins={"other": NOOP})
    refused = merged_plugins({"noop": ID}, seed, other, {}, known)
    assert isinstance(refused, str)
    assert "other" in refused
    assert merged_plugins({"noop": ID}, seed, other, {"other": GUARD_ID}, known) == {
        "other": GUARD_ID
    }


# --- §6: the job client's ladder ----------------------------------------------------------------


def test_the_job_client_climbs_through_the_ladder_endpoint_with_the_rounds_token() -> None:
    sent: list[httpx.Request] = []
    answer = LadderResult(passed=True, plugins={GUARD: GUARD_ID})

    def handle(found: httpx.Request) -> httpx.Response:
        sent.append(found)
        return httpx.Response(200, json=answer.model_dump(mode="json"))

    client = httpx.Client(base_url="http://jobs", transport=httpx.MockTransport(handle))
    asked = LadderRequest(bundle={"noop": NOOP}, parent={})
    assert JobClient("http://jobs", "t1", client).ladder(asked) == answer
    (made,) = sent
    assert (made.method, made.url.path) == ("POST", "/jobs/plugins/ladder")
    assert made.headers["authorization"] == "Bearer t1"
    assert LadderRequest.model_validate_json(made.content) == asked


@pytest.mark.parametrize(
    ("status", "error"),
    [(409, RoundStopped), (422, JobError), (500, JobDefectError), (503, JobsUnavailableError)],
)
def test_the_ladders_answers_mean_what_an_episodes_do(
    status: int, error: type[BaseException]
) -> None:
    body = {"cause": "allowance_spent", "text": "spent"} if status == 409 else {"detail": "no"}
    client = httpx.Client(
        base_url="http://jobs",
        transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body)),
    )
    with pytest.raises(error):
        JobClient("http://jobs", "t", client).ladder(LadderRequest(bundle={}))


# --- B109.7: admission on a second minibatch ----------------------------------------------------


class State:
    """GEPA's state as acceptance reads it: the candidates and the evaluations so far."""

    def __init__(self, parent: dict[str, str]) -> None:
        self.program_candidates = [parent]
        self.total_num_evals = 0

    def increment_evals(self, count: int) -> None:
        self.total_num_evals += count


TRAIN = [train(t) for t in ("c1", "c2", "p1", "p2", "m1")]
PARENT = {"bundle": "parent", "settings": "s"}
CHILD = {"bundle": "child", "settings": "s"}


def admission(
    child_score: float,
    *,
    excluded: tuple[str, ...] = ("retail/c1", "retail/c2"),
    accepts: bool = True,
    child: dict[str, str] = CHILD,
) -> tuple[bool, State, list[Any], list[tuple[str, str]]]:
    decided: list[Any] = []
    played_on: list[tuple[str, str]] = []
    ledger = CostLedger()

    def evaluate(candidate: dict[str, str], task: LearnTask) -> float:
        score = 1.0 if candidate["bundle"] == "parent" else child_score
        played_on.append((candidate["bundle"], task.task_id))
        ledger.record(candidate_key(candidate), task, EpisodeCost(score=score, tokens=100))
        return score

    criterion = SecondMinibatch(
        criterion=SimpleNamespace(should_accept=lambda _p, _s: accepts),
        evaluate=evaluate,
        trainset=TRAIN,
        ledger=ledger,
        key=candidate_key,
        tie_saving=None,
        seed=0,
        excluded=lambda _c, _p: excluded,
        decided=lambda _c, found: decided.append(found),
    )
    state = State(PARENT)
    proposal = SimpleNamespace(candidate=child, parent_program_ids=[0], subsample_indices=[0, 1])
    return criterion.should_accept(proposal, state), state, decided, played_on


def test_a_child_that_loses_on_the_second_minibatch_is_not_admitted() -> None:
    admitted, state, decided, played_on = admission(0.0)
    assert not admitted
    (found,) = decided
    assert not found.admitted
    assert len(found.second) == 2
    assert not set(found.second) & {"train/retail/c1/base", "train/retail/c2/base"}
    assert state.total_num_evals == 4
    assert {t for _, t in played_on} <= {"p1", "p2", "m1"}
    assert sorted(b for b, _ in played_on) == ["child", "child", "parent", "parent"]


def test_a_child_that_ties_or_wins_on_the_second_minibatch_is_admitted() -> None:
    assert admission(1.0)[0]


def test_with_no_train_task_left_to_draw_a_child_is_not_admitted() -> None:
    admitted, state, decided, played_on = admission(
        1.0, excluded=("retail/p1", "retail/p2", "retail/m1")
    )
    assert not admitted
    assert decided[0].second == ()
    assert played_on == []
    assert state.total_num_evals == 0


def test_a_settings_child_or_a_rejected_one_plays_no_second_minibatch() -> None:
    settings_child = {"bundle": "parent", "settings": "s2"}
    admitted, _, decided, played_on = admission(0.0, child=settings_child)
    assert admitted
    assert (decided, played_on) == ([], [])
    rejected, _, decided, played_on = admission(1.0, accepts=False)
    assert not rejected
    assert (decided, played_on) == ([], [])


def test_a_round_that_searches_code_reserves_four_minibatches() -> None:
    assert WITH_ADMISSION == 4
    assert iteration_fits(2, 2, 2, 12, WITH_ADMISSION)
    assert not iteration_fits(3, 2, 2, 12, WITH_ADMISSION)
    stopper = ReservingStopper(12, 2, 2, WITH_ADMISSION)
    assert stopper(SimpleNamespace(i=-1, total_num_evals=3))
    assert not stopper(SimpleNamespace(i=-1, total_num_evals=2))


# --- B109.10: retirement ------------------------------------------------------------------------


def guarded_selection() -> list[JobResult]:
    profile = HarnessProfile(
        agent="ava", harness=HARNESS, settings=HarnessSettings(plugins={GUARD: GUARD_ID})
    )
    return [played(validation("v1"), "e-9", profile)]


def best() -> ProposedHarness:
    guard = BundlePlugin(source=guard_source(), manifest=manifest_of("x", ["e-1"]))
    return ProposedHarness(
        settings=HarnessSettings(plugins={"noop": ID, GUARD: GUARD_ID, "legacy": V1}),
        parents=(0,),
        validation=1.0,
        bundle={"noop": NOOP, GUARD: guard},
    )


def test_a_plugin_that_never_fired_in_the_bests_selection_episodes_is_retired() -> None:
    found, names = retirement(best(), guarded_selection())
    assert names == ("noop",)
    assert found.bundle is not None
    assert set(found.bundle) == {GUARD}
    assert found.settings.plugins == {GUARD: GUARD_ID, "legacy": V1}
    assert found.validation == 1.0


def test_a_persons_plugin_stays_and_without_selection_episodes_nothing_is_retired() -> None:
    assert retirement(best(), guarded_selection(), frozenset({"noop"})) == (best(), ())
    assert retirement(best(), ()) == (best(), ())


def test_a_composite_tool_fires_by_its_broker_calls_and_its_tools_calls() -> None:
    manifest = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "examples/commerce-demo/plugins/find_order.manifest.json"
        ).read_text(encoding="utf-8")
    )
    finder = BundlePlugin(source="", manifest=Manifest.model_validate(manifest))
    bundle = Bundle(plugins={"finder": finder, "noop": NOOP})
    found = played(validation("v2"), "e-7")
    summary = found.archive.summary
    assert summary is not None
    entry = audit_entry(
        AUDIT_START,
        BrokerRequest(plugin=FINDER_ID, tool="get_order_details", arguments={}),
        Allowed(write=False),
        "{}",
    )
    record = found.archive.record
    transcript = (
        Message(role="customer", content="Where is my order?"),
        ToolCall(id="f0", name="find_order", arguments={"email": "a@b", "order_id": "#W1"}),
    )
    archive = found.archive.model_copy(
        update={
            "summary": summary.model_copy(update={"broker_audit": (entry,)}),
            "record": record.model_copy(update={"transcript": transcript}),
        }
    )
    counts = fired_counts(
        bundle,
        {"finder": FINDER_ID, "noop": ID},
        [found.model_copy(update={"archive": archive})],
    )
    assert counts == {"finder": 2, "noop": 0}


# --- §5: the loop's pure parts ------------------------------------------------------------------


def test_an_action_is_read_from_a_fenced_block_bare_json_or_not_at_all() -> None:
    assert parse_action(action(tool="check")) == Action(tool="check")
    assert parse_action('I will list. {"tool": "list", "dir": "clusters"}') == Action(
        tool="list", path="clusters"
    )
    assert parse_action("I am done.") is None
    refused = parse_action(action(tool="run", path="x"))
    assert isinstance(refused, str)
    assert refused.startswith("refused")
    manifest = {"kind": "prerequisite_guard"}
    written = parse_action(action(tool="write", path="draft/g/manifest.json", text=manifest))
    assert isinstance(written, Action)
    assert json.loads(written.text) == manifest


@pytest.mark.parametrize(
    "path",
    [
        "draft/../bundle/noop/plugin.py",
        "/draft/g/plugin.py",
        "draft/g/notes.md",
        "bundle/noop/plugin.py",
        "draft/plugin.py",
    ],
)
def test_a_write_goes_to_the_drafts_two_files_only(path: str) -> None:
    assert draft_problem(path) is not None
    assert draft_problem("draft/g/plugin.py") is None
    assert draft_problem("draft/g/manifest.json") is None


def test_a_listing_names_files_and_directories_and_the_loop_ends_at_its_limit() -> None:
    tree = {"protocol.md": "p", "clusters/a.md": "a", "clusters/b.md": "b"}
    assert listing(tree, ".") == "./\n- clusters/\n- protocol.md"
    assert listing(tree, "clusters") == "clusters/\n- a.md\n- b.md"
    assert listing(tree, "../x").startswith("no such directory")
    loop = start(Workspace(files=tree), Bundle(), ())
    for _ in range(TURN_LIMIT):
        assert not loop.ended
        loop = step(loop, action(tool="read", path="protocol.md"))
    assert loop.ended
    assert loop.turns == TURN_LIMIT
    assert loop.observations == ("p",) * TURN_LIMIT


# --- §5: the settings component is GEPA's own reflection ---------------------------------------


def test_the_settings_component_is_reflected_exactly_as_gepa_would() -> None:
    found = request()
    template = _build_reflection_prompt_template(
        objective=objective(found.objective_addition, found.limits),
        background=background(found.envelope, found.background_addition, found.sessions),
    )
    prompts: list[Any] = []

    def model(prompt: Any) -> str:
        prompts.append(prompt)
        return '```json\n{"max_steps": 20}\n```'

    def code(prompt: Any) -> str:
        raise AssertionError("the settings component calls no coding model")

    agent = CodingAgent(
        Workshop(found, None, log=quiet), code, StatelessReflectionLM(model, template), log=quiet
    )
    records = [{"Task": "retail task 1", "Feedback": "Outcome: fail."}]
    proposal, nxt = agent.reflect(
        {"bundle": "{}", "settings": "SETTINGS"}, {"settings": records}, ["settings"]
    )
    assert nxt is agent
    assert prompts == [
        InstructionProposalSignature.prompt_renderer(
            {
                "current_instruction_doc": "SETTINGS",
                "dataset_with_feedback": records,
                "prompt_template": template,
            }
        )
    ]
    assert proposal.new_texts == {"settings": '{"max_steps": 20}'}


# --- Rounds: the allowance, retirement, and no coding call without a harness-code cluster ------


def coded_round(
    tmp: Path,
    budget: int,
    reply: Callable[[list[dict[str, Any]], int], str],
    api: ScriptedAPI | None = None,
    **changes: Any,
) -> tuple[ScriptedAPI, Any, ScriptedLM]:
    api = api if api is not None else ScriptedAPI()
    transport = httpx.MockTransport(api.handle)
    jobs = JobClient("http://jobs", "t", httpx.Client(base_url="http://jobs", transport=transport))
    coding = ScriptedLM(reply)
    settings = ScriptedLM(lambda _m, _n: "No change.")

    def build(endpoint: ModelEndpoint) -> ScriptedLM:
        return coding if endpoint.role == CODING.role else settings

    found = run_harness_round(
        request(tmp, budget=budget, **changes),
        jobs,
        log=quiet,
        models=Models(build=build, admission=Admissions()),
    )
    return api, found, coding


@pytest.mark.parametrize("budget", range(12, 27, 2))
def test_a_round_that_searches_code_never_runs_more_episodes_than_its_allowance(
    tmp_path: Path, budget: int
) -> None:
    api, found, _ = coded_round(tmp_path, budget, drafts_the_guard)
    assert len(api.episodes) <= budget
    assert found.episodes == len(api.episodes)


def test_the_best_is_frozen_without_the_plugins_that_never_fired(tmp_path: Path) -> None:
    _, found, _ = coded_round(tmp_path, 24, drafts_the_guard)
    best_one = found.candidates[found.best]
    assert found.best != 0
    assert found.retired == ("noop",)
    assert best_one.bundle is not None
    assert set(best_one.bundle) == {GUARD}
    assert best_one.settings.plugins == {"legacy": V1, GUARD: GUARD_ID}
    seed = found.candidates[0]
    assert seed.bundle == {"noop": NOOP}
    assert seed.settings.plugins == {"noop": ID, "legacy": V1}


def test_without_a_harness_code_cluster_the_coding_model_is_never_called(tmp_path: Path) -> None:
    api, found, coding = coded_round(
        tmp_path, 16, drafts_the_guard, train=(train("p1"), train("m1"), train("p2"))
    )
    assert coding.history == []
    assert api.ladders == []
    assert [c.surface for c in found.clusters] == ["context"]


def test_a_stopped_round_keeps_its_finished_iterations_and_a_resumed_one_climbs_again(
    tmp_path: Path,
) -> None:
    # Iteration 1 plays 12 episodes: the seed's selection, both minibatches, the second
    # minibatch on both sides and the child's selection; iteration 2 is refused at its first.
    api = ScriptedAPI(refuse_from=13)
    _, stopped, _ = coded_round(tmp_path, 30, drafts_the_guard, api)
    assert stopped.stopped == "allowance"
    assert stopped.iterations == 1
    assert len(stopped.candidates) == 2
    child = stopped.candidates[1]
    assert child.bundle is not None
    assert GUARD in child.bundle
    assert child.settings.plugins[GUARD] == GUARD_ID
    assert [c.surface for c in stopped.clusters] == ["context", "harness_code"]
    climbs = len(api.ladders)
    api.refuse_from = None
    _, resumed, _ = coded_round(tmp_path, 30, drafts_the_guard, api)
    assert resumed.stopped is None
    assert len(api.ladders) == climbs + 1, "a new attempt climbs its child once more"
    assert api.ladders[-1].parent == {"noop": NOOP}, "against the parent it came from"
    assert stopped.retired == ("noop",)
    assert set(child.bundle) == {GUARD}
    resumed_best = resumed.candidates[resumed.best].bundle
    assert resumed_best is not None
    assert set(resumed_best) == {"noop", GUARD}
    assert resumed.retired == (), "no selection episode of the best ran in this attempt"
