"""Step definitions for features/principal.feature (design note 117, part 1). The offline
scenarios run on a small retail fixture; the `tau` scenario on τ's own retail and airline
data, with the pinned clone."""

import copy
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_pack_tau.principal import (
    Principal,
    Refused,
    Transformed,
    collides,
    draw_principal,
    rename_db,
    transform_task,
)

scenarios("principal.feature")

SEED = 1
ADDRESS = {"address1": "12 Pine Street", "address2": "Apt 3", "city": "Philadelphia",
           "country": "USA", "state": "PA", "zip": "19122"}  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.db: dict[str, Any] = {}
        self.task: dict[str, Any] = {}
        self.first: Principal | None = None
        self.principal: Principal | None = None
        self.refused_draws = 0
        self.result: Transformed | Refused | None = None
        self.results: list[Transformed | Refused] = []
        self.renamed: dict[str, Any] = {}
        self.new_id = ""
        self.reports: list[Any] = []

    def chosen(self) -> Principal:
        found, refused = draw_principal(SEED, self.db["users"], first=self.first)
        self.refused_draws = refused
        return found


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def user(uid: str, first: str, last: str, address: dict[str, str]) -> dict[str, Any]:
    return {
        "user_id": uid, "name": {"first_name": first, "last_name": last},
        "address": dict(address), "email": f"{first.lower()}.{last.lower()}@example.com",
        "payment_methods": {"credit_card_9513926": {"source": "credit_card",
                            "id": "credit_card_9513926", "brand": "visa", "last_four": "1234"}},
        "orders": ["#W1"] if first == "Yusuf" else [],
    }  # fmt: skip


@given(
    parsers.parse(
        'a retail database where "{uid}" lives at zip "{zip_code}" with an order shipped to that '
        'address, and another user "{other}"'
    )
)
def database(ctx: Ctx, uid: str, zip_code: str, other: str) -> None:
    assert zip_code == ADDRESS["zip"]
    ctx.db = {
        "users": {
            uid: user(uid, "Yusuf", "Rossi", ADDRESS),
            other: user(other, "Mei", "Rossi", ADDRESS),
        },
        "orders": {"#W1": {"order_id": "#W1", "user_id": uid, "address": dict(ADDRESS),
                           "status": "delivered"}},
        "products": {},
    }  # fmt: skip


@given(
    parsers.parse(
        'a retail task whose gold finds "{first}" "{last}" at "{zip_code}" and exchanges items '
        'paid with "{payment}", saying "{known}"'
    )
)
def retail_task(ctx: Ctx, first: str, last: str, zip_code: str, payment: str, known: str) -> None:
    ctx.task = {
        "id": "0",
        "user_scenario": {"instructions": {
            "domain": "retail", "task_instructions": "You are detail-oriented.",
            "reason_for_call": "You want to exchange two items of order #W1.",
            "known_info": known, "unknown_info": "You do not remember your email address.",
        }},
        "evaluation_criteria": {"actions": [
            {"action_id": "0_0", "name": "find_user_id_by_name_zip",
             "arguments": {"first_name": first, "last_name": last, "zip": zip_code}},
            {"action_id": "0_1", "name": "exchange_delivered_order_items",
             "arguments": {"order_id": "#W1", "item_ids": ["1"], "new_item_ids": ["2"],
                           "payment_method_id": payment}},
        ], "nl_assertions": None, "communicate_info": []},
    }  # fmt: skip


# --- B117.1 ----------------------------------------------------------------------------------


@given(parsers.parse('the principal draws "{first} {last}" at zip "{zip_code}" first'))
def forced(ctx: Ctx, first: str, last: str, zip_code: str) -> None:
    ctx.first = Principal(
        first_name=first, last_name=last, email="someone.new@example.com",
        address={**ADDRESS, "zip": zip_code},
    )  # fmt: skip


@when("the principal is drawn for the database")
def drawn(ctx: Ctx) -> None:
    ctx.principal = ctx.chosen()


@then("the first draw is refused and the principal is unique by name and zip, and by email")
def unique(ctx: Ctx) -> None:
    assert ctx.first is not None
    assert collides(ctx.first, ctx.db["users"])
    assert ctx.refused_draws >= 1
    assert ctx.principal is not None
    assert not collides(ctx.principal, ctx.db["users"])
    renamed, new_id = rename_db(ctx.db, "yusuf_rossi_9620", ctx.principal)
    others = {k: v for k, v in renamed["users"].items() if k != new_id}
    assert not collides(ctx.principal, others)


# --- B117.2 ----------------------------------------------------------------------------------


@given(parsers.parse('the task\'s reason for call also says "{text}"'))
def extra_text(ctx: Ctx, text: str) -> None:
    ctx.task["user_scenario"]["instructions"]["reason_for_call"] += f" {text}."


@given("the task's gold looks up no user")
def no_lookup(ctx: Ctx) -> None:
    ctx.task["evaluation_criteria"]["actions"] = [
        {"action_id": "0_0", "name": "get_product_details", "arguments": {"product_id": "9"}}
    ]
    ctx.task["user_scenario"]["instructions"]["known_info"] = "You are a customer."


@when("the task is transformed")
def transformed(ctx: Ctx) -> None:
    ctx.result = transform_task("retail", ctx.db, ctx.task, ctx.chosen(), SEED)


@then(parsers.parse('it is refused listing "{name}"'))
def refused_listing(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.result, Refused), ctx.result
    assert any(name in reason for reason in ctx.result.reasons), ctx.result.reasons


@then("nothing is served")
def nothing_served(ctx: Ctx) -> None:
    assert not isinstance(ctx.result, Transformed)


@then("it is refused saying it has no acting user")
def no_actor(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Refused), ctx.result
    assert any("acting user" in reason for reason in ctx.result.reasons)


# --- B117.3, B117.4 ----------------------------------------------------------------------------


@when("the database is renamed to the principal")
def renamed(ctx: Ctx) -> None:
    ctx.principal = ctx.chosen()
    ctx.renamed, ctx.new_id = rename_db(ctx.db, "yusuf_rossi_9620", ctx.principal)


@then("the user's record is under the principal's id with the principal's name, email and address")
def record(ctx: Ctx) -> None:
    assert ctx.principal is not None
    users = ctx.renamed["users"]
    assert "yusuf_rossi_9620" not in users
    found = users[ctx.new_id]
    assert ctx.new_id.endswith("_9620")
    assert found["user_id"] == ctx.new_id
    assert found["name"] == {
        "first_name": ctx.principal.first_name,
        "last_name": ctx.principal.last_name,
    }
    assert found["email"] == ctx.principal.email
    assert found["address"] == dict(ctx.principal.address)
    assert found["payment_methods"] == ctx.db["users"]["yusuf_rossi_9620"]["payment_methods"]


@then("the order names the principal's id and carries the principal's address")
def order(ctx: Ctx) -> None:
    assert ctx.principal is not None
    found = ctx.renamed["orders"]["#W1"]
    assert found["user_id"] == ctx.new_id
    assert found["address"] == dict(ctx.principal.address)


@then(parsers.parse('"{other}" is unchanged'))
def other_unchanged(ctx: Ctx, other: str) -> None:
    assert ctx.renamed["users"][other] == ctx.db["users"][other]


@then("the gold's lookup names the principal and the payment method id is unchanged")
def gold(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Transformed), ctx.result
    principal = ctx.chosen()
    lookup, exchange = ctx.result.task["evaluation_criteria"]["actions"]
    assert lookup["arguments"] == {
        "first_name": principal.first_name, "last_name": principal.last_name,
        "zip": principal.address["zip"],
    }  # fmt: skip
    assert exchange["arguments"]["payment_method_id"] == "credit_card_9513926"


@then("the known info names the principal and nothing else in the texts changed")
def texts(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Transformed)
    principal = ctx.chosen()
    before = ctx.task["user_scenario"]["instructions"]
    after = ctx.result.task["user_scenario"]["instructions"]
    assert after["known_info"] == (
        f"You are {principal.full_name} in zip code {principal.address['zip']}."
    )
    for field in ("task_instructions", "reason_for_call", "unknown_info"):
        assert after[field] == before[field]


# --- B117.7 ----------------------------------------------------------------------------------


@given(parsers.parse('the task\'s known info says "{text}"'))
def known_info(ctx: Ctx, text: str) -> None:
    ctx.task["user_scenario"]["instructions"]["known_info"] = text


@then("the known info names the principal's city, state and zip and never 19122 or Philadelphia")
def city_and_zip(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Transformed), ctx.result
    principal = ctx.chosen()
    known = ctx.result.task["user_scenario"]["instructions"]["known_info"]
    where = principal.address
    assert f"{where['city']}, {where['state']}, {where['zip']}." in known
    assert f"Your zip code is {where['zip']}." in known
    assert "19122" not in known
    assert "Philadelphia" not in known


# --- B117.6 ----------------------------------------------------------------------------------


@when("the task is transformed twice")
def twice(ctx: Ctx) -> None:
    base = copy.deepcopy(ctx.task)
    ctx.results = [transform_task("retail", ctx.db, ctx.task, ctx.chosen(), SEED) for _ in range(2)]
    assert ctx.task == base


@then("the two results are equal and the task id ends with the spec's digest")
def equal(ctx: Ctx) -> None:
    first, second = ctx.results
    assert isinstance(first, Transformed)
    assert first == second
    assert first.task["id"].startswith("0~p")
    assert len(first.task["id"]) == len("0~p") + 8


@then("the base task is unchanged")
def base_unchanged(ctx: Ctx) -> None:
    assert ctx.task["id"] == "0"
    assert ctx.task["evaluation_criteria"]["actions"][0]["arguments"]["first_name"] == "Yusuf"


# --- B117.5 (tau) ------------------------------------------------------------------------------


@when("each base task of retail and airline is transformed with one principal")
def each_task(ctx: Ctx) -> None:
    from habitat_pack_tau.principal_replay import check_domain, raw_db

    for domain in ("retail", "airline"):
        principal, _ = draw_principal(SEED, raw_db(domain)["users"])
        ctx.reports.append(check_domain(domain, principal, SEED))


@then("every transformable task's gold replays without an error and commutes with the renaming")
def replays(ctx: Ctx) -> None:
    for report in ctx.reports:
        assert report.checked
        assert all(not c.errors and c.commutes for c in report.checked)
        assert report.transformable + len(report.refused) == report.tasks


@then("the transformable share of each domain is reported")
def shares(ctx: Ctx) -> None:
    for report in ctx.reports:
        share = report.transformable / report.tasks
        print(f"{report.domain}: {report.transformable}/{report.tasks} ({share:.0%})")
        assert share >= 0.85, (report.domain, share)


# --- B111.9 (tau): the principal set, served (design note 111 §5) -----------------------------


@given("the τ pack for retail and the principal set drawn against retail's and airline's users")
def served_pack(ctx: Ctx) -> None:
    from habitat_pack_tau.pack import TauEnvironment

    ctx.reports = [TauEnvironment("retail")]


@when("a principal task is reset and its gold is stepped through the pack")
def served_reset(ctx: Ctx) -> None:
    from habitat_pack_tau.suite import TauSuite

    pack = ctx.reports[0]
    assert "principal" in pack.task_sets()
    found = [i for i, _ in pack.pool("principal")]
    assert found, "the principal set is empty"
    ctx.new_id = found[0]
    gold = TauSuite(pack).gold(ctx.new_id)
    state = pack.reset(ctx.new_id, 0)
    ctx.renamed = {"start": state}
    for call in gold:
        state = pack.step(state, call).state
    ctx.renamed["end"] = state
    ctx.renamed["fold"] = pack.fold(ctx.new_id, 0, gold)


@then("its start state holds the principal and not the acting user")
def served_holds(ctx: Ctx) -> None:
    from habitat_pack_tau.principal_set import shared_principal

    pack = ctx.reports[0]
    principal = shared_principal()
    content = ctx.renamed["start"].content
    assert principal.email in content
    base = pack.task(ctx.new_id.split("~p")[0])
    base_content = pack.reset(base.id, 0).content
    assert principal.email not in base_content


@then("the folded digest equals the stepped digest, and gold reaches the replayed gold state")
def served_digests(ctx: Ctx) -> None:
    assert ctx.renamed["fold"] == ctx.renamed["end"].digest
    assert ctx.renamed["end"].digest != ctx.renamed["start"].digest


@then("the base task of the same id is unchanged and has no principal")
def served_base(ctx: Ctx) -> None:
    pack = ctx.reports[0]
    base_id = ctx.new_id.split("~p")[0]
    assert pack.task(base_id).id == base_id
    assert base_id in {t.id for t in pack.catalogue()}
    assert ctx.new_id not in {t.id for t in pack.catalogue()}
