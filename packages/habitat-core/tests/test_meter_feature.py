"""Step definitions for features/meter.feature (design note 103). Pure: usage records, works
and budgets built in the test."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.meter import (
    Admission,
    BudgetScope,
    Metered,
    Reading,
    UsageRecord,
    Work,
    admit,
    experiment_admission,
    experiment_spend,
    fold,
    parse_tag,
    reading,
)
from habitat_core.workspace import PricesManifest

scenarios("meter.feature")

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
PER = 1_000_000


def prices(**models: tuple[float, float, float]) -> PricesManifest:
    return PricesManifest.model_validate(
        {
            "version": 0,
            "currency": "USD",
            "per_tokens": PER,
            "retrieved": "2026-10-15",
            "source": "https://example.com/prices",
            "models": {
                name: {"input": i, "cached_input": c, "output": o}
                for name, (i, c, o) in models.items()
            },
        }
    )


# One price for the reading scenarios: a dollar per million tokens of every class.
FLAT = prices(flat=(1.0, 1.0, 1.0))


def record(
    tag: str | None,
    *,
    model: str = "flat",
    role: str = "agent.ava.resolve",
    input_tokens: int = 0,
    cached: int = 0,
    output: int = 0,
    status: int = 200,
    end: datetime = NOW,
    span: str | None = None,
) -> UsageRecord:
    return UsageRecord(
        span=span,
        tag=parse_tag(tag),
        raw_tag=tag,
        role=role,
        model=model,
        status=status,
        start=end - timedelta(seconds=2),
        end=end,
        input_tokens=input_tokens,
        cached_input_tokens=cached,
        output_tokens=output,
    )


def usd_record(tag: str, usd: float, *, end: datetime = NOW, status: int = 200) -> UsageRecord:
    """A record worth `usd` at the flat price: its input tokens."""
    return record(tag, input_tokens=round(usd * PER), end=end, status=status)


class Ctx:
    def __init__(self) -> None:
        self.records: list[UsageRecord] = []
        self.prices: PricesManifest = FLAT
        self.metered: Metered | None = None
        self.works: list[Work] = []
        self.read: Reading | None = None
        self.settle = 15.0
        self.now = NOW
        self.admission: Admission | None = None
        self.folds: list[Metered] = []
        self.scopes: list[BudgetScope] = []
        self.answer: object = None
        self.runs: list[tuple[float, float | None, bool]] = []
        self.cap = 0.0
        self.reserve = 0.0
        self.spend: float | None = None
        self.accounts: tuple[str, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def number(text: str) -> int:
    return int(text.replace(",", ""))


# --- B103.1 ----------------------------------------------------------------------------------


@given(parsers.parse("a usage record with no meter tag and {n} input tokens"))
def untagged(ctx: Ctx, n: str) -> None:
    ctx.records.append(record(None, input_tokens=number(n)))


@given(parsers.re(r'a usage record tagged "(?P<tag>[^"]*)" with (?P<n>[\d,]+) input tokens$'))
def tagged(ctx: Ctx, tag: str, n: str) -> None:
    ctx.records.append(record(tag, input_tokens=number(n)))


@when("the records are folded")
def folded(ctx: Ctx) -> None:
    ctx.metered = fold(ctx.records, ctx.prices)


@then(parsers.parse('account "{account}" holds {n} input tokens'))
def account_input(ctx: Ctx, account: str, n: str) -> None:
    assert ctx.metered is not None
    total = ctx.metered.account(account)
    assert total.uncached_input + total.cached_input == number(n)


@then(parsers.parse("the unattributed calls are {calls:d}, with {n} input tokens"))
def unattributed(ctx: Ctx, calls: int, n: str) -> None:
    assert ctx.metered is not None
    found = ctx.metered.unattributed
    assert found.calls == calls
    assert found.uncached_input + found.cached_input == number(n)


@then("no account holds it and it is unattributed")
def no_account(ctx: Ctx) -> None:
    assert ctx.metered is not None
    assert ctx.metered.accounts() == ()
    assert ctx.metered.unattributed.calls == 1


# --- B103.6 and B103.10: the reading --------------------------------------------------------


def finished_work(
    episode: str, account: str, ago: float, calls: int, usd: float = 0.07, work: str = "panel"
) -> Work:
    return Work(
        account=account,
        work=work,
        episode=episode,
        state="finished",
        ended=NOW - timedelta(seconds=ago),
        estimate_usd=0.08,
        archive_usd=usd,
        archive_calls={"agent": calls},
    )


@given(
    parsers.parse(
        'episode "{episode}" of account "{account}" finished {ago:d} seconds ago with {calls:d} '
        "successful calls in its archive"
    )
)
def finished_ago(ctx: Ctx, episode: str, account: str, ago: int, calls: int) -> None:
    ctx.works.append(finished_work(episode, account, ago, calls))


@given(
    parsers.parse(
        'episode "{episode}" of account "{account}" finished with {calls:d} successful calls and '
        "${usd:g} in its archive"
    )
)
def finished_with(ctx: Ctx, episode: str, account: str, calls: int, usd: float) -> None:
    ctx.works.append(finished_work(episode, account, 60, calls, usd))


@given(parsers.parse('the usage stream holds {calls:d} successful calls for "{tag}"'))
def stream_calls(ctx: Ctx, calls: int, tag: str) -> None:
    ctx.records.extend(record(tag, input_tokens=1000) for _ in range(calls))


@given(parsers.parse('the usage stream holds {calls:d} successful calls and ${usd:g} for "{tag}"'))
def stream_calls_usd(ctx: Ctx, calls: int, usd: float, tag: str) -> None:
    each = usd / calls
    ctx.records.extend(usd_record(tag, each) for _ in range(calls))


@given(parsers.parse('the usage stream holds ${usd:g} for "{tag}"'))
def stream_usd(ctx: Ctx, usd: float, tag: str) -> None:
    ctx.records.append(usd_record(tag, usd))


@given(
    parsers.parse(
        'account "{account}" has an admitted episode "{episode}" still running, estimated at '
        "${usd:g}"
    )
)
def running(ctx: Ctx, account: str, episode: str, usd: float) -> None:
    ctx.works.append(
        Work(account=account, work="panel", episode=episode, state="running", estimate_usd=usd)
    )


@given(
    parsers.parse(
        'account "{account}" has a failed episode "{episode}" that ended {ago:d} seconds ago, '
        "estimated at ${usd:g}"
    )
)
def failed(ctx: Ctx, account: str, episode: str, ago: int, usd: float) -> None:
    ctx.works.append(
        Work(
            account=account,
            work="panel",
            episode=episode,
            state="failed",
            ended=NOW - timedelta(seconds=ago),
            estimate_usd=usd,
        )
    )


@when(parsers.parse("the meter is read with a settle time of {seconds:d} seconds"))
def read_settle(ctx: Ctx, seconds: int) -> None:
    ctx.settle = float(seconds)
    ctx.read = reading(fold(ctx.records, ctx.prices), ctx.works, now=ctx.now, settle=ctx.settle)


@when("the meter is read")
def read(ctx: Ctx) -> None:
    ctx.read = reading(fold(ctx.records, ctx.prices), ctx.works, now=ctx.now, settle=ctx.settle)


@when(parsers.parse("{seconds:d} more seconds pass and the meter is read again"))
def read_later(ctx: Ctx, seconds: int) -> None:
    ctx.now = ctx.now + timedelta(seconds=seconds)
    read(ctx)


@then(parsers.parse('the reading counts the archive\'s usage for "{episode}"'))
def counts_archive(ctx: Ctx, episode: str) -> None:
    assert ctx.read is not None
    work = next(w for w in ctx.works if w.episode == episode)
    assert ctx.read.episode_usd(episode) == pytest.approx(work.archive_usd)


@then(parsers.parse('the reading is incomplete, naming "{episode}"'))
def incomplete(ctx: Ctx, episode: str) -> None:
    assert ctx.read is not None
    assert episode in ctx.read.incomplete


@then(parsers.parse('admission of any further work refuses with "{cause}"'))
def refuses_incomplete(ctx: Ctx, cause: str) -> None:
    assert ctx.read is not None
    found = admit(ctx.read, 0.01, (BudgetScope(name="run", cap=100.0, spent=0.0),))
    assert not found.admitted
    assert found.cause == cause


@then("the reading is complete")
def complete(ctx: Ctx) -> None:
    assert ctx.read is not None
    assert ctx.read.incomplete == ()


@then(parsers.parse('the reading counts ${usd:g} for "{episode}"'))
def counts_usd(ctx: Ctx, usd: float, episode: str) -> None:
    assert ctx.read is not None
    assert ctx.read.episode_usd(episode) == pytest.approx(usd)


@then(parsers.parse('no call of "{episode}" counts twice'))
def not_twice(ctx: Ctx, episode: str) -> None:
    assert ctx.read is not None
    assert ctx.read.total_usd == pytest.approx(ctx.read.episode_usd(episode))


# --- B103.7: classes and prices ------------------------------------------------------------


@given(
    parsers.parse(
        'a price table with model "{model}" at ${i:g} input, ${c:g} cached input and ${o:g} '
        "output per million tokens"
    )
)
def one_price(ctx: Ctx, model: str, i: float, c: float, o: float) -> None:
    ctx.prices = prices(**{model: (i, c, o)})


@given(
    parsers.parse(
        'a usage record tagged "{tag}" on model "{model}" with {n} input tokens of which '
        "{cached} cached, and {out} output tokens"
    )
)
def classes(ctx: Ctx, tag: str, model: str, n: str, cached: str, out: str) -> None:
    ctx.records.append(
        record(tag, model=model, input_tokens=number(n), cached=number(cached), output=number(out))
    )


@then(
    parsers.parse(
        'account "{account}" holds {uncached} uncached input, {cached} cached input and {out} '
        "output tokens"
    )
)
def class_totals(ctx: Ctx, account: str, uncached: str, cached: str, out: str) -> None:
    assert ctx.metered is not None
    total = ctx.metered.account(account)
    assert (total.uncached_input, total.cached_input, total.output) == (
        number(uncached),
        number(cached),
        number(out),
    )


@then(parsers.parse("its spend is ${usd:g}"))
def spend_is(ctx: Ctx, usd: float) -> None:
    assert ctx.metered is not None
    assert ctx.metered.account("run-a").usd == pytest.approx(usd)


@given(parsers.parse('a price table with models "{a}" and "{b}" at different prices'))
def two_prices(ctx: Ctx, a: str, b: str) -> None:
    ctx.prices = prices(**{a: (0.1, 0.01, 0.4), b: (0.3, 0.03, 2.5)})


@given(parsers.parse('a usage record of role "{role}" on model "{model}"'))
def role_record(ctx: Ctx, role: str, model: str) -> None:
    ctx.records.append(
        record("run-a/panel/ep1", model=model, role=role, input_tokens=1_000, output=100)
    )


@then(parsers.parse('the record is priced at "{model}"\'s price'))
def priced_at(ctx: Ctx, model: str) -> None:
    assert ctx.metered is not None
    price = ctx.prices.models[model]
    expected = (1_000 * price.input + 100 * price.output) / PER
    assert ctx.metered.account("run-a").usd == pytest.approx(expected)


@given(parsers.parse('a price table without model "{model}"'))
def without(ctx: Ctx, model: str) -> None:
    ctx.prices = prices(other=(1.0, 1.0, 1.0))


@given(parsers.parse('a usage record tagged "{tag}" on model "{model}" with {n} input tokens'))
def unpriced_record(ctx: Ctx, tag: str, model: str, n: str) -> None:
    ctx.records.append(record(tag, model=model, input_tokens=number(n)))


@then(parsers.parse('account "{account}" holds {n} unpriced tokens'))
def unpriced(ctx: Ctx, account: str, n: str) -> None:
    assert ctx.metered is not None
    assert ctx.metered.account(account).unpriced_tokens == number(n)


@then("its spend in dollars is none, not zero")
def none_dollars(ctx: Ctx) -> None:
    assert ctx.metered is not None
    assert ctx.metered.account("run-a").usd is None


@given(parsers.parse("{n:d} usage records over {k:d} accounts, drawn with seed {seed:d}"))
def drawn(ctx: Ctx, n: int, k: int, seed: int) -> None:
    rng = random.Random(seed)
    ctx.prices = prices(flat=(1.0, 0.1, 4.0))
    for i in range(n):
        tag = f"run-{rng.randrange(k)}/w{rng.randrange(3)}/ep{rng.randrange(20)}"
        input_tokens = rng.randrange(1, 50_000)
        ctx.records.append(
            record(
                tag if rng.random() > 0.1 else None,
                input_tokens=input_tokens,
                cached=rng.randrange(0, input_tokens),
                output=rng.randrange(0, 5_000),
                status=200 if rng.random() > 0.05 else 429,
                end=NOW + timedelta(seconds=i),
                span=f"span-{i}",
            )
        )


@when("they are folded in their order, in reverse, and twice over the same lines")
def three_folds(ctx: Ctx) -> None:
    ctx.folds = [
        fold(ctx.records, ctx.prices),
        fold(list(reversed(ctx.records)), ctx.prices),
        fold([*ctx.records, *ctx.records], ctx.prices),
    ]


@then("the three folds are equal")
def equal_folds(ctx: Ctx) -> None:
    first, second, third = ctx.folds
    assert first == second == third


# --- B103.12: experiments and budget scopes ------------------------------------------------


def euros(text: str) -> float:
    return float(text.replace("€", "").replace(",", ""))


@given(parsers.parse("an experiment capped at {cap} with a reserve of {share:d}%"))
def experiment(ctx: Ctx, cap: str, share: int) -> None:
    ctx.cap = euros(cap)
    ctx.reserve = share / 100


@given(parsers.parse("its first run metered {spent}, finished"))
def first_run(ctx: Ctx, spent: str) -> None:
    ctx.runs.append((euros(spent), None, True))


@given(parsers.parse("its second run metered {spent} of its {cap} cap, interrupted"))
def second_run(ctx: Ctx, spent: str, cap: str) -> None:
    ctx.runs.append((euros(spent), euros(cap), False))


@when("the second run would resume")
def would_resume(ctx: Ctx) -> None:
    spent = sum(s for s, _, _ in ctx.runs)
    run_spent, run_cap, _ = ctx.runs[-1]
    assert run_cap is not None
    ctx.answer = experiment_admission(
        spent=spent, run_cap=run_cap, run_spent=run_spent, cap=ctx.cap, reserve_share=ctx.reserve
    )


@then(
    parsers.parse(
        "admission counts {first} + {second} spent, {remaining} remaining for the second run and "
        "{reserved} reserved"
    )
)
def admission_counts(ctx: Ctx, first: str, second: str, remaining: str, reserved: str) -> None:
    found = ctx.answer
    assert found.spent == pytest.approx(euros(first) + euros(second))  # type: ignore[attr-defined]
    assert found.remaining == pytest.approx(euros(remaining))  # type: ignore[attr-defined]
    assert found.reserved == pytest.approx(euros(reserved))  # type: ignore[attr-defined]


@then("it is admitted")
def admitted(ctx: Ctx) -> None:
    assert ctx.answer.admitted  # type: ignore[attr-defined]


@given(parsers.parse("its runs metered {spent}"))
def runs_metered(ctx: Ctx, spent: str) -> None:
    ctx.runs = [(euros(spent), None, True)]


@when(parsers.parse("a run capped at {cap} would start"))
def would_start(ctx: Ctx, cap: str) -> None:
    ctx.answer = experiment_admission(
        spent=sum(s for s, _, _ in ctx.runs),
        run_cap=euros(cap),
        run_spent=0.0,
        cap=ctx.cap,
        reserve_share=ctx.reserve,
    )


@then(
    parsers.parse(
        "it is refused: {spent} spent, {run} for the run and {reserved} reserved exceed {cap}"
    )
)
def refused_run(ctx: Ctx, spent: str, run: str, reserved: str, cap: str) -> None:
    found = ctx.answer
    assert not found.admitted  # type: ignore[attr-defined]
    assert found.spent == pytest.approx(euros(spent))  # type: ignore[attr-defined]
    assert found.remaining == pytest.approx(euros(run))  # type: ignore[attr-defined]
    assert found.reserved == pytest.approx(euros(reserved))  # type: ignore[attr-defined]
    assert ctx.cap == pytest.approx(euros(cap))


@given(
    parsers.parse(
        "a run capped at {run_cap} that has spent {run_spent}, in an experiment capped at "
        "{cap} that has spent {spent}"
    )
)
def scopes(ctx: Ctx, run_cap: str, run_spent: str, cap: str, spent: str) -> None:
    ctx.scopes = [
        BudgetScope(name="run", cap=euros(run_cap), spent=euros(run_spent)),
        BudgetScope(name="experiment", cap=euros(cap), spent=euros(spent)),
    ]


@when(parsers.parse("work estimated at {estimate} is admitted with no headroom and no reserve"))
def admit_work(ctx: Ctx, estimate: str) -> None:
    ctx.admission = admit(Reading(), euros(estimate), tuple(ctx.scopes))


@then("it is refused for the experiment's budget, not the run's")
def refused_experiment(ctx: Ctx) -> None:
    assert ctx.admission is not None
    assert not ctx.admission.admitted
    assert ctx.admission.scope == "experiment"


# --- B103.15 --------------------------------------------------------------------------------


@given(
    parsers.parse(
        'usage records on account "{a}" worth ${usd_a:g} and on account "{b}" worth ${usd_b:g}'
    )
)
def two_accounts(ctx: Ctx, a: str, usd_a: float, b: str, usd_b: float) -> None:
    ctx.records += [usd_record(f"{a}/measure/-", usd_a), usd_record(f"{b}/panel/ep1", usd_b)]


@given(parsers.parse('an experiment whose runs are "{run}"'))
def experiment_runs(ctx: Ctx, run: str) -> None:
    ctx.accounts = (run,)


@when("the experiment's spend is folded")
def experiment_folded(ctx: Ctx) -> None:
    ctx.spend = experiment_spend(fold(ctx.records, ctx.prices), ctx.accounts)


@then(parsers.parse("it is ${usd:g}"))
def spend_equals(ctx: Ctx, usd: float) -> None:
    assert ctx.spend == pytest.approx(usd)
