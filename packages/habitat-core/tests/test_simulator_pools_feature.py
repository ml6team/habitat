"""Step definitions for features/simulator_pools.feature (design note 122 §2, "Part 2 as
built")."""

import copy
import json
import re
from typing import Any

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.baseline import (
    ConditionReading,
    ConditionSettings,
    DriftEstimate,
    RunShare,
    condition_id,
    condition_settings,
)
from habitat_core.comparison import (
    Pairing,
    Registration,
    ReportContext,
    changed_registration_text,
    claims,
    fold_comparison,
    load_comparison_spec,
    pairing,
    register,
    registration_changes,
    registration_digest,
    render_comparison,
)
from habitat_core.events import CandidateFrozen, ComparisonBlockPlayed
from habitat_core.gateway import GatewayPlan, render, split_option
from habitat_core.lab_types import LabConfig
from habitat_core.problems import Problem
from habitat_core.simulators import (
    Customers,
    MemberCounts,
    Sensitivity,
    condition_member,
    customers_problems,
    draw_digest,
    draw_members,
    load_customers,
    simulator_sensitivity,
)
from habitat_core.workspace import ModelsManifest, RawFile, Workspace, validate_workspace

from .test_comparison_run import (
    CALIBRATION,
    PINNED,
    RUN,
    UTILITY,
    add,
    drawn,
    pair,
    spec_data,
    spend,
    start,
)
from .test_gateway_feature import plan_for
from .workspaces import REFERENCE, example_workspace, raw_reference

scenarios("simulator_pools.feature")

E4B = {"backend": "ollama", "model": "gemma4:e4b-16k", "temperature": 0, "reasoning_effort": "none"}


class Ctx:
    def __init__(self) -> None:
        self.models: dict[str, Any] = yaml.safe_load(
            (REFERENCE / "models.yaml").read_text(encoding="utf-8")
        )
        self.loaded: Workspace | tuple[Problem, ...] | None = None
        self.customers_data: dict[str, Any] = {}
        self.customers: Customers | None = None
        self.problems: tuple[Problem, ...] = ()
        self.tasks: tuple[str, ...] = ()
        self.draws: list[tuple[str, ...]] = []
        self.plan: GatewayPlan | None = None
        self.counts: tuple[MemberCounts, ...] = ()
        self.manifest: ModelsManifest | None = None
        self.spec: dict[str, Any] = {}
        self.lineage_customers: Customers | None = None
        self.registration: Registration | None = None
        self.text = ""
        self.members: list[dict[str, str]] = []
        self.pairings: dict[str, Pairing] = {}
        self.settings: ConditionSettings | None = None
        self.sensitivity: Sensitivity | None = None
        self.rendered = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


def rendered_problems(problems: tuple[Problem, ...]) -> str:
    return " ".join(f"{p.path} {p.message}" for p in problems)


# --- B122.12 -----------------------------------------------------------------------------------


@given(parsers.parse('simulators declared for the profile "{profile}"'))
def undeclared_profile(ctx: Ctx, profile: str) -> None:
    assert profile not in ctx.models["profiles"]
    ctx.models["simulators"][profile] = {"e4b": copy.deepcopy(E4B)}


@given(parsers.parse('a simulator "{name}" of "{profile}" on the backend "{backend}"'))
def undeclared_backend(ctx: Ctx, name: str, profile: str, backend: str) -> None:
    assert backend not in ctx.models["backends"]
    ctx.models["simulators"][profile][name] = {**E4B, "backend": backend}


@when("the models manifest is loaded")
def load_models(ctx: Ctx) -> None:
    raw = raw_reference().model_copy(
        update={"models": RawFile(name="models.yaml", data=ctx.models)}
    )
    ctx.loaded = validate_workspace(raw)


@then(parsers.re(r"it is refused naming (?P<names>.+)"))
def refused(ctx: Ctx, names: str) -> None:
    if isinstance(ctx.loaded, tuple):  # the workspace: refused for its simulators only
        assert all("simulators." in (p.path or "") for p in ctx.loaded), [
            p.render() for p in ctx.loaded
        ]
        found = ctx.loaded
    else:
        found = ctx.problems
    assert found, "nothing was refused"
    text = rendered_problems(found)
    for name in quoted(names):
        assert name in text, text


# --- B122.1, B122.13 ---------------------------------------------------------------------------


@given(parsers.re(r"customers with the pool (?P<members>.+) in mode \"(?P<mode>[^\"]+)\""))
def with_customers(ctx: Ctx, members: str, mode: str) -> None:
    ctx.customers_data = {"pool": list(quoted(members)), "mode": mode}


@when("the customers are read")
def read_customers(ctx: Ctx) -> None:
    found = load_customers(ctx.customers_data, "experiments/x.yaml")
    if isinstance(found, tuple):
        ctx.problems = found
    else:
        ctx.customers = found


@when(parsers.parse('the customers are checked for the profile "{profile}"'))
def check_customers(ctx: Ctx, profile: str) -> None:
    read_customers(ctx)
    assert ctx.customers is not None, ctx.problems
    raw = raw_reference().model_copy(
        update={"models": RawFile(name="models.yaml", data=ctx.models)}
    )
    workspace = validate_workspace(raw)
    assert isinstance(workspace, Workspace), workspace
    ctx.problems = customers_problems(
        ctx.customers, workspace.models, profile, "experiments/x.yaml"
    )


@then(parsers.re(r"they are refused naming (?P<names>.+)"))
def customers_refused(ctx: Ctx, names: str) -> None:
    assert ctx.problems, "the customers were accepted"
    text = rendered_problems(ctx.problems)
    for name in quoted(names):
        assert name in text, text


# --- B122.2, B122.3 ----------------------------------------------------------------------------


@given(parsers.parse("the registered order of retail's {count:d} tasks"))
def task_order(ctx: Ctx, count: int) -> None:
    ctx.tasks = tuple(str(n) for n in (7 * i % (count + 3) + 100 * i for i in range(count)))


@given(parsers.parse("a crossed pool of {members:d} members and a block of {tasks:d} retail tasks"))
def pool_and_block(ctx: Ctx, members: int, tasks: int) -> None:
    crossed_pool(ctx, members)
    task_order(ctx, tasks)


@when("the block is drawn")
def block_drawn(ctx: Ctx) -> None:
    draw_once(ctx, 0)


@then(parsers.parse("each member plays {low:d} or {high:d} pairs in retail"))
def plays_between(ctx: Ctx, low: int, high: int) -> None:
    assert ctx.customers is not None
    (drawn,) = ctx.draws
    assert all(low <= drawn.count(m) <= high for m in ctx.customers.pool), drawn


@given(parsers.parse("a crossed pool of {members:d} members"))
def crossed_pool(ctx: Ctx, members: int) -> None:
    ctx.customers = Customers(pool=tuple(f"m{n}" for n in range(members)), mode="crossed")


@when(parsers.parse("the draw is computed twice with seed {seed:d}"))
def draw_twice(ctx: Ctx, seed: int) -> None:
    read_customers(ctx)
    assert ctx.customers is not None, ctx.problems
    ctx.draws = [draw_members(ctx.customers, seed, ctx.tasks) for _ in range(2)]


@when(parsers.parse("the draw is computed with seed {seed:d}"))
def draw_once(ctx: Ctx, seed: int) -> None:
    assert ctx.customers is not None
    ctx.draws = [draw_members(ctx.customers, seed, ctx.tasks)]


@then("both draws are equal and give each task one member of the pool")
def draws_equal(ctx: Ctx) -> None:
    first, second = ctx.draws
    assert first == second
    assert ctx.customers is not None
    assert len(first) == len(ctx.tasks)
    assert set(first) == set(ctx.customers.pool)


@then("the draw's digest changes when the pool changes")
def digest_changes(ctx: Ctx) -> None:
    assert ctx.customers is not None
    orders = {"retail": ctx.tasks}
    before = draw_digest(ctx.customers, 3, orders)
    assert before == draw_digest(ctx.customers, 3, orders)
    other = ctx.customers.model_copy(update={"pool": (*ctx.customers.pool, "gemma26b")})
    assert draw_digest(other, 3, orders) != before
    assert draw_digest(ctx.customers, 4, orders) != before


@then("repeat 1 gives every task the other member than repeat 0")
def other_repeat(ctx: Ctx) -> None:
    assert ctx.customers is not None
    zero = draw_members(ctx.customers, 3, ctx.tasks, repeat=0)
    one = draw_members(ctx.customers, 3, ctx.tasks, repeat=1)
    assert all(a != b for a, b in zip(zero, one, strict=True))


@then(
    parsers.parse(
        "every contiguous block of {block:d} tasks gives each member between the floor and the "
        "ceiling of its share"
    )
)
def balanced(ctx: Ctx, block: int) -> None:
    assert ctx.customers is not None
    (drawn,) = ctx.draws
    k = len(ctx.customers.pool)
    low, high = block // k, -(-block // k)
    for first in range(len(drawn) - block + 1):
        window = drawn[first : first + block]
        counts = [window.count(m) for m in ctx.customers.pool]
        assert all(low <= c <= high for c in counts), (first, counts)


# --- B122.4 (the gateway's half) ---------------------------------------------------------------


@given(
    parsers.parse(
        'a workspace whose profile "{profile}" declares the simulators "{first}" and "{second}"'
    )
)
def workspace_with_pool(ctx: Ctx, profile: str, first: str, second: str) -> None:
    workspace = example_workspace("commerce-demo")
    assert set(workspace.models.simulators.get(profile, {})) >= {first, second}


@when(parsers.parse('the gateway plan is made for "{profile}"'))
def make_plan(ctx: Ctx, profile: str) -> None:
    found = plan_for(example_workspace("commerce-demo"), profile)
    assert isinstance(found, GatewayPlan), found
    ctx.plan = found
    ctx.rendered = render(found)


@then(parsers.parse('it routes "{role}" to the model "{model}"'))
def routes_member(ctx: Ctx, role: str, model: str) -> None:
    assert ctx.plan is not None
    route = next(r for r in ctx.plan.routes if r.role == role)
    assert route.model == model
    assert split_option(role)[1] == route.option
    names = {m["name"] for m in json.loads(ctx.rendered)["llm"]["models"]}
    assert role in names


@then(parsers.parse('the key of "{role}" may call "{first}" and "{second}"'))
def key_calls(ctx: Ctx, role: str, first: str, second: str) -> None:
    assert ctx.plan is not None
    key = next(k for k in ctx.plan.model_keys if k.role == role)
    assert {role, first, second} <= set(key.allowed_models)
    assert all(m == role or m.startswith(f"{role}@") for m in key.allowed_models)


@then("no agent key may call a simulator route")
def agents_never(ctx: Ctx) -> None:
    assert ctx.plan is not None
    for key in ctx.plan.model_keys:
        if key.role.startswith("agent."):
            assert not any(m.startswith("customer.") for m in key.allowed_models), key.name


# --- B122.19 -----------------------------------------------------------------------------------


@given(parsers.re(r"the member (?P<listing>.+)"))
def member_counts(ctx: Ctx, listing: str) -> None:
    found = re.findall(r'"([^"]+)" with (\d+) wins and (\d+) losses over (\d+) pairs', listing)
    assert found, listing
    ctx.counts = tuple(
        MemberCounts(member=m, wins=int(w), losses=int(lo), pairs=int(n)) for m, w, lo, n in found
    )


@when("the sensitivity is tested")
def sensitivity(ctx: Ctx) -> None:
    ctx.sensitivity = simulator_sensitivity(ctx.counts)


@then(parsers.parse('the effect is {first:g} on "{a}" and {second:g} on "{b}"'))
def effects(ctx: Ctx, first: float, a: str, second: float, b: str) -> None:
    assert ctx.sensitivity is not None
    assert ctx.sensitivity.effects[a] == pytest.approx(first)
    assert ctx.sensitivity.effects[b] == pytest.approx(second)


@then(parsers.parse("it is simulator-sensitive by Fisher's exact test with p below {limit:g}"))
def sensitive_by_fisher(ctx: Ctx, limit: float) -> None:
    assert ctx.sensitivity is not None
    assert ctx.sensitivity.sensitive
    assert ctx.sensitivity.test == "fisher"
    assert ctx.sensitivity.p < limit


@then(parsers.parse("it is not simulator-sensitive, by the chi-square test with p above {limit:g}"))
def homogeneous(ctx: Ctx, limit: float) -> None:
    assert ctx.sensitivity is not None
    assert not ctx.sensitivity.sensitive
    assert ctx.sensitivity.test == "chi2"
    assert ctx.sensitivity.p > limit


@then("it is not simulator-sensitive, with p of 1")
def untestable(ctx: Ctx) -> None:
    assert ctx.sensitivity is not None
    assert not ctx.sensitivity.sensitive
    assert ctx.sensitivity.p == 1.0


# --- The comparison (B122.1, B122.2, B122.5, B122.14, B122.15) ---------------------------------

SPEC_FILE = "experiments/comparison.yaml"
BASELINE = LabConfig(context="sha256:ctx0", harness="sha256:h0")


@given(parsers.parse('the profile "{profile}" declares the simulators "{a}" and "{b}"'))
def profile_declares(ctx: Ctx, profile: str, a: str, b: str) -> None:
    route = {"backend": "ollama", "model": "m", "temperature": 0}
    ctx.models.setdefault("simulators", {})[profile] = {a: route, b: route}
    ctx.manifest = ModelsManifest.model_validate(ctx.models)


@given(
    parsers.re(
        r'a comparison spec whose customer pool is "(?P<a>[^"]+)" and "(?P<b>[^"]+)"'
        r'(?: in mode "(?P<mode>[^"]+)")?$'
    )
)
def comparison_spec(ctx: Ctx, a: str, b: str, mode: str | None) -> None:
    customers: dict[str, Any] = {"pool": [a, b]}
    if mode is not None:
        customers["mode"] = mode
    ctx.spec = spec_data(customers=customers)


@when("it is loaded")
def spec_loaded(ctx: Ctx) -> None:
    found = load_comparison_spec(ctx.spec, SPEC_FILE)
    if isinstance(found, tuple):
        ctx.problems = found
        return
    assert ctx.manifest is not None
    ctx.problems = customers_problems(found.customers, ctx.manifest, "local_fast", SPEC_FILE)


def comparison(pool: tuple[str, ...], lineage: Customers | None = None, size: int = 15) -> Any:
    data = spec_data(customers={"pool": list(pool)})
    found = load_comparison_spec(data, SPEC_FILE)
    assert not isinstance(found, tuple), found
    return register(
        found, experiment="check", seed=0, spec_digest="sha256:spec", baseline=PINNED,
        start=BASELINE, lock="sha256:lock", draw=drawn(size=size), department="retail",
        calibration=CALIBRATION, utility=UTILITY, condition={"repeats": 2},
        options={"resolve": ("lite-low", "flash-low")},
        lineage_customers=lineage if lineage is not None else found.customers,
    )  # fmt: skip


@given(parsers.parse('a crossed comparison registered with the pool "{a}" and "{b}"'))
def crossed_registered(ctx: Ctx, a: str, b: str) -> None:
    found = comparison((a, b))
    assert isinstance(found, Registration), found
    ctx.registration = found


@when(parsers.parse('it resumes with the pool "{a}" alone'))
def resumes(ctx: Ctx, a: str) -> None:
    assert ctx.registration is not None
    again = comparison((a,))
    assert isinstance(again, Registration), again
    paths = registration_changes(
        ctx.registration.model_dump(mode="json"), again.model_dump(mode="json")
    )
    ctx.text = changed_registration_text(RUN, registration_digest(ctx.registration), paths)


@then("it refuses and asks for a new run")
def asks_new_run(ctx: Ctx) -> None:
    assert "customers" in ctx.text, ctx.text
    assert "start a new run" in ctx.text, ctx.text


@when("the draw is computed for every task and repeat, once per arm")
def per_arm(ctx: Ctx) -> None:
    assert ctx.registration is not None
    tasks = [t for block in ctx.registration.draw.blocks for t in block]
    ctx.members = [
        {t: pairing(ctx.registration, t).member or "" for t in tasks} for _ in ("model", "prompt")
    ]


@then("each pair's two episodes have the same simulator")
def same_simulator(ctx: Ctx) -> None:
    first, second = ctx.members
    assert first == second
    assert set(first.values()) == {"e4b", "qwen2b"}


@then("every draw equals the draw recorded in the registration")
def equals_recorded(ctx: Ctx) -> None:
    registration = ctx.registration
    assert registration is not None
    assert ctx.members[0] == registration.members
    order = [t for block in registration.draw.blocks for t in block]
    assert registration.customer_draw == draw_digest(
        registration.customers, registration.seed, {"retail": order}
    )


@given(
    parsers.parse(
        'a crossed comparison whose candidate gains {gain:d} points with "{a}" and loses '
        '{loss:d} with "{b}"'
    )
)
def crossed_report(ctx: Ctx, gain: int, loss: int, a: str, b: str) -> None:
    registration = comparison((a, b), size=100)
    assert isinstance(registration, Registration), registration
    ctx.registration = registration
    on = {m: [t for t, x in registration.members.items() if x == m] for m in (a, b)}
    pairs = []
    for member, change in ((a, gain), (b, -loss)):
        tasks = on[member]
        flipped = round(abs(change) * len(tasks) / 100)
        for i, task in enumerate(tasks):
            moved = i < flipped
            mine, theirs = (moved, not moved) if change > 0 else (not moved, moved)
            if not moved:
                mine = theirs = i % 2 == 0
            pairs.append(pair("model", task, mine, theirs).model_copy(update={"member": member}))
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=BASELINE.model_copy(update={"context": "c1"}),
                        spend=spend(0.1)),
        ComparisonBlockPlayed(block=0, pairs=tuple(pairs), spend=spend(0.0)),
    )  # fmt: skip
    log = add(log, claims(fold_comparison(log), utility=UTILITY))
    drift = DriftEstimate(condition="c", episodes=8, runs=("a",), mean=0.0, tolerance=0.03)
    ctx.text = render_comparison(
        fold_comparison(log),
        ReportContext(
            run=RUN, profile="stub", reading=ConditionReading(condition="c", drift=drift),
            newer=(), spend=spend(0.1), condition_usd=1.0,
            share=RunShare(run=RUN, own=0.1, amortised=0.1),
        ),
    )  # fmt: skip


@when("the report is built")
def report_built(ctx: Ctx) -> None:
    assert ctx.text


@then("it shows the effect per simulator")
def effect_per_simulator(ctx: Ctx) -> None:
    assert "e4b +10%" in ctx.text, ctx.text
    assert "qwen2b -4%" in ctx.text, ctx.text


@then("the claim is labelled simulator-sensitive")
def labelled(ctx: Ctx) -> None:
    assert "simulator-sensitive" in ctx.text


@given(
    parsers.parse(
        'condition settings whose lineage "{name}" has the crossed pool "{a}" and "{b}" and '
        "{repeats:d} repeat"
    )
)
def settings_with_pool(ctx: Ctx, name: str, a: str, b: str, repeats: int) -> None:
    data = yaml.safe_load(
        (REFERENCE / "constitution" / "baseline-conditions.yaml").read_text(encoding="utf-8")
    )
    data["repeats"] = repeats
    data["baselines"][name]["customers"] = {"pool": [a, b], "mode": "crossed"}
    ctx.customers_data = data


@when("the condition settings are read")
def settings_read(ctx: Ctx) -> None:
    found = condition_settings(ctx.customers_data)
    if isinstance(found, tuple):
        ctx.problems = found
    else:
        ctx.settings = found


@then("the condition's id differs from the same lineage's without the pool")
def keyed_by_pool(ctx: Ctx) -> None:
    assert ctx.settings is not None, ctx.problems
    pooled = ctx.settings.baselines["retail"].customers
    assert pooled.pooled
    assert condition_id("b", "local_fast", pooled) != condition_id("b", "local_fast")
    assert condition_id("b", "local_fast", Customers()) == condition_id("b", "local_fast")


@then(parsers.parse('repeat 0 plays on "{a}" and repeat 1 on "{b}"'))
def repeats_rotate(ctx: Ctx, a: str, b: str) -> None:
    assert ctx.settings is not None
    pooled = ctx.settings.baselines["retail"].customers
    assert (condition_member(pooled, 0), condition_member(pooled, 1)) == (a, b)
    assert condition_member(pooled, 2) == a


@given(parsers.parse('its baseline lineage measures the pool "{a}" alone'))
def lineage_alone(ctx: Ctx, a: str) -> None:
    ctx.lineage_customers = Customers(pool=(a,))


@when("it is registered")
def is_registered(ctx: Ctx) -> None:
    pool = tuple(ctx.spec["customers"]["pool"])
    found = comparison(pool, ctx.lineage_customers)
    ctx.problems = found if isinstance(found, tuple) else ()


@then(parsers.re(r"the registration is refused naming (?P<names>.+)"))
def registration_refused(ctx: Ctx, names: str) -> None:
    customers_refused(ctx, names)


@when("each held-out task's pairing is asked for")
def pairings(ctx: Ctx) -> None:
    assert ctx.registration is not None
    ctx.pairings = {
        t: pairing(ctx.registration, t) for block in ctx.registration.draw.blocks for t in block
    }


@then(
    parsers.parse(
        'a task drawn to "{member}" plays with seed {seed:d} and pairs with repeat {repeat:d}'
    )
)
def paired_with(ctx: Ctx, member: str, seed: int, repeat: int) -> None:
    found = [p for p in ctx.pairings.values() if p.member == member]
    assert found
    assert all((p.seed, p.repeat) == (seed, repeat) for p in found)
