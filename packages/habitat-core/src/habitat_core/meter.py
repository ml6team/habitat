"""One meter from the gateway's usage records (design note 103). Pure.

Every model call control hands out names who pays and for what in one header, the meter tag
`<account>/<work>/<episode>`. agentgateway records it on the call's span; the collector
writes the model-call spans, payload-free and without sealed calls, to a usage stream; this
module reads that stream's records, folds them into totals per account, work unit, episode
and role, and reads the totals against the work still running, so the reading never counts
low. Admission compares a reading with every budget above the work.

Token classes stay apart: uncached input, cached input and output (thinking included, as
agentgateway counts it). Each record is priced at the model it names; a model without a
price leaves its tokens unpriced and adds no dollars, never zero dollars.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Final, Literal

from pydantic import AwareDatetime, Field, JsonValue

from .domain import Value
from .workspace import PricesManifest

TAG_PART: Final = re.compile(r"[A-Za-z0-9._:-]{1,128}")
NO_EPISODE: Final = "-"
SETTLE_S: Final = 15.0
DIGITS: Final = 9
EPSILON: Final = 1e-9

# Where a model call's span keeps each field after the usage pipeline's allow-list (note 088's
# names for agentgateway v1.5.0): the first name present wins. Input tokens include the cached
# ones and output tokens the thinking ones, as OpenAI's usage counts them.
METER_ATTRIBUTE: Final = "habitat.meter"
ROLE_ATTRIBUTE: Final = "habitat.role"
SPAN_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "input_tokens": ("gen_ai.usage.input_tokens",),
    "cached_input_tokens": ("gen_ai.usage.cache_read.input_tokens",),
    "output_tokens": ("gen_ai.usage.output_tokens",),
    "reasoning_tokens": ("gen_ai.usage.reasoning_tokens",),
    "status": ("http.status", "http.response.status_code"),
    "request_model": ("gen_ai.request.model",),
    "response_model": ("gen_ai.response.model",),
}

Family = Literal["agent", "customer", "reflection", "designer", "judges", "people", "other"]
FAMILIES: Final[tuple[tuple[str, Family], ...]] = (
    ("agent.", "agent"),
    ("customer.", "customer"),
    ("reflect.", "reflection"),
    ("design.", "designer"),
    ("judge.", "judges"),
    ("person.", "people"),
)
Purpose = Literal["discovery", "evaluation", "measurement"]
# Design note 105: a comparison's held-out blocks and its sentinel are evaluation too.
EVALUATION_WORK: Final = frozenset({"baseline", "panel", "lab-panel", "held-out", "sentinel"})
MEASUREMENT_WORK: Final = frozenset({"measure"})


# --- Tags ---------------------------------------------------------------------------------


class MeterTag(Value):
    """Who pays (the account: a run, or the baseline condition being measured), what the spend
    bought (the work unit) and the episode it belongs to, if any."""

    account: str
    work: str
    episode: str | None = None


def meter_tag(account: str, work: str, episode: str | None = None) -> str:
    """The header's value; refuses a part the tag's grammar does not allow."""
    parts = (account, work, episode or NO_EPISODE)
    for part in parts:
        if TAG_PART.fullmatch(part) is None:
            raise ValueError(f"{part!r} cannot be part of a meter tag")
    return "/".join(parts)


def tag_part(text: str) -> str:
    """`text` made a valid part of a tag: every other character a hyphen, at most 128 long, so
    a run whose name the grammar does not allow still sends a tag."""
    found = re.sub(r"[^A-Za-z0-9._:-]", "-", text)[:128]
    return found or NO_EPISODE


def parse_tag(text: str | None) -> MeterTag | None:
    """B103.1: a well-formed tag, or none, which leaves the call unattributed."""
    if not text:
        return None
    parts = text.split("/")
    if len(parts) != 3 or any(TAG_PART.fullmatch(p) is None for p in parts):
        return None
    account, work, episode = parts
    return MeterTag(account=account, work=work, episode=None if episode == NO_EPISODE else episode)


def role_family(role: str) -> Family:
    for prefix, family in FAMILIES:
        if role.startswith(prefix):
            return family
    return "other"


def purpose_of(work: str) -> Purpose:
    """Discovery (rounds, reflection, the designer, searches), evaluation (the baseline and the
    panels), measurement (the sealed measurement): the split L1 budget-matches on."""
    if work in MEASUREMENT_WORK:
        return "measurement"
    if work in EVALUATION_WORK:
        return "evaluation"
    return "discovery"


# --- Records ------------------------------------------------------------------------------


class UsageRecord(Value):
    """One model call as the usage stream records it."""

    tag: MeterTag | None
    raw_tag: str | None = None
    role: str
    model: str | None = None
    status: int | None = 200
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    span: str | None = None

    @property
    def answered(self) -> bool:
        """The gateway answered the call: any status but a refusal's."""
        return self.status is None or self.status < 400


def _value(found: object) -> JsonValue:
    """An OTLP attribute value: the one field its JSON encoding sets."""
    if not isinstance(found, dict):
        return None
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in found:
            return found[key]  # type: ignore[no-any-return]
    return None


def _field(attributes: Mapping[str, JsonValue], name: str) -> JsonValue:
    return next((attributes[k] for k in SPAN_FIELDS[name] if k in attributes), None)


def _int(found: JsonValue) -> int:
    try:
        return int(found) if found is not None else 0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _time(nanos: object) -> datetime | None:
    try:
        value = int(nanos)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None
    from datetime import UTC

    return datetime.fromtimestamp(value / 1e9, tz=UTC)


def usage_records(document: Mapping[str, JsonValue]) -> tuple[UsageRecord, ...]:
    """The usage records of one line of the stream: an OTLP JSON export of spans."""
    found: list[UsageRecord] = []
    for resource in _list(document.get("resourceSpans")):
        for scope in _list(_dict(resource).get("scopeSpans")):
            for span in _list(_dict(scope).get("spans")):
                body = _dict(span)
                attributes = {
                    str(_dict(a).get("key")): _value(_dict(a).get("value"))
                    for a in _list(body.get("attributes"))
                }
                raw = attributes.get(METER_ATTRIBUTE)
                tag_text = str(raw) if raw else None
                role = str(attributes.get(ROLE_ATTRIBUTE) or "")
                model = _field(attributes, "request_model") or _field(attributes, "response_model")
                status = _field(attributes, "status")
                input_tokens = _int(_field(attributes, "input_tokens"))
                cached = min(_int(_field(attributes, "cached_input_tokens")), input_tokens)
                found.append(
                    UsageRecord(
                        tag=parse_tag(tag_text),
                        raw_tag=tag_text,
                        role=role,
                        model=str(model) if model else None,
                        status=_int(status) if status is not None else None,
                        start=_time(body.get("startTimeUnixNano")),
                        end=_time(body.get("endTimeUnixNano")),
                        input_tokens=input_tokens,
                        cached_input_tokens=cached,
                        output_tokens=_int(_field(attributes, "output_tokens")),
                        reasoning_tokens=_int(_field(attributes, "reasoning_tokens")),
                        span=str(body["spanId"]) if body.get("spanId") else None,
                    )
                )
    return tuple(found)


def _list(found: object) -> list[object]:
    return list(found) if isinstance(found, list) else []  # pyright: ignore[reportUnknownArgumentType]


def _dict(found: object) -> dict[str, JsonValue]:
    return found if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownVariableType]


# --- The fold -----------------------------------------------------------------------------


class Totals(Value):
    """Calls and tokens by class, and their price. `usd` is none when no token was priced;
    `unpriced_tokens` counts the tokens of models without a price."""

    calls: int = 0
    refused: int = 0
    uncached_input: int = 0
    cached_input: int = 0
    output: int = 0
    reasoning: int = 0
    usd: float | None = None
    unpriced_tokens: int = 0

    def plus(self, other: "Totals") -> "Totals":
        usd = (
            None
            if self.usd is None and other.usd is None
            else round((self.usd or 0.0) + (other.usd or 0.0), DIGITS)
        )
        return Totals(
            calls=self.calls + other.calls,
            refused=self.refused + other.refused,
            uncached_input=self.uncached_input + other.uncached_input,
            cached_input=self.cached_input + other.cached_input,
            output=self.output + other.output,
            reasoning=self.reasoning + other.reasoning,
            usd=usd,
            unpriced_tokens=self.unpriced_tokens + other.unpriced_tokens,
        )


class MeterRow(Value):
    """Every call of one account, work unit, episode, role and model, summed."""

    account: str
    work: str
    episode: str | None
    role: str
    model: str | None
    totals: Totals
    # The calls the gateway answered (status below 400), which coverage counts.
    answered: int = 0


class Metered(Value):
    """The fold of a set of records: rows sorted by their key, and the unattributed calls."""

    rows: tuple[MeterRow, ...] = ()
    unattributed: Totals = Field(default_factory=Totals)
    # B103.1: the roles of untagged calls the gateway answered; one during a budgeted run is a
    # defect.
    untagged_answered: tuple[str, ...] = ()

    def accounts(self) -> tuple[str, ...]:
        return tuple(sorted({r.account for r in self.rows}))

    def select(
        self,
        account: str | None = None,
        work: str | None = None,
        episode: str | None = None,
    ) -> tuple[MeterRow, ...]:
        return tuple(
            r
            for r in self.rows
            if (account is None or r.account == account)
            and (work is None or r.work == work)
            and (episode is None or r.episode == episode)
        )

    def total(self, rows: Iterable[MeterRow]) -> Totals:
        found = Totals()
        for row in rows:
            found = found.plus(row.totals)
        return found

    def account(self, account: str) -> Totals:
        return self.total(self.select(account=account))

    def by_family(self, account: str) -> dict[Family, Totals]:
        found: dict[Family, Totals] = {}
        for row in self.select(account=account):
            family = role_family(row.role)
            found[family] = found.get(family, Totals()).plus(row.totals)
        return dict(sorted(found.items()))

    def by_purpose(self, account: str) -> dict[Purpose, Totals]:
        found: dict[Purpose, Totals] = {}
        for row in self.select(account=account):
            purpose = purpose_of(row.work)
            found[purpose] = found.get(purpose, Totals()).plus(row.totals)
        return dict(sorted(found.items()))

    def answered_by_family(self, account: str, episode: str) -> dict[Family, int]:
        found: dict[Family, int] = {}
        for row in self.select(account=account, episode=episode):
            family = role_family(row.role)
            found[family] = found.get(family, 0) + row.answered
        return found


def record_price(
    prices: PricesManifest | None,
    model: str | None,
    uncached: int,
    cached: int,
    output: int,
) -> float | None:
    """Tokens of each class at the price of the model a record names (or the model it is
    priced as, note 071); none without a price, never zero."""
    if prices is None or model is None:
        return None
    priced = prices.priced_as.get(model, model)
    price = prices.models.get(priced)
    if price is None:
        return None
    usd = uncached * price.input + cached * price.cached_input + output * price.output
    return round(usd / prices.per_tokens, DIGITS)


def fold(records: Iterable[UsageRecord], prices: PricesManifest | None) -> Metered:
    """B103.1 and B103.7: totals per account, work, episode, role and model, from integer
    token sums priced once per row, so the same records in any order, or read twice, fold to
    the same totals."""
    sums: dict[tuple[str, str, str | None, str, str | None], list[int]] = {}
    loose = [0, 0, 0, 0, 0, 0]
    untagged: set[str] = set()
    seen: set[str] = set()
    for record in records:
        # A span read twice (the stream re-read from an older offset) counts once.
        if record.span is not None:
            if record.span in seen:
                continue
            seen.add(record.span)
        cached = min(record.cached_input_tokens, record.input_tokens)
        counts = [
            1,
            0 if record.answered else 1,
            record.input_tokens - cached,
            cached,
            record.output_tokens,
            record.reasoning_tokens,
        ]
        if record.tag is None:
            loose = [a + b for a, b in zip(loose, counts, strict=True)]
            if record.answered:
                untagged.add(record.role)
            continue
        row = (record.tag.account, record.tag.work, record.tag.episode, record.role, record.model)
        found = sums.setdefault(row, [0, 0, 0, 0, 0, 0, 0])
        for index, value in enumerate(counts):
            found[index] += value
        found[6] += 1 if record.answered else 0
    rows = tuple(
        _row(key, counts, prices) for key, counts in sorted(sums.items(), key=lambda kv: str(kv[0]))
    )
    calls, refused, uncached, cached, output, reasoning = loose
    return Metered(
        rows=rows,
        unattributed=Totals(
            calls=calls,
            refused=refused,
            uncached_input=uncached,
            cached_input=cached,
            output=output,
            reasoning=reasoning,
        ),
        untagged_answered=tuple(sorted(untagged)),
    )


def _row(
    key: tuple[str, str, str | None, str, str | None],
    counts: list[int],
    prices: PricesManifest | None,
) -> MeterRow:
    account, work, episode, role, model = key
    calls, refused, uncached, cached, output, reasoning, answered = counts
    usd = record_price(prices, model, uncached, cached, output)
    return MeterRow(
        account=account,
        work=work,
        episode=episode,
        role=role,
        model=model,
        answered=answered,
        totals=Totals(
            calls=calls,
            refused=refused,
            uncached_input=uncached,
            cached_input=cached,
            output=output,
            reasoning=reasoning,
            usd=usd,
            unpriced_tokens=0 if usd is not None else uncached + cached + output,
        ),
    )


# --- The reading --------------------------------------------------------------------------

WorkState = Literal["running", "finished", "failed"]


class Work(Value):
    """Work the meter reads beside its records: an admitted episode still running, a
    finished one with its archive's usage and successful calls per family (the archive is the
    witness, B103.6), a failed one with no archive, or a learner's own count of a round's
    reflection (episode none)."""

    account: str
    work: str
    episode: str | None = None
    state: WorkState
    ended: AwareDatetime | None = None
    estimate_usd: float = Field(default=0.0, ge=0)
    archive_usd: float | None = Field(default=None, ge=0)
    archive_calls: dict[str, int] = Field(default_factory=dict[str, int])
    learner_usd: float | None = Field(default=None, ge=0)


class Reading(Value):
    """What the meter reads: dollars per episode and per work unit without an episode, never
    lower than what may still be arriving; the episodes whose records stay short of their
    archives past the settle time; the untagged calls the gateway answered."""

    episodes: dict[str, float] = Field(default_factory=dict[str, float])
    works: dict[str, float] = Field(default_factory=dict[str, float])
    incomplete: tuple[str, ...] = ()
    untagged: tuple[str, ...] = ()

    @property
    def total_usd(self) -> float:
        return round(sum(self.episodes.values()) + sum(self.works.values()), DIGITS)

    def episode_usd(self, episode: str) -> float:
        return self.episodes.get(episode, 0.0)


def covered(answered: Mapping[Family, int], archive: Mapping[str, int]) -> bool:
    """Records cover an episode when they hold at least as many answered calls of each role
    family as its archive."""
    return all(answered.get(family, 0) >= n for family, n in archive.items())  # type: ignore[call-overload]


def reading(
    metered: Metered,
    works: Sequence[Work] = (),
    *,
    now: datetime,
    settle: float = SETTLE_S,
) -> Reading:
    """B103.6 and B103.10: every record counted once; running work at least its estimate; a
    finished episode at least its archive's usage until its records cover it; a failed
    episode at least its estimate until the settle time has passed; a learner's own count of
    its reflection beside its records."""
    window = timedelta(seconds=settle)
    episodes: dict[str, float] = {}
    work_usd: dict[str, float] = {}
    incomplete: list[str] = []
    for row in metered.rows:
        usd = row.totals.usd or 0.0
        if row.episode is not None:
            episodes[row.episode] = round(episodes.get(row.episode, 0.0) + usd, DIGITS)
        else:
            unit = f"{row.account}/{row.work}"
            work_usd[unit] = round(work_usd.get(unit, 0.0) + usd, DIGITS)
    for item in works:
        if item.episode is None:
            unit = f"{item.account}/{item.work}"
            work_usd[unit] = max(work_usd.get(unit, 0.0), item.learner_usd or 0.0)
            continue
        recorded = episodes.get(item.episode, 0.0)
        settled = item.ended is not None and now - item.ended >= window
        match item.state:
            case "running":
                episodes[item.episode] = max(recorded, item.estimate_usd)
            case "failed":
                episodes[item.episode] = recorded if settled else max(recorded, item.estimate_usd)
            case "finished":
                answered = metered.answered_by_family(item.account, item.episode)
                if covered(answered, item.archive_calls):
                    episodes[item.episode] = recorded
                    continue
                episodes[item.episode] = max(recorded, item.archive_usd or 0.0)
                if settled:
                    incomplete.append(item.episode)
    return Reading(
        episodes=episodes,
        works=work_usd,
        incomplete=tuple(incomplete),
        untagged=metered.untagged_answered,
    )


# --- Budgets and admission ----------------------------------------------------------------

# Design note 105: a comparison's layer, and its evaluation, have budgets of their own inside
# the run's.
ScopeName = Literal["baseline", "run", "experiment", "layer", "evaluation"]
# `gateway_budget`: a call of the run met a key past its gateway budget (note 103 §6), which
# the shell learns from outside the stream.
RefusalCause = Literal["meter", "meter_incomplete", "defect", "gateway_budget"]


class BudgetScope(Value):
    """One budget above a piece of work (note 103 §8): a baseline condition's, a run's or an
    experiment's, with what its accounts spent, its headroom and its reserve."""

    name: ScopeName
    cap: float = Field(ge=0)
    spent: float = Field(ge=0)
    headroom: float = Field(default=0.0, ge=0)
    reserve: float = Field(default=0.0, ge=0)


class Admission(Value):
    admitted: bool
    scope: ScopeName | None = None
    cause: RefusalCause | None = None
    text: str = ""


def admit(read: Reading, estimate: float, scopes: Sequence[BudgetScope]) -> Admission:
    """B103.4, B103.6 and B103.12: work starts only when every budget above it holds the
    spend, the work's estimate and the budget's reserve with its headroom; never while the
    stream is losing records, and never after an untagged call the gateway answered."""
    if read.incomplete:
        return Admission(
            admitted=False,
            cause="meter_incomplete",
            text="the usage stream is short of finished episodes' archives: "
            + ", ".join(read.incomplete),
        )
    if read.untagged:
        return Admission(
            admitted=False,
            cause="defect",
            text="an untagged model call was answered during the run (role "
            + ", ".join(read.untagged)
            + "): the run's spend can no longer be trusted",
        )
    for scope in scopes:
        needed = (scope.spent + estimate + scope.reserve) * (1 + scope.headroom)
        if needed > scope.cap + EPSILON:
            return Admission(
                admitted=False,
                scope=scope.name,
                cause="meter",
                text=f"the {scope.name}'s budget of {scope.cap:.2f} cannot hold "
                f"{scope.spent:.2f} spent, {estimate:.2f} more and {scope.reserve:.2f} reserved",
            )
    return Admission(admitted=True)


class ExperimentAdmission(Value):
    """B103.12: what an experiment counts before its next run starts."""

    spent: float
    remaining: float
    reserved: float
    admitted: bool


def experiment_admission(
    *, spent: float, run_cap: float, run_spent: float, cap: float, reserve_share: float
) -> ExperimentAdmission:
    """Every run's metered spend, the next run's remaining cap (its cap less what it already
    spent, for a resumed run) and the experiment's reserve must fit the experiment's cap."""
    remaining = max(0.0, run_cap - run_spent)
    reserved = round(cap * reserve_share, DIGITS)
    return ExperimentAdmission(
        spent=round(spent, DIGITS),
        remaining=round(remaining, DIGITS),
        reserved=reserved,
        admitted=spent + remaining + reserved <= cap + EPSILON,
    )


def experiment_spend(metered: Metered, accounts: Iterable[str]) -> float:
    """B103.15: an experiment's spend is its runs' accounts' and nothing else: a baseline
    condition's account belongs to no experiment."""
    return round(sum(metered.account(a).usd or 0.0 for a in set(accounts)), DIGITS)
