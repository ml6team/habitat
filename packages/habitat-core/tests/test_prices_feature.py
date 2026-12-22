"""Step definitions for features/prices.feature (design note 071)."""

from typing import Any

import pytest
import yaml
from hypothesis import given as given_
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.episodes import EpisodeArchive, EpisodeRecord, Usage, archive_digest
from habitat_core.floor_types import UsageTotals
from habitat_core.gateway import split_option
from habitat_core.prices import (
    RolePrice,
    Spend,
    episode_cost,
    publishable,
    role_prices,
    spend,
    usage_cost,
)
from habitat_core.problems import Problem
from habitat_core.simulated import Attempt, AttemptOutcome, attempt_usage
from habitat_core.workspace import (
    ModelsManifest,
    Price,
    RawFile,
    Route,
    Workspace,
    validate_workspace,
)

from .workspaces import REFERENCE, REPO, raw_reference

scenarios("prices.feature")


def reference_with_prices() -> Workspace:
    raw = raw_reference().model_copy(
        update={
            "prices": RawFile(
                name="prices.yaml",
                data=yaml.safe_load((REFERENCE / "prices.yaml").read_text()),
            )
        }
    )
    found = validate_workspace(raw)
    assert isinstance(found, Workspace), found
    return found


class Ctx:
    def __init__(self) -> None:
        self.workspace = reference_with_prices()
        self.usage: tuple[Usage, ...] = (
            Usage(role="agent.ava.resolve", calls=1, input_tokens=1000, output_tokens=100),
        )
        self.episodes: tuple[tuple[Usage, ...], ...] = ()
        self.cost: float | None = -1.0
        self.raw: dict[str, Any] = {}
        self.loaded: Workspace | tuple[Problem, ...] | None = None
        self.listed: tuple[RolePrice, ...] = ()
        self.spent: Spend | None = None
        # Design note 093: the simulated person's calls, and the attempts they come from.
        self.person: tuple[Usage, ...] = ()
        self.attempts: tuple[Attempt, ...] = ()
        self.old_attempt = ""
        self.loaded_attempt: Attempt | None = None
        self.archives: tuple[tuple[str, EpisodeArchive], ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the reference workspace with its price table")
def priced(ctx: Ctx) -> None:
    assert ctx.workspace.prices is not None
    assert ctx.workspace.prices.retrieved == "2026-10-09"


@given("the stub profile routes the agent's triage to a model with no price")
def unpriced_triage(ctx: Ctx) -> None:
    models = ctx.workspace.models
    stub = {**models.profiles["stub"], "agent.ava.triage": Route(backend="fake", model="unpriced")}
    ctx.workspace = ctx.workspace.model_copy(
        update={
            "models": ModelsManifest.model_validate(
                {**models.model_dump(), "profiles": {**models.profiles, "stub": stub}}
            )
        }
    )
    ctx.usage = (
        Usage(role="agent.ava.resolve", calls=1, input_tokens=1000, output_tokens=100),
        Usage(role="agent.ava.triage", calls=1, input_tokens=300, output_tokens=5),
    )


@given(
    parsers.parse(
        "an episode whose resolve role used {total:d} input tokens, {cached:d} of them cached, "
        "and {output:d} output tokens"
    )
)
def resolve_usage(ctx: Ctx, total: int, cached: int, output: int) -> None:
    ctx.usage = (
        Usage(
            role="agent.ava.resolve",
            calls=3,
            input_tokens=total,
            cached_input_tokens=cached,
            output_tokens=output,
        ),
    )


@when(parsers.parse('the cost of an episode on the "{profile}" profile is computed'))
def compute(ctx: Ctx, profile: str) -> None:
    ctx.cost = episode_cost(ctx.workspace, profile, ctx.usage)


@then("the cost is none")
def none_cost(ctx: Ctx) -> None:
    assert ctx.cost is None


@then(parsers.parse("the cost is {dollars:g} dollars"))
def cost_is(ctx: Ctx, dollars: float) -> None:
    assert ctx.cost == pytest.approx(dollars, abs=1e-9)


FLAWS: dict[str, tuple[str, object]] = {
    "a credential-shaped value in its source": (
        "source",
        "https://example.com/pricing?key=AIzaSyThisLooksLikeAKey000000",
    ),
    "a negative input price": ("input", -0.1),
    "a stand-in priced as a model it does not price": ("priced_as", "gemini-0"),
}


@given(parsers.parse("a price table with {flaw}"))
def flawed(ctx: Ctx, flaw: str) -> None:
    data: dict[str, Any] = yaml.safe_load((REFERENCE / "prices.yaml").read_text())
    field, value = FLAWS[flaw]
    if field == "source":
        data["source"] = value
    elif field == "input":
        data["models"]["gemini-3.5-flash"]["input"] = value
    else:
        data["priced_as"]["stub-agent"] = value
    ctx.raw = data


@when("the workspace is loaded")
def load(ctx: Ctx) -> None:
    raw = raw_reference().model_copy(update={"prices": RawFile(name="prices.yaml", data=ctx.raw)})
    ctx.loaded = validate_workspace(raw)


@then(parsers.parse('it is refused naming "{field}"'))
def refused(ctx: Ctx, field: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    named = [p for p in ctx.loaded if p.file == "prices.yaml"]
    assert any(field in (p.path or "") or field in p.message for p in named), named


@when(parsers.parse('the prices of the "{profile}" profile are listed per role'))
def list_prices(ctx: Ctx, profile: str) -> None:
    found = role_prices(ctx.workspace, profile)
    assert not any(isinstance(r, Problem) for r in found)
    ctx.listed = tuple(r for r in found if isinstance(r, RolePrice))
    # Note 099 amends B071.10: every declared role, and beside them each agent role's options.
    declared = {r.role for r in ctx.listed if split_option(r.role)[1] is None}
    assert declared == set(ctx.workspace.models.roles)
    options = sorted(ctx.workspace.models.options.get(profile, {}))
    assert {r.role for r in ctx.listed} - declared == {
        f"{role}@{option}" for role in declared if role.startswith("agent.") for option in options
    }


@then(
    parsers.parse('"{role}" is priced at {input:g}, {cached:g} and {output:g} per million tokens')
)
def priced_at(ctx: Ctx, role: str, input: float, cached: float, output: float) -> None:
    row = next(r for r in ctx.listed if r.role == role)
    assert row.price == Price(input=input, cached_input=cached, output=output)


@then(parsers.parse('"{role}" has no price'))
def has_no_price(ctx: Ctx, role: str) -> None:
    row = next(r for r in ctx.listed if r.role == role)
    assert row.price is None


@then(parsers.parse('the profile "{profile}" is {verdict} for the post'))
def for_the_post(profile: str, verdict: str) -> None:
    assert publishable(profile) is (verdict == "publishable")


@given(
    parsers.parse(
        "two episodes whose resolve role used {total:d} input tokens and {output:d} output "
        "tokens each"
    )
)
def two_episodes(ctx: Ctx, total: int, output: int) -> None:
    usage = Usage(role="agent.ava.resolve", calls=1, input_tokens=total, output_tokens=output)
    ctx.episodes = ((usage,), (usage,))


@when(parsers.parse('the spend on the "{profile}" profile is folded'))
def fold_spend(ctx: Ctx, profile: str) -> None:
    ctx.spent = spend(ctx.workspace, profile, ctx.episodes)


@then(
    parsers.parse('"{role}" made {calls:d} calls with {total:d} input and {output:d} output tokens')
)
def spend_row(ctx: Ctx, role: str, calls: int, total: int, output: int) -> None:
    assert ctx.spent is not None
    row = next(r for r in ctx.spent.rows if r.role == role)
    assert (row.calls, row.input_tokens, row.output_tokens) == (calls, total, output)


@then(parsers.parse("the total is {dollars:g} dollars"))
def total_is(ctx: Ctx, dollars: float) -> None:
    assert ctx.spent is not None
    assert ctx.spent.usd == pytest.approx(dollars, abs=1e-9)
    assert ctx.spent.publishable
    assert ctx.spent.episodes == 2


# --- Design note 093 ---------------------------------------------------------------------------

SAMPLE_ARCHIVES = REPO / "fixtures" / "sample-run" / "trajectories"
AT = "2026-10-10T08:00:00Z"
OLD_ATTEMPT = (
    '{"request": 5, "answerer": "person.desk_reviewer", "digest": "sha256:54aed1aee870", '
    '"outcome": "answered", "reason": "", "seq": 9, "usage": {"calls": 1, "input_tokens": 722, '
    '"cached_input_tokens": 0, "output_tokens": 86}, "at": "' + AT + '"}'
)


@given("an episode record and an attempt line written before note 093")
def written_before(ctx: Ctx) -> None:
    paths = sorted(SAMPLE_ARCHIVES.glob("*.json"))
    assert paths
    ctx.archives = tuple(
        (path.stem, EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8")))
        for path in paths
    )
    ctx.old_attempt = OLD_ATTEMPT


@when("they are loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded_attempt = Attempt.model_validate_json(ctx.old_attempt)


@then("the record has no customer usage and its archive keeps its digest")
def old_record(ctx: Ctx) -> None:
    for name, archive in ctx.archives:
        assert archive.record.customer_usage is None
        assert "customer_usage" not in archive.record.model_dump(mode="json")
        assert archive_digest(archive) == f"sha256:{name}"
    record = EpisodeRecord.model_validate(ctx.archives[0][1].record.model_dump(mode="json"))
    assert record == ctx.archives[0][1].record


@then("the attempt names no role and no profile")
def old_attempt(ctx: Ctx) -> None:
    found = ctx.loaded_attempt
    assert found is not None
    assert (found.role, found.profile) == (None, None)
    assert "role" not in found.model_dump(mode="json")
    assert "profile" not in found.model_dump(mode="json")


@given(
    parsers.parse(
        'each episode\'s customer on "{role}" used {total:d} input tokens and {output:d} output '
        "tokens"
    )
)
def customer_each(ctx: Ctx, role: str, total: int, output: int) -> None:
    customer = Usage(role=role, calls=1, input_tokens=total, output_tokens=output)
    ctx.episodes = tuple((*usage, customer) for usage in ctx.episodes)


@given(
    parsers.parse(
        'a simulated person\'s call on "{role}" that used {total:d} input tokens and {output:d} '
        "output tokens"
    )
)
def person_call(ctx: Ctx, role: str, total: int, output: int) -> None:
    ctx.person = (Usage(role=role, calls=1, input_tokens=total, output_tokens=output),)


@when(
    parsers.parse(
        'the spend on the "{profile}" profile is folded with the simulated person\'s calls'
    )
)
@when(parsers.parse('the spend on the "{profile}" profile is folded with that usage'))
def fold_with_person(ctx: Ctx, profile: str) -> None:
    ctx.spent = spend(ctx.workspace, profile, ctx.episodes, ctx.person)


@then(parsers.parse('"{role}" is among the roles without a price'))
def among_unpriced(ctx: Ctx, role: str) -> None:
    assert ctx.spent is not None
    assert role in ctx.spent.unpriced
    assert next(r for r in ctx.spent.rows if r.role == role).usd is None


@then(
    parsers.parse(
        "the total spend is {dollars:g} dollars over {episodes:d} episodes and {calls:d} "
        "simulated-person call"
    )
)
def total_spend(ctx: Ctx, dollars: float, episodes: int, calls: int) -> None:
    assert ctx.spent is not None
    assert ctx.spent.usd == pytest.approx(dollars, abs=1e-9)
    assert (ctx.spent.episodes, ctx.spent.person_calls) == (episodes, calls)


def attempt(
    outcome: AttemptOutcome, answerer: str, role: str | None, usage: UsageTotals | None
) -> Attempt:
    return Attempt.model_validate(
        {
            "request": 3, "answerer": answerer, "digest": "sha256:persona", "outcome": outcome,
            "usage": usage.model_dump() if usage else None, "at": AT,
            **({"role": role, "profile": "stub"} if role else {}),
        }
    )  # fmt: skip


@given(
    parsers.parse(
        'an attempt by "{answerer}" that names no role and used {total:d} input tokens and '
        "{output:d} output tokens"
    )
)
def roleless(ctx: Ctx, answerer: str, total: int, output: int) -> None:
    used = UsageTotals(calls=1, input_tokens=total, output_tokens=output)
    ctx.attempts = (attempt("answered", answerer, None, used),)


@given(
    parsers.parse(
        "a scripted attempt without usage, an unparsed attempt with usage and an answered "
        'attempt with usage, on "{role}"'
    )
)
def three_attempts(ctx: Ctx, role: str) -> None:
    used = UsageTotals(calls=1, input_tokens=400, output_tokens=30)
    ctx.attempts = (
        attempt("answered", "person.scripted", None, None),
        attempt("unparsed", "person.desk_reviewer", role, used),
        attempt("answered", "person.desk_reviewer", role, used),
    )


@when("the simulated person's usage is taken from the attempts")
def taken(ctx: Ctx) -> None:
    ctx.person = tuple(u for u in map(attempt_usage, ctx.attempts) if u is not None)


@then(
    parsers.parse(
        'it is {calls:d} call on "{role}" with {total:d} input and {output:d} output tokens'
    )
)
def one_call(ctx: Ctx, calls: int, role: str, total: int, output: int) -> None:
    assert [(u.role, u.calls, u.input_tokens, u.output_tokens) for u in ctx.person] == [
        (role, calls, total, output)
    ]


@then(parsers.parse('it is {calls:d} calls on "{role}"'))
def calls_on(ctx: Ctx, calls: int, role: str) -> None:
    assert len(ctx.person) == calls
    assert {u.role for u in ctx.person} == {role}


# --- B071.3 as a law -------------------------------------------------------------------------

PRICE = Price(input=0.33, cached_input=0.033, output=2.75)
counts = st.integers(0, 10_000_000)


@given_(counts, counts, counts, st.integers(0, 10_000_000))
def test_b071_3_cost_grows_with_tokens_and_caching_never_raises_it(
    total: int, cached: int, output: int, more: int
) -> None:
    cached = min(cached, total)
    usage = Usage(
        role="r", calls=1, input_tokens=total, cached_input_tokens=cached, output_tokens=output
    )
    cost = usage_cost(usage, PRICE, 1_000_000)
    assert cost >= 0
    grown = usage.model_copy(update={"output_tokens": output + more})
    assert usage_cost(grown, PRICE, 1_000_000) >= cost
    if cached < total:
        cheaper = usage.model_copy(update={"cached_input_tokens": cached + 1})
        assert usage_cost(cheaper, PRICE, 1_000_000) <= cost
