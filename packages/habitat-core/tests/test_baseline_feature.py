"""Step definitions for features/baseline.feature (design note 119)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.baseline import (
    SETTINGS_FILE,
    AgentSetup,
    BaselineCard,
    BaselineContent,
    BaselinesView,
    CandidateEpisode,
    ConditionIndex,
    ConditionKey,
    ConditionReading,
    ConditionSettings,
    Configuration,
    Coverage,
    DriftEstimate,
    Fingerprint,
    HeldOutSource,
    Lineage,
    LineageSettings,
    LookNeedsPerson,
    NeededTask,
    Repriced,
    RunShare,
    Scan,
    TaskOutcome,
    TopUp,
    VersionStep,
    adoption,
    amortised_share,
    baselines_view,
    behaviour_id,
    claim_problems,
    condition_id,
    condition_index,
    condition_settings,
    condition_status,
    content_id,
    coverage,
    drift_estimate,
    held_out_outcomes,
    lineage,
    lineage_repeats,
    look,
    pair_order_problems,
    read_condition,
    reprice,
    rollback,
    version_diff,
    version_step,
)
from habitat_core.episodes import Usage
from habitat_core.events import (
    Actor,
    BaselineVersionAdopted,
    BlockLooked,
    ConditionFlagged,
    ConditionItemRecorded,
    ConditionWaived,
    DepartmentRef,
    Log,
    Payload,
    RunStarted,
    SentinelRecorded,
    append,
)
from habitat_core.pools import DrawSpec
from habitat_core.prices import usage_cost
from habitat_core.problems import Problems
from habitat_core.state import check
from habitat_core.study_types import ConditionPart, ItemOutcome, RoleTokens
from habitat_core.town import default_layout
from habitat_core.workspace import Price, PricesManifest

scenarios("baseline.feature")

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_SETTINGS = ROOT / "examples" / "commerce-demo" / "constitution" / SETTINGS_FILE
BASELINES = "baselines"
T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")
PERSON = Actor(kind="human", id="jonas")
PROFILE = "fast"
ROLE = "agent.gus.resolve"
CUSTOMER = "customer"
ROUTES = {ROLE: "gemini-3.5-flash-lite", CUSTOMER: "gemini-3.5-flash"}
SETTINGS = ConditionSettings()


def digest(mark: str) -> str:
    return "sha256:" + (mark * 64)[:64]


def task_digest(task_id: str, revision: int = 0) -> str:
    return f"sha256:task-{task_id}-r{revision}"


def content(
    context: str = "c",
    catalogue: str = "1",
    model_versions: dict[str, str] | None = None,
) -> BaselineContent:
    return BaselineContent(
        configuration=Configuration(
            agents={
                "gus": AgentSetup(context=digest(context), harness=digest("h"), model="lite"),
            },
            organisation=digest("o"),
        ),
        scan=Scan(
            pack=digest("p"),
            catalogue=digest(catalogue),
            tools=digest("t"),
            people={"alex": digest("a")},
            customer_route="customer@fast",
            grader="grader-1",
            reward_basis="db_state",
            model_versions=model_versions or {},
        ),
    )


def fingerprint(**changes: Any) -> Fingerprint:
    base = Fingerprint(
        routes=dict(ROUTES),
        returned_models={ROLE: ("gemini-3.5-flash-lite-001",)},
        customer_route="customer@fast",
        prompts=digest("q"),
        harness=digest("h"),
        tools=digest("t"),
        pack=digest("p"),
        catalogue=digest("1"),
        episode_code="rollout-1",
        gateway=digest("g"),
        prices="2026-10-09",
        report_code="report-1",
        grader="grader-1",
        code_version="commit-1",
    )
    return Fingerprint.model_validate({**base.model_dump(), **changes})


def opened(at: datetime = T0) -> Log:
    """The workspace's baselines log, hash-chained like a run's, opens like one."""
    return append(
        (),
        run=BASELINES,
        at=at,
        actor=SYSTEM,
        payload=RunStarted(
            run_id=BASELINES,
            workspace="commerce-demo",
            profile=PROFILE,
            seed=0,
            departments=(DepartmentRef(id="retail", name="Web shop", domain="retail"),),
            agents=(),
            layout=default_layout(("retail",)),
        ),
    )


def add(log: Log, payload: Payload, actor: Actor = SYSTEM, at: datetime | None = None) -> Log:
    when_ = at if at is not None else T0 + timedelta(seconds=len(log))
    return append(log, run=BASELINES, at=when_, actor=actor, payload=payload)


def attempt(log: Log, actor: Actor, document: dict[str, Any]) -> Log | str:
    """Record an adoption as the log would: its types first, then its rules; the refusal's
    text, or the longer log."""
    try:
        grown = add(log, BaselineVersionAdopted.model_validate(document), actor)
    except ValidationError as error:
        return str(error)
    problems = check(grown)
    return "; ".join(p.render() for p in problems) if problems else grown


def adopt(
    log: Log,
    new: BaselineContent,
    reason: str = "new_scan",
    cites: tuple[str, ...] = ("scan:seed",),
    baseline: str = "retail",
) -> Log:
    found = lineage(log, baseline)
    assert isinstance(found, Lineage)
    adopted = adoption(found, new, reason, cites=cites)  # type: ignore[arg-type]
    assert isinstance(adopted, BaselineVersionAdopted), adopted
    grown = add(log, adopted, PERSON)
    assert check(grown) == ()
    return grown


def item(
    condition: str,
    task_id: str,
    repeat: int,
    *,
    version: int = 1,
    outcome: ItemOutcome = "pass",
    part: ConditionPart = "held_out",
    block: int | None = None,
    revision: int = 0,
    tokens: tuple[RoleTokens, ...] = (),
    cost_usd: float | None = 0.08,
) -> ConditionItemRecorded:
    return ConditionItemRecorded(
        condition=condition,
        baseline="retail",
        version=version,
        profile=PROFILE,
        part=part,
        department="retail",
        task_id=task_id,
        task_digest=task_digest(task_id, revision),
        repeat=repeat,
        block=block,
        episode_id=f"{condition[-6:]}-{task_id}-r{revision}-{repeat}",
        run="measure-retail",
        trajectory=digest("j"),
        outcome=outcome,
        tokens=tokens,
        cost_usd=cost_usd,
    )


def measure(log: Log, condition: str, tasks: range | tuple[str, ...], **kwargs: Any) -> Log:
    ids = tuple(str(t) for t in tasks)
    for task_id in ids:
        for repeat in range(SETTINGS.repeats):
            log = add(log, item(condition, task_id, repeat, **kwargs))
    return log


def current_key(log: Log, baseline: str = "retail") -> ConditionKey:
    found = lineage(log, baseline)
    assert isinstance(found, Lineage)
    assert found.current is not None
    return ConditionKey(behaviour_id=found.current.behaviour_id, profile=PROFILE)


def cid(key: ConditionKey) -> str:
    return condition_id(key.behaviour_id, key.profile)


def needed(
    tasks: range | tuple[str, ...], revisions: dict[str, int] | None = None
) -> tuple[NeededTask, ...]:
    changed = revisions or {}
    return tuple(
        NeededTask(
            department="retail",
            task_id=str(t),
            task_digest=task_digest(str(t), changed.get(str(t), 0)),
        )
        for t in tasks
    )


def sentinel(
    condition: str, run: str, task: int, passed: bool, before: tuple[bool, ...]
) -> SentinelRecorded:
    return SentinelRecorded(
        condition=condition,
        run=run,
        department="retail",
        task_id=str(task),
        episode_id=f"{run}-s{task}",
        passed=passed,
        condition_passed=before,
    )


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.refusal = ""
        self.key: ConditionKey | None = None
        self.recorded: Fingerprint | None = None
        self.reading: ConditionReading | None = None
        self.index: ConditionIndex | None = None
        self.answer: tuple[TaskOutcome, ...] | Problems = ()
        self.problems: Problems = ()
        self.looks: tuple[BlockLooked, ...] = ()
        self.limit = 0
        self.decision: BlockLooked | LookNeedsPerson | TopUp | None = None
        self.prices: PricesManifest | None = None
        self.repriced: Repriced | None = None
        self.sentinels: tuple[SentinelRecorded, ...] = ()
        self.drift: DriftEstimate | None = None
        self.before: Log = ()
        self.spend = 0.0
        self.own: dict[str, float] = {}
        self.shares: tuple[RunShare, ...] = ()
        self.step: VersionStep | Problems = ()
        self.used: frozenset[int] = frozenset()
        self.needed: tuple[NeededTask, ...] = ()
        self.plan: Coverage | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B119.1: adoption ------------------------------------------------------------------------


@given(parsers.parse('a log with the baseline "{baseline}" at version 1'))
def at_version_1(ctx: Ctx, baseline: str) -> None:
    ctx.log = adopt(opened(), content(), baseline=baseline)


@when(parsers.parse('the system tries to adopt version {version:d} of "{baseline}"'))
def system_adopts(ctx: Ctx, version: int, baseline: str) -> None:
    found = lineage(ctx.log, baseline)
    assert isinstance(found, Lineage)
    adopted = adoption(found, content(context="d"), "incorporate", cites=("exp-1",))
    assert isinstance(adopted, BaselineVersionAdopted)
    assert adopted.version == version
    result = attempt(ctx.log, SYSTEM, adopted.model_dump(mode="json"))
    assert isinstance(result, str)
    ctx.refusal = result


@then("the log refuses it naming the actor")
def refused_actor(ctx: Ctx) -> None:
    assert "may only be recorded by a human" in ctx.refusal


SOURCED: dict[str, tuple[str, str | None]] = {
    "as a generated new scan": ("new_scan", "generated"),
    "as an extracted new scan": ("new_scan", "extracted"),
    "as a new scan without a source": ("new_scan", None),
    "as a generated incorporation": ("incorporate", "generated"),
}


@when(parsers.parse('the system records version {version:d} of "{baseline}" {how}'))
def system_records(ctx: Ctx, version: int, baseline: str, how: str) -> None:
    found = lineage(ctx.log, baseline)
    assert isinstance(found, Lineage)
    reason, source = SOURCED[how]
    adopted = adoption(found, content(context="d"), "new_scan", cites=("exp-1",))
    assert isinstance(adopted, BaselineVersionAdopted)
    assert adopted.version == version
    document = adopted.model_dump(mode="json") | {"reason": reason, "source": source}
    result = attempt(ctx.log, SYSTEM, document)
    if isinstance(result, str):
        ctx.refusal = result
    else:
        ctx.log = result


@then("the log takes it")
def log_takes(ctx: Ctx) -> None:
    found = lineage(ctx.log, "retail")
    assert isinstance(found, Lineage)
    assert found.current is not None
    assert found.current.number == 2
    assert found.current.source is not None
    assert found.current.person == SYSTEM.id


FLAWS: dict[str, dict[str, Any]] = {
    "with no reason": {"reason": None},
    "to incorporate with no experiment run": {"reason": "incorporate", "cites": []},
    "with version 0 as its parent": {"parent": 0},
}


@when(parsers.parse('a person adopts version {version:d} of "{baseline}" {flaw}'))
def person_adopts_flawed(ctx: Ctx, version: int, baseline: str, flaw: str) -> None:
    found = lineage(ctx.log, baseline)
    assert isinstance(found, Lineage)
    adopted = adoption(found, content(context="d"), "new_scan", cites=("scan:2",))
    assert isinstance(adopted, BaselineVersionAdopted)
    assert adopted.version == version
    document = adopted.model_dump(mode="json")
    for field, value in FLAWS[flaw].items():
        if value is None:
            del document[field]
        else:
            document[field] = value
    result = attempt(ctx.log, PERSON, document)
    assert isinstance(result, str), "the log took a flawed adoption"
    ctx.refusal = result


@then(parsers.parse('the log refuses it naming "{field}"'))
def refused_naming(ctx: Ctx, field: str) -> None:
    assert field in ctx.refusal


# --- B119.3: the fingerprint -----------------------------------------------------------------


@given(parsers.parse('a baseline condition whose fingerprint records "{model}" for "{role}"'))
def fingerprint_with_model(ctx: Ctx, model: str, role: str) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(ctx.log, cid(ctx.key), range(4))
    ctx.recorded = fingerprint(returned_models={role: (model,)})


@when(parsers.parse('an experiment reads it with the provider returning "{model}"'))
def read_with_model(ctx: Ctx, model: str) -> None:
    assert ctx.key is not None
    assert ctx.recorded is not None
    observed = fingerprint(returned_models={ROLE: (model,)})
    ctx.reading = read_condition(
        condition_status(ctx.log, ctx.key), ctx.recorded, observed, (), SETTINGS
    )
    if ctx.reading.flag is not None:
        ctx.log = add(ctx.log, ctx.reading.flag)
        assert check(ctx.log) == ()


@then("the condition is flagged stale naming the field")
def flagged_naming(ctx: Ctx) -> None:
    assert ctx.reading is not None
    assert ctx.key is not None
    assert ctx.reading.flag is not None
    assert ctx.reading.flag.condition == cid(ctx.key)
    assert ctx.reading.flag.fields == (f"returned_models:{ROLE}",)
    assert ctx.reading.flag.change == "ask"
    assert not ctx.reading.usable


@then("claims against it are refused until a person records a new scan")
def claims_refused(ctx: Ctx) -> None:
    assert ctx.key is not None
    refused = claim_problems(condition_status(ctx.log, ctx.key))
    assert refused
    assert f"returned_models:{ROLE}" in refused[0].message
    # Nothing a system writes clears it: another read flags nothing new and is still refused.
    again = read_condition(
        condition_status(ctx.log, ctx.key),
        fingerprint(returned_models={ROLE: ("gemini-3.5-flash-lite-001",)}),
        fingerprint(returned_models={ROLE: ("gemini-3.5-flash-lite-002",)}),
        (),
        SETTINGS,
    )
    assert again.flag is None
    assert not again.usable
    # A person's new scan records the served model version: a new behaviour, a condition of
    # its own, with nothing to refuse; the old condition stays as it was.
    rescanned = adopt(ctx.log, content(model_versions={ROLE: "gemini-3.5-flash-lite-002"}))
    new_key = current_key(rescanned)
    assert new_key != ctx.key
    assert claim_problems(condition_status(rescanned, new_key)) == ()
    assert claim_problems(condition_status(rescanned, ctx.key)) == refused
    # A new scan of the same behaviour (a scan that only adds tasks) clears its flags too.
    same = adopt(ctx.log, content(catalogue="2"))
    assert current_key(same) == ctx.key
    assert claim_problems(condition_status(same, ctx.key)) == ()


@then("a waiver for a changed model version is refused")
def waiver_refused(ctx: Ctx) -> None:
    assert ctx.key is not None
    assert ctx.reading is not None
    assert ctx.reading.flag is not None
    waiver = ConditionWaived(
        condition=cid(ctx.key), fields=ctx.reading.flag.fields, reason="same model, new build"
    )
    problems = check(add(ctx.log, waiver, PERSON))
    assert [p.code for p in problems] == ["waiver_model_version"]


@given(
    parsers.parse(
        'a baseline condition whose fingerprint records the price table retrieved "{date}"'
    )
)
def fingerprint_with_prices(ctx: Ctx, date: str) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(ctx.log, cid(ctx.key), range(4))
    ctx.recorded = fingerprint(prices=date)


@when(parsers.parse('an experiment reads it with the price table retrieved "{date}"'))
def read_with_prices(ctx: Ctx, date: str) -> None:
    assert ctx.key is not None
    assert ctx.recorded is not None
    ctx.reading = read_condition(
        condition_status(ctx.log, ctx.key), ctx.recorded, fingerprint(prices=date), (), SETTINGS
    )


@then(parsers.parse('the change is classed "{change}" and the condition is not flagged'))
def classed(ctx: Ctx, change: str) -> None:
    assert ctx.reading is not None
    assert ctx.reading.changes == {"prices": change}
    assert ctx.reading.flag is None
    assert ctx.reading.usable


# --- B119.4: the held-out part ---------------------------------------------------------------


@given("a baseline condition with a selection part and a held-out part")
def two_parts(ctx: Ctx) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(ctx.log, cid(ctx.key), ("s1", "s2"), part="selection")
    ctx.log = measure(ctx.log, cid(ctx.key), ("h1", "h2", "h3"), part="held_out")
    ctx.index = condition_index(ctx.log, cid(ctx.key))


@when("a learner asks for per-task outcomes of the held-out part")
def learner_asks(ctx: Ctx) -> None:
    assert ctx.index is not None
    ctx.answer = held_out_outcomes(ctx.index, "held_out", "learner")


@then("it is refused")
def it_is_refused(ctx: Ctx) -> None:
    assert ctx.index is not None
    assert ctx.answer
    assert all(not isinstance(a, TaskOutcome) for a in ctx.answer)
    for optimiser in ("designer", "coding_agent"):
        assert not isinstance(held_out_outcomes(ctx.index, "held_out", optimiser)[0], TaskOutcome)
    # The comparison reads the held-out part; only optimisers are refused.
    answered = held_out_outcomes(ctx.index, "held_out", "comparison")
    assert [a.task_id for a in answered if isinstance(a, TaskOutcome)] == ["h1", "h2", "h3"]


@then("the same request for the selection part answers")
def selection_answers(ctx: Ctx) -> None:
    assert ctx.index is not None
    answered = held_out_outcomes(ctx.index, "selection", "learner")
    outcomes = [a for a in answered if isinstance(a, TaskOutcome)]
    assert [o.task_id for o in outcomes] == ["s1", "s2"]
    assert all(o.part == "selection" and o.passes == 2 for o in outcomes)


# --- B119.5: the condition's episodes come first ---------------------------------------------


@given("a task whose candidate episode was recorded before the condition's episodes of it")
def candidate_first(ctx: Ctx) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(ctx.log, cid(ctx.key), range(3))
    ctx.index = condition_index(ctx.log, cid(ctx.key))


@when("the pair is compared")
def compare_pair(ctx: Ctx) -> None:
    assert ctx.index is not None
    after = T0 + timedelta(hours=1)
    ctx.problems = pair_order_problems(
        ctx.index,
        (
            CandidateEpisode(department="retail", task_id="0", episode_id="c0", at=after),
            CandidateEpisode(
                department="retail", task_id="1", episode_id="c1", at=T0 - timedelta(hours=1)
            ),
            CandidateEpisode(department="retail", task_id="2", episode_id="c2", at=after),
        ),
    )


@then("the comparison is refused naming the task")
def pair_refused(ctx: Ctx) -> None:
    assert [p.code for p in ctx.problems] == ["pair_order"]
    assert "retail/1" in ctx.problems[0].message
    assert "c1" in ctx.problems[0].message


# --- B119.6: looks at a held-out block -------------------------------------------------------


@given(parsers.parse("a held-out block looked at {looks:d} times with a look limit of {limit:d}"))
def looked_block(ctx: Ctx, looks: int, limit: int) -> None:
    ctx.looks = tuple(BlockLooked(draw=digest("d"), block=4, run=f"exp-{i}") for i in range(looks))
    ctx.limit = limit
    ctx.log = opened()
    for looked in ctx.looks:
        ctx.log = add(ctx.log, looked)
    # Under the limit, a look is recorded without asking anyone.
    first = look(ctx.looks[:-1], draw=digest("d"), block=4, run="exp-x", limit=limit)
    assert first == BlockLooked(draw=digest("d"), block=4, run="exp-x")


@when("an experiment would use it again")
def use_again(ctx: Ctx) -> None:
    ctx.decision = look(ctx.looks, draw=digest("d"), block=4, run="exp-9", limit=ctx.limit)


@then("it asks a person to approve the look or to top up fresh tasks")
def asks_person(ctx: Ctx) -> None:
    assert isinstance(ctx.decision, LookNeedsPerson)
    assert ctx.decision.looks == 3
    assert ctx.decision.limit == 3
    assert ctx.decision.choices == ("approve", "top_up")
    approved = look(
        ctx.looks, draw=digest("d"), block=4, run="exp-9", limit=ctx.limit, answer="approve"
    )
    assert isinstance(approved, BlockLooked)
    assert approved == BlockLooked(draw=digest("d"), block=4, run="exp-9", approved=True)
    # Which was chosen is recorded: an approved look only from a person.
    assert check(add(ctx.log, approved, PERSON)) == ()
    assert [p.code for p in check(add(ctx.log, approved, SYSTEM))] == ["look_needs_person"]
    topped = look(
        ctx.looks, draw=digest("d"), block=4, run="exp-9", limit=ctx.limit, answer="top_up"
    )
    assert topped == TopUp(draw=digest("d"), block=4, looks=3, limit=3)


# --- B119.8: re-pricing ----------------------------------------------------------------------

AGENT_TOKENS = RoleTokens(
    role=ROLE,
    calls=6,
    input_tokens=40_000,
    cached_input_tokens=30_000,
    output_tokens=2_000,
    returned_models=("gemini-3.5-flash-lite-001",),
)
CUSTOMER_TOKENS = RoleTokens(role=CUSTOMER, calls=5, input_tokens=9_000, output_tokens=700)


@given("a baseline condition with stored tokens per role and class")
def stored_tokens(ctx: Ctx) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(
        ctx.log, cid(ctx.key), range(3), tokens=(AGENT_TOKENS, CUSTOMER_TOKENS), cost_usd=0.01
    )
    ctx.index = condition_index(ctx.log, cid(ctx.key))
    ctx.before = ctx.log


@when("the price table changes")
def prices_change(ctx: Ctx) -> None:
    assert ctx.index is not None
    ctx.prices = PricesManifest(
        version=0,
        retrieved="2026-10-15",
        source="https://ai.google.dev/gemini-api/docs/pricing",
        models={
            "gemini-3.5-flash-lite": Price(input=0.1, cached_input=0.025, output=0.4),
            "gemini-3.5-flash": Price(input=0.3, cached_input=0.075, output=2.5),
        },
    )
    ctx.repriced = reprice(ctx.index, ctx.prices, ROUTES)
    ctx.log = add(ctx.log, ctx.repriced.record)


@then("the condition's costs are re-derived from the stored tokens")
def costs_rederived(ctx: Ctx) -> None:
    assert ctx.repriced is not None
    assert ctx.prices is not None
    one = sum(
        usage_cost(
            Usage(
                role=t.role,
                calls=t.calls,
                input_tokens=t.input_tokens,
                cached_input_tokens=t.cached_input_tokens,
                output_tokens=t.output_tokens,
            ),
            ctx.prices.models[ROUTES[t.role]],
            ctx.prices.per_tokens,
        )
        for t in (AGENT_TOKENS, CUSTOMER_TOKENS)
    )
    assert len(ctx.repriced.costs) == 6
    assert all(cost == pytest.approx(one) for cost in ctx.repriced.costs.values())
    assert ctx.repriced.total_usd == pytest.approx(6 * one)
    # A role without a price is unknown, never free.
    assert ctx.index is not None
    unpriced = reprice(ctx.index, ctx.prices, {ROLE: "gemini-3.5-flash-lite"})
    assert unpriced.total_usd is None


@then("the derivation is recorded with the price table's date")
def derivation_recorded(ctx: Ctx) -> None:
    assert ctx.repriced is not None
    assert ctx.key is not None
    record = ctx.repriced.record
    assert record.condition == cid(ctx.key)
    assert record.kind == "reprice"
    assert "2026-10-15" in record.source
    assert record.items == 6
    assert check(ctx.log) == ()


@then("no episode is played")
def nothing_played(ctx: Ctx) -> None:
    assert ctx.key is not None
    assert ctx.log[: len(ctx.before)] == ctx.before
    assert [e.payload.type for e in ctx.log[len(ctx.before) :]] == ["ConditionDerived"]
    assert condition_index(ctx.log, cid(ctx.key)) == ctx.index


# --- B119.11: the sentinel -------------------------------------------------------------------


@given("sentinel episodes from three experiments on the same condition")
def three_experiments(ctx: Ctx) -> None:
    ctx.sentinels = tuple(
        sentinel("cond", f"exp-{run}", 8 * run + i, passed=i % 2 == 0, before=(True, False))
        for run in range(3)
        for i in range(8)
    )


@when("the drift estimate is folded")
def fold_drift(ctx: Ctx) -> None:
    ctx.drift = drift_estimate(ctx.sentinels, condition="cond", tolerance=SETTINGS.drift_tolerance)


@then("it pools all of them, whatever the order of the experiments")
def pools_all(ctx: Ctx) -> None:
    assert ctx.drift is not None
    assert ctx.drift.episodes == 24
    assert ctx.drift.runs == ("exp-0", "exp-1", "exp-2")
    assert ctx.drift.mean == pytest.approx(0.0)
    assert ctx.drift.low <= 0.0 <= ctx.drift.high
    reordered = ctx.sentinels[16:] + ctx.sentinels[:8] + ctx.sentinels[8:16]
    tolerance = SETTINGS.drift_tolerance
    assert drift_estimate(reordered, condition="cond", tolerance=tolerance) == ctx.drift
    # Another condition's sentinels are not pooled into this one.
    other = (sentinel("other", "exp-9", 99, passed=False, before=(True, True)),)
    assert drift_estimate(ctx.sentinels + other, condition="cond", tolerance=tolerance) == ctx.drift


@then(
    parsers.parse(
        "when its anytime-valid bound excludes drift within {points:d} points it raises an alarm"
        " to a person"
    )
)
def drift_alarm(ctx: Ctx, points: int) -> None:
    assert ctx.drift is not None
    tolerance = points / 100
    assert tolerance == SETTINGS.drift_tolerance
    assert not ctx.drift.alarm
    drifted = tuple(
        sentinel("cond", f"exp-{run}", 8 * run + i, passed=False, before=(True, True))
        for run in range(3)
        for i in range(8)
    )
    alarm = drift_estimate(drifted, condition="cond", tolerance=tolerance)
    assert alarm.alarm
    assert alarm.high < -tolerance
    assert alarm.mean == pytest.approx(-1.0)
    # The alarm reaches a person as a flag on the condition, like a stale fingerprint.
    key = ConditionKey(behaviour_id=digest("b"), profile=PROFILE)
    own = tuple(s.model_copy(update={"condition": cid(key)}) for s in drifted)
    reading = read_condition(condition_status((), key), fingerprint(), fingerprint(), own, SETTINGS)
    assert reading.flag is not None
    assert reading.flag.fields == ("sentinel",)
    assert not reading.usable


# --- B119.12: adopting version n + 1 ---------------------------------------------------------


@given(
    parsers.parse('a log with the baseline "{baseline}" at version 1 and its measured condition')
)
def version_1_measured(ctx: Ctx, baseline: str) -> None:
    ctx.log = adopt(opened(), content(), baseline=baseline)
    ctx.key = current_key(ctx.log, baseline)
    ctx.log = measure(ctx.log, cid(ctx.key), range(5))
    ctx.index = condition_index(ctx.log, cid(ctx.key))
    ctx.before = ctx.log


@when(
    parsers.parse(
        'a person adopts version {version:d} to incorporate the candidates of run "{run}"'
    )
)
def incorporate(ctx: Ctx, version: int, run: str) -> None:
    ctx.log = adopt(ctx.log, content(context="d"), "incorporate", cites=(run, digest("d")))
    found = lineage(ctx.log, "retail")
    assert isinstance(found, Lineage)
    assert found.current is not None
    assert found.current.number == version


@then(
    "version 2 records its parent 1, the person, the reason, the run it cites and its "
    "difference from version 1"
)
def version_2_records(ctx: Ctx) -> None:
    found = lineage(ctx.log, "retail")
    assert isinstance(found, Lineage)
    first, second = found.versions
    assert second.parent == 1
    assert second.person == "jonas"
    assert second.reason == "incorporate"
    assert "exp-1" in second.cites
    assert second.diff == ("configuration.agents.gus.context",)
    assert second.diff == version_diff(first.content, second.content)


@then("version 2 is current, version 1 and its condition are unchanged")
def version_2_current(ctx: Ctx) -> None:
    assert ctx.key is not None
    before = lineage(ctx.before, "retail")
    after = lineage(ctx.log, "retail")
    assert isinstance(before, Lineage)
    assert isinstance(after, Lineage)
    assert after.current is not None
    assert after.current.number == 2
    assert after.versions[0] == before.versions[0]
    assert condition_index(ctx.log, cid(ctx.key)) == ctx.index


@then("version 2's condition is empty until a person asks for it")
def version_2_empty(ctx: Ctx) -> None:
    assert ctx.key is not None
    new_key = current_key(ctx.log)
    assert new_key != ctx.key
    empty = condition_index(ctx.log, cid(new_key))
    assert empty.items == {}
    # Nothing was played; asked for, it would be measured on version 1's tasks.
    plan = coverage(empty, needed(range(5)), SETTINGS.repeats)
    assert len(plan.missing) == 10
    assert plan.estimated_usd is None
    assert [e.payload.type for e in ctx.log[len(ctx.before) :]] == ["BaselineVersionAdopted"]


# --- B119.13: no expiry ----------------------------------------------------------------------


@given(
    "a baseline condition measured a year ago whose fingerprint is unchanged and whose "
    "sentinel is quiet"
)
def year_old(ctx: Ctx) -> None:
    long_ago = T0 - timedelta(days=365)
    ctx.log = append(
        opened(long_ago),
        run=BASELINES,
        at=long_ago + timedelta(seconds=1),
        actor=PERSON,
        payload=_seed_adoption(),
    )
    ctx.key = current_key(ctx.log)
    for task in range(4):
        for repeat in range(2):
            ctx.log = add(
                ctx.log,
                item(cid(ctx.key), str(task), repeat),
                at=long_ago + timedelta(minutes=len(ctx.log)),
            )
    assert check(ctx.log) == ()
    ctx.recorded = fingerprint()
    ctx.sentinels = tuple(
        sentinel(cid(ctx.key), "exp-today", task, passed=True, before=(True, True))
        for task in range(8)
    )


def _seed_adoption() -> BaselineVersionAdopted:
    adopted = adoption(Lineage(baseline="retail", versions=()), content(), "new_scan", cites=("s",))
    assert isinstance(adopted, BaselineVersionAdopted)
    return adopted


@when("an experiment reads it")
def experiment_reads(ctx: Ctx) -> None:
    assert ctx.key is not None
    assert ctx.recorded is not None
    ctx.reading = read_condition(
        condition_status(ctx.log, ctx.key), ctx.recorded, fingerprint(), ctx.sentinels, SETTINGS
    )


@then("it is used with no flag and no notice")
def used_as_is(ctx: Ctx) -> None:
    assert ctx.reading is not None
    assert ctx.key is not None
    assert ctx.reading.usable
    assert ctx.reading.flag is None
    assert ctx.reading.notices == ()
    assert ctx.reading.changes == {}
    assert not ctx.reading.drift.alarm
    assert coverage(condition_index(ctx.log, cid(ctx.key)), needed(range(4)), 2).missing == ()


# --- B119.15: amortised spend ----------------------------------------------------------------


@given(parsers.parse("a baseline condition that spent {spend:f} euros, used by two runs"))
def condition_spend(ctx: Ctx, spend: float) -> None:
    ctx.spend = spend
    ctx.own = {"exp-1": 4.20, "exp-2": 6.75}


@when("each run's report is folded")
def fold_reports(ctx: Ctx) -> None:
    ctx.shares = amortised_share(ctx.spend, ctx.own)


@then(parsers.parse("each lists an amortised share of {share:f} euros apart from its own spend"))
def each_share(ctx: Ctx, share: float) -> None:
    assert [s.run for s in ctx.shares] == ["exp-1", "exp-2"]
    assert all(s.amortised == pytest.approx(share) for s in ctx.shares)


@then("neither run's own spend includes it")
def own_spend_apart(ctx: Ctx) -> None:
    assert {s.run: s.own for s in ctx.shares} == ctx.own
    assert amortised_share(ctx.spend, {}) == ()


# --- B119.17: rollback -----------------------------------------------------------------------


@given(parsers.parse('a log with the baseline "{baseline}" at version 2 after version 1'))
def at_version_2(ctx: Ctx, baseline: str) -> None:
    ctx.log = adopt(opened(), content(), baseline=baseline)
    ctx.key = current_key(ctx.log, baseline)
    ctx.log = measure(ctx.log, cid(ctx.key), range(5))
    ctx.log = adopt(ctx.log, content(context="d"), "incorporate", cites=("exp-1",))


@when("a person adopts version 3 with version 1's content")
def adopt_rollback(ctx: Ctx) -> None:
    found = lineage(ctx.log, "retail")
    assert isinstance(found, Lineage)
    adopted = rollback(found, 1, note="the incorporated context hurt held-out tasks")
    assert isinstance(adopted, BaselineVersionAdopted)
    ctx.log = add(ctx.log, adopted, PERSON)
    assert check(ctx.log) == ()
    assert isinstance(rollback(found, 7), tuple)


@then("version 3 shares version 1's content id and its condition, and nothing is to be played")
def rollback_shares(ctx: Ctx) -> None:
    assert ctx.key is not None
    found = lineage(ctx.log, "retail")
    assert isinstance(found, Lineage)
    first, second, third = found.versions
    assert third.number == 3
    assert third.parent == 2
    assert third.reason == "rollback"
    assert third.content_id == first.content_id == content_id(first.content)
    assert third.behaviour_id == first.behaviour_id
    assert third.content_id != second.content_id
    assert current_key(ctx.log) == ctx.key
    plan = coverage(condition_index(ctx.log, cid(ctx.key)), needed(range(5)), 2)
    assert plan.missing == ()
    assert plan.estimated_usd == 0.0


# --- B119.18: the step between versions ------------------------------------------------------


@given("versions 1 and 2 measured on the same draw, and the adopting run used blocks b0 and b1")
def two_versions_measured(ctx: Ctx) -> None:
    ctx.log = adopt(opened(), content())
    first = current_key(ctx.log)
    ctx.log = adopt(ctx.log, content(context="d"), "incorporate", cites=("exp-1",))
    second = current_key(ctx.log)
    for task in range(16):
        block = task // 4
        for repeat in range(2):
            ctx.log = add(ctx.log, item(cid(first), str(task), repeat, block=block))
            outcome: ItemOutcome = "pass" if task % 2 == 0 else "fail"
            ctx.log = add(
                ctx.log,
                item(cid(second), str(task), repeat, version=2, block=block, outcome=outcome),
            )
    assert check(ctx.log) == ()
    ctx.key = first
    ctx.used = frozenset({0, 1})


@when("the step from version 1 to version 2 is reported")
def report_step(ctx: Ctx) -> None:
    assert ctx.key is not None
    second = current_key(ctx.log)
    ctx.step = version_step(
        condition_index(ctx.log, cid(ctx.key)), condition_index(ctx.log, cid(second)), ctx.used
    )


@then("it pairs the two conditions on blocks other than b0 and b1")
def paired_elsewhere(ctx: Ctx) -> None:
    assert isinstance(ctx.step, VersionStep)
    assert ctx.step.excluded_blocks == (0, 1)
    assert ctx.step.blocks == (2, 3)
    assert sorted(int(p.task_id) for p in ctx.step.pairs) == list(range(8, 16))
    assert all(p.block not in ctx.used for p in ctx.step.pairs)
    assert ctx.step.mean == pytest.approx(-0.5)


# --- B119.19: a scan that adds tasks ---------------------------------------------------------


@given(parsers.parse("a condition measured on {tasks:d} tasks"))
def measured_on(ctx: Ctx, tasks: int) -> None:
    ctx.log = adopt(opened(), content())
    ctx.key = current_key(ctx.log)
    ctx.log = measure(ctx.log, cid(ctx.key), range(tasks))
    ctx.needed = needed(range(tasks))


@given(parsers.parse("a new scan that adds {added:d} tasks and changes the content of one"))
def adds_tasks(ctx: Ctx, added: int) -> None:
    ctx.log = adopt(ctx.log, content(catalogue="2"), "new_scan", cites=("scan:2",))
    total = len(ctx.needed) + added
    ctx.needed = needed(range(total), revisions={"3": 1})


@when("the new version's condition is planned")
def plan_condition(ctx: Ctx) -> None:
    key = current_key(ctx.log)
    assert key == ctx.key, "a scan that only changes tasks keeps the behaviour id"
    ctx.plan = coverage(condition_index(ctx.log, cid(key)), ctx.needed, SETTINGS.repeats)


@then(parsers.parse("{play:d} tasks are to be played and the other {reused:d} are reused"))
def to_play(ctx: Ctx, play: int, reused: int) -> None:
    assert ctx.plan is not None
    assert len(ctx.plan.tasks_to_play) == play
    assert len(ctx.plan.tasks_reused) == reused
    assert task_digest("3", 1) in ctx.plan.tasks_to_play
    assert task_digest("3", 0) not in ctx.plan.tasks_reused
    assert len(ctx.plan.missing) == play * SETTINGS.repeats
    # The estimate is the recorded cost per item times the items to play.
    assert ctx.plan.estimated_usd == pytest.approx(play * SETTINGS.repeats * 0.08)


# --- Settings (design note 119, "Adopted") ---------------------------------


def test_the_example_constitution_holds_the_adopted_values() -> None:
    loaded = condition_settings(yaml.safe_load(EXAMPLE_SETTINGS.read_text()))
    assert isinstance(loaded, ConditionSettings)
    adopted = loaded.model_copy(update={"baselines": {}})
    assert adopted == ConditionSettings(
        sentinel_episodes=8, drift_tolerance=0.03, look_limit=3, repeats=2
    )
    assert adopted == SETTINGS
    # The comparison dry run's baseline: retail's selection split and its evaluation tasks.
    assert loaded.baselines["retail"] == LineageSettings(
        department="retail",
        agent="gus",
        held_out=HeldOutSource(split="evaluation"),
        draw=DrawSpec(seed=20261015, size=15, block=5),
    )
    # Design note 143 (decisions 18 and 19): the environment's lineage over the scenarios'
    # layout, measured once; the step-wise control arms retired with the drawn journeys.
    assert sorted(loaded.baselines) == ["commerce-demo", "retail", "retail-team"]
    # Design notes 133 and 134: the Shop's team, keyed apart from Gus alone.
    assert loaded.baselines["retail-team"].team
    assert not loaded.baselines["retail"].team
    commerce = loaded.baselines["commerce-demo"]
    assert commerce.journey is not None
    assert commerce.journey.companies == {}  # the environment's unit agents (note 126)
    assert commerce.held_out.journeys is not None
    assert commerce.held_out.journeys.layout == "scenarios"
    assert lineage_repeats(loaded, commerce) == 1


DRAW = {"seed": 0, "size": 15, "block": 5}
SPLIT = {"held_out": {"split": "evaluation"}}


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"waive_model_versions": True}, "waive_model_versions"),
        ({"look_limit": 0}, "look_limit"),
        ({"drift_tolerance": 3}, "drift_tolerance"),
        ({"sentinel_episodes": -1}, "sentinel_episodes"),
        ({"repeats": 0}, "repeats"),
        ({"surprise": 1}, "surprise"),
        (
            {"baselines": {"retail": {"department": "retail", "held_out": {}, "draw": DRAW}}},
            "baselines.retail.held_out",
        ),
        (
            {"baselines": {"Retail desk": {"department": "retail", **SPLIT, "draw": DRAW}}},
            "baselines.Retail desk.[key]",
        ),
    ],
)
def test_settings_problems_name_the_field(change: dict[str, Any], field: str) -> None:
    data = {**yaml.safe_load(EXAMPLE_SETTINGS.read_text()), **change}
    problems = condition_settings(data)
    assert isinstance(problems, tuple)
    assert [(p.path, p.file) for p in problems] == [(field, f"constitution/{SETTINGS_FILE}")]


def test_content_and_behaviour_ids() -> None:
    one, other_catalogue = content(), content(catalogue="2")
    assert content_id(one) != content_id(other_catalogue)
    assert behaviour_id(one) == behaviour_id(other_catalogue)
    assert behaviour_id(one) != behaviour_id(content(context="d"))
    assert version_diff(one, other_catalogue) == ("scan.catalogue",)
    assert version_diff(one, one) == ()


# --- B055.14: the Overview's baseline condition card (note 055, amendment of 21 Oct 2026) ----


def lineages(*names: str) -> ConditionSettings:
    return ConditionSettings(
        baselines={
            name: LineageSettings(
                department=name, agent="gus", held_out=HeldOutSource(split="evaluation"),
                draw=DrawSpec(seed=1, size=5, block=5),
            )
            for name in names
        }
    )  # fmt: skip


class ViewCtx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.view: BaselinesView | None = None
        self.sentinels: tuple[SentinelRecorded, ...] = ()

    def card(self, name: str) -> BaselineCard:
        assert self.view is not None
        found = next((c for c in self.view.baselines if c.baseline == name), None)
        assert found is not None, self.view
        return found


@pytest.fixture
def view_ctx() -> ViewCtx:
    return ViewCtx()


@given(
    parsers.parse(
        'a baselines log with "{baseline}" at version 2, measured on {tasks:d} tasks with '
        "1 failed item"
    )
)
def at_version_2_measured(view_ctx: ViewCtx, baseline: str, tasks: int) -> None:
    log = adopt(adopt(opened(), content()), content(context="d"), cites=("scan:second",))
    condition = cid(current_key(log))
    for task in range(tasks):
        for repeat in range(SETTINGS.repeats):
            outcome = "fail" if (task, repeat) == (0, 1) else "pass"
            log = add(log, item(condition, str(task), repeat, version=2, outcome=outcome))
    view_ctx.log = log


@given(
    parsers.parse(
        'a flag on its condition that a person waived, and a flag on "{field}" not waived'
    )
)
def flagged(view_ctx: ViewCtx, field: str) -> None:
    condition = cid(current_key(view_ctx.log))
    log = add(view_ctx.log, ConditionFlagged(condition=condition, fields=("gateway",)))
    log = add(log, ConditionWaived(condition=condition, fields=("gateway",), reason="same"), PERSON)
    view_ctx.log = add(log, ConditionFlagged(condition=condition, fields=(field,)))


@given(parsers.parse("sentinel replays from {runs:d} experiments on its condition"))
def sentinels_from(view_ctx: ViewCtx, runs: int) -> None:
    condition = cid(current_key(view_ctx.log))
    view_ctx.sentinels = tuple(
        sentinel(condition, f"exp-{run}", task, passed=True, before=(True, task != 0))
        for run in range(runs)
        for task in range(3)
    )
    for replay in view_ctx.sentinels:
        view_ctx.log = add(view_ctx.log, replay)


@given(
    parsers.parse(
        'a baselines log with "{baseline}" at version 1, measured on {tasks:d} tasks on "{profile}"'
    )
)
def measured_elsewhere(view_ctx: ViewCtx, baseline: str, tasks: int, profile: str) -> None:
    log = adopt(opened(), content(), baseline=baseline)
    found = lineage(log, baseline)
    assert isinstance(found, Lineage)
    assert found.current is not None
    condition = condition_id(found.current.behaviour_id, profile)
    for task in range(tasks):
        for repeat in range(SETTINGS.repeats):
            recorded = item(condition, str(task), repeat).model_copy(update={"profile": profile})
            log = add(log, recorded)
    view_ctx.log = log


@given(parsers.parse('a baselines log with "{baseline}" adopted at version 1'))
def view_at_version_1(view_ctx: ViewCtx, baseline: str) -> None:
    view_ctx.log = adopt(opened(), content(), baseline=baseline)


@when(
    parsers.parse(
        "the baselines view is projected for the profile with the tasks {first:d} to {last:d}"
    )
)
def view_projected(view_ctx: ViewCtx, first: int, last: int) -> None:
    view_ctx.view = baselines_view(
        view_ctx.log, lineages("retail"), PROFILE, {"retail": needed(range(first, last + 1))}
    )


@when(
    parsers.parse(
        'the baselines view is projected with no tasks for "{name}" and a lineage "{other}"'
    )
)
def view_without_tasks(view_ctx: ViewCtx, name: str, other: str) -> None:
    view_ctx.view = baselines_view(view_ctx.log, lineages(name, other), PROFILE, {})


@then(
    parsers.parse(
        'the card of "{name}" shows version {number:d} of {count:d}, adopted by "{person}" '
        'for "{reason}"'
    )
)
def card_version(
    view_ctx: ViewCtx, name: str, number: int, count: int, person: str, reason: str
) -> None:
    card = view_ctx.card(name)
    assert card.current is not None
    assert (card.current.number, card.versions) == (number, count)
    assert (card.current.person, card.current.reason) == (person, reason)
    assert (card.department, card.agent) == (name, "gus")


@then(
    parsers.parse(
        "its condition shows {items:d} items, {passes:d} passed, the recorded spend and only "
        '"{field}" stale'
    )
)
def card_condition(view_ctx: ViewCtx, items: int, passes: int, field: str) -> None:
    card = view_ctx.card("retail")
    assert card.condition is not None
    index = condition_index(view_ctx.log, card.condition.condition)
    assert (card.condition.items, card.condition.passed) == (items, passes)
    assert card.condition.failed == items - passes
    assert card.condition.spend_usd == pytest.approx(index.spend_usd)
    assert card.condition.stale == (field,)
    assert card.condition.version == 2
    assert card.condition.profile == PROFILE


@then("its drift is the drift estimate of the sentinel replays")
def card_drift(view_ctx: ViewCtx) -> None:
    card = view_ctx.card("retail")
    assert card.condition is not None
    expected = drift_estimate(
        view_ctx.sentinels, condition=card.condition.condition, tolerance=SETTINGS.drift_tolerance
    )
    assert card.condition.drift == expected


@then(parsers.parse("its coverage is the coverage of the tasks {first:d} to {last:d}"))
def card_coverage(view_ctx: ViewCtx, first: int, last: int) -> None:
    card = view_ctx.card("retail")
    assert card.condition is not None
    index = condition_index(view_ctx.log, card.condition.condition)
    expected = coverage(
        index, needed(range(first, last + 1)), SETTINGS.repeats, usd_per_episode=None
    )
    assert card.condition.coverage == expected
    assert not expected.covered
    assert len(expected.tasks_to_play) == 2


@then(parsers.parse('the card of "{name}" has no coverage'))
def card_no_coverage(view_ctx: ViewCtx, name: str) -> None:
    card = view_ctx.card(name)
    assert card.condition is not None
    assert card.condition.coverage is None
    assert card.condition.items == 0


@then(parsers.parse('the card of "{name}" has no version and no condition'))
def card_empty(view_ctx: ViewCtx, name: str) -> None:
    card = view_ctx.card(name)
    assert (card.current, card.versions, card.condition, card.others) == (None, 0, None, ())


@then(parsers.parse('the card of "{name}" has an empty condition on the profile'))
def card_empty_condition(view_ctx: ViewCtx, name: str) -> None:
    card = view_ctx.card(name)
    assert card.condition is not None
    assert card.condition.items == 0
    assert card.condition.coverage is not None
    assert not card.condition.coverage.covered


@then(parsers.parse('one other condition, on "{profile}", with {items:d} items'))
def card_others(view_ctx: ViewCtx, profile: str, items: int) -> None:
    others = view_ctx.card("retail").others
    assert [(o.profile, o.items) for o in others] == [(profile, items)]
