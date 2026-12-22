"""Adapter versions at a person's desk (design note 163 §8): what the page lists and the one
decision it takes. Proposals arrive as reports in the environment's `intake.reports`, written
by the `adapters` server under the `intake` role; control records each as `AdapterProposed`
in the environment's run `intake`, and a person holding the decisions token approves or
refuses it there (`AdapterApproved`, `AdapterRefused`, human only). The run is this
environment's own, so an approval in one environment does not count in another (B163.9)."""

import hmac
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from habitat_core.adapter_states import INTAKE_RUN, Decision, adapter_states, intake_started
from habitat_core.events import (
    Actor,
    AdapterApproved,
    AdapterProposed,
    AdapterRefused,
    AdapterRetired,
    RunStarted,
)
from pydantic import BaseModel, ConfigDict, Field

from habitat_control.ports import Runs
from habitat_control.shell.approvals import Refused

SYSTEM = Actor(kind="system", id="control")
ADAPTERS_PREFIX = "/api/adapters/"
Now = Callable[[], datetime]


class IntakeRows(Protocol):
    """The intake's rows control reads: its role selects, never writes, adapters and reports."""

    def environment(self) -> str: ...

    def adapters(self) -> Sequence[Mapping[str, Any]]: ...

    def reports(self) -> Sequence[Mapping[str, Any]]: ...


class AdapterVersion(BaseModel):
    """One adapter version as the page lists it, with its state in this environment."""

    model_config = ConfigDict(frozen=True)

    adapter: str
    version: int
    digest: str
    saved_at: datetime
    saved_by: str
    state: Literal["tried", "proposed", "approved", "refused", "retired"]
    decided_by: str | None = None
    reason: str | None = None
    report: dict[str, Any] | None = None  # the proposal's report, for the person to read
    report_digest: str | None = None
    source: str | None = None


class AdaptersView(BaseModel):
    model_config = ConfigDict(frozen=True)

    environment: str
    adapters: tuple[AdapterVersion, ...] = ()


class AdapterAnswer(BaseModel):
    """What the page sends: the person's reason."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class AdapterAnswered(BaseModel):
    model_config = ConfigDict(frozen=True)

    adapter: str
    version: int
    digest: str
    environment: str
    state: Literal["approved", "refused", "retired"]
    person: str
    seq: int


class AdapterDesk:
    """The page's adapters: listed for anyone who reads the page, decided by the token's
    holder, who is recorded."""

    def __init__(
        self,
        rows: IntakeRows,
        runs: Runs,
        token: str | None,
        person: Actor,
        now: Now = lambda: datetime.now(UTC),
    ) -> None:
        self._rows = rows
        self._runs = runs
        self._token = token
        self._person = person
        self._now = now

    def _proposed(self) -> Mapping[str, Decision]:
        """Every proposal's report recorded once as `AdapterProposed`, then the states. The run
        `intake` starts with the first proposal: listing or a refused decision writes nothing."""
        saved = {str(r["digest"]): r for r in self._rows.adapters()}
        reports = sorted(self._rows.reports(), key=lambda r: (r["made_at"], r["digest"]))
        environment = self._rows.environment()

        def due(log: Sequence[Any]) -> tuple[RunStarted | AdapterProposed, ...]:
            known = {e.payload.report for e in log if isinstance(e.payload, AdapterProposed)}
            found: list[RunStarted | AdapterProposed] = []
            for report in reports:
                adapter = saved.get(str(report["adapter"]))
                if adapter is None or str(report["digest"]) in known:
                    continue
                found.append(
                    AdapterProposed(
                        adapter=str(adapter["adapter"]), version=int(adapter["version"]),
                        digest=str(adapter["digest"]), report=str(report["digest"]),
                        source=cast(str | None, report.get("source")),
                        proposed_by=str(report["made_by"]),
                    )
                )  # fmt: skip
            if found and not log:
                found.insert(0, intake_started(environment))
            return tuple(found)

        if not reports and self._runs.log(INTAKE_RUN) is None:
            return {}
        store = self._runs.create(INTAKE_RUN)
        store.append_due(due, SYSTEM, self._now())
        return adapter_states(store.read())

    def view(self) -> AdaptersView:
        states = self._proposed()
        reports = {str(r["digest"]): r for r in self._rows.reports()}
        listed: list[AdapterVersion] = []
        for row in self._rows.adapters():
            digest = str(row["digest"])
            decision = states.get(digest)
            report = reports.get(decision.report) if decision and decision.report else None
            listed.append(
                AdapterVersion(
                    adapter=str(row["adapter"]), version=int(row["version"]), digest=digest,
                    saved_at=row["saved_at"], saved_by=str(row["saved_by"]),
                    state=decision.state if decision else "tried",
                    decided_by=decision.by if decision and decision.state != "proposed" else None,
                    reason=decision.reason or None if decision else None,
                    report=cast(dict[str, Any], report["report"]) if report else None,
                    report_digest=decision.report if decision else None,
                    source=cast(str | None, report.get("source")) if report else None,
                )
            )  # fmt: skip
        listed.sort(key=lambda v: (v.adapter, -v.version))
        return AdaptersView(environment=self._rows.environment(), adapters=tuple(listed))

    def answer(
        self,
        digest: str,
        body: AdapterAnswer,
        token: str | None,
        state: Literal["approved", "refused", "retired"],
    ) -> AdapterAnswered | Refused:
        if self._token is None or token is None or not hmac.compare_digest(token, self._token):
            return Refused(detail="deciding on an adapter needs the person's token", status=401)
        view = self.view()
        found = next((v for v in view.adapters if v.digest == digest), None)
        if found is None:
            return Refused(detail=f"no adapter version {digest} in this environment", status=404)
        allowed = {"approved": "proposed", "refused": "proposed", "retired": "approved"}[state]
        if found.state != allowed:
            return Refused(
                detail=f"{found.adapter}@{found.version} is {found.state}: only a {allowed} "
                f"version can be {state}",
                status=409,
            )
        kind = {"approved": AdapterApproved, "refused": AdapterRefused, "retired": AdapterRetired}
        event = kind[state](
            adapter=found.adapter, version=found.version, digest=digest,
            environment=view.environment, reason=body.reason,
        )  # fmt: skip
        added = self._runs.create(INTAKE_RUN).append(event, self._person, self._now())
        return AdapterAnswered(
            adapter=found.adapter, version=found.version, digest=digest,
            environment=view.environment, state=state, person=self._person.id, seq=added.seq,
        )  # fmt: skip


class PgIntakeRows:
    """The intake's rows on the environment's database, read with control's role."""

    def __init__(self, database: Any) -> None:
        self._database = database

    def _rows(self, sql: str) -> list[dict[str, Any]]:
        with self._database.transaction() as connection:
            cursor = connection.execute(sql)
            names = [c.name for c in cursor.description or ()]
            return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def environment(self) -> str:
        found = self._rows("SELECT environment FROM harness.scope LIMIT 1")
        return str(found[0]["environment"]) if found else ""

    def adapters(self) -> Sequence[Mapping[str, Any]]:
        return self._rows(
            "SELECT digest, adapter, version, saved_at, saved_by FROM intake.adapters "
            "ORDER BY adapter, version"
        )

    def reports(self) -> Sequence[Mapping[str, Any]]:
        return self._rows(
            "SELECT digest, adapter, source, report, made_at, made_by FROM intake.reports"
        )
