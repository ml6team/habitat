# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""The `commerce` domain: journeys across companies (design notes 111, 126 and 127).

Its catalogue is the workspace's journeys (`habitat.yaml`, the τ pack's `journeys` option)
over note 117's one-customer set: each journey is the companies a customer's agent visits in
turn, each visit a τ task served by that company's own department. Design note 143 §2 lays
the scenarios out as fixed journeys (`layouts`: each scenario's task per company, under a
layout's name); a drawn `templates` section still draws journeys by seed. No session opens on
`commerce` itself; control plays a journey visit by visit (note 127). Journeys are built on
first use and kept.
"""

import re
import threading
from collections.abc import Mapping
from typing import Final, Literal, cast

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import (
    EnvState,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from habitat_core.journeys import Journey, JourneyStep, build_journey
from habitat_core.triage import INFORM
from pydantic import JsonValue
from tau2.data_model.tasks import Task

from habitat_pack_tau import journeys
from habitat_pack_tau.pack import PACK, TauEnvironment
from habitat_pack_tau.principal_set import shared_principal
from habitat_pack_tau.processes import DEFINING, process_of
from habitat_pack_tau.suite import TauSuite

DOMAIN: Final = "commerce"
# A bank's discoverable tool carries a numeric suffix (`file_credit_card_transaction_dispute_4829`).
SUFFIX: Final = re.compile(r"_\d+$")
NO_SESSION: Final = "a journey is played visit by visit at its companies, not on commerce"


def journey_option(options: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    found = options.get("journeys")
    if not isinstance(found, Mapping):
        raise ValueError("the commerce domain needs the τ pack's `journeys` option (note 111)")
    return cast(Mapping[str, JsonValue], found)


class CommerceEnvironment:
    """The journeys of the commerce-demo environment: a catalogue and each journey's visits.
    Its pack methods exist for the env's department checks; no session opens on it."""

    name: str = PACK
    domain: str = DOMAIN
    mode: Literal["twin", "shadow"] = "twin"

    def __init__(
        self, options: Mapping[str, JsonValue], companies: Mapping[str, TauEnvironment]
    ) -> None:
        draw = journey_option(options)
        self.seed = int(cast(int, draw.get("seed") or 0))
        found = cast(Mapping[str, Mapping[str, JsonValue]], draw.get("templates") or {})
        unknown = sorted(set(found) - set(journeys.TEMPLATES))
        if unknown:
            raise ValueError(f"unknown journey templates {', '.join(unknown)}")
        self.draws: dict[str, tuple[Mapping[str, tuple[str, ...]], int | None]] = {}
        for name, spec in found.items():
            steps = cast(Mapping[str, list[str]], spec.get("steps") or {})
            size = spec.get("size")
            self.draws[name] = (
                {
                    c: tuple(str(t) for t in steps.get(c, ()))
                    for c in journeys.TEMPLATES[name].companies
                },
                int(cast(int, size)) if size is not None else None,
            )
        # Design note 143 §2: each layout's scenarios, each a visit's base task per company.
        laid = cast(Mapping[str, Mapping[str, Mapping[str, str]]], draw.get("layouts") or {})
        self.layouts: dict[str, dict[str, dict[str, str]]] = {}
        for layout, scenarios in laid.items():
            unknown = sorted(set(scenarios) - set(journeys.TEMPLATES))
            if unknown:
                raise ValueError(f"layout {layout!r} names unknown scenarios {', '.join(unknown)}")
            self.layouts[layout] = {
                name: {str(c): str(task) for c, task in visits.items()}
                for name, visits in scenarios.items()
            }
        self._companies = companies
        self._lock = threading.RLock()
        self._built: dict[str, Journey] | None = None
        self._laid: dict[str, tuple[Journey, ...]] = {}
        self.refused: dict[str, tuple[str, ...]] = {}

    # -- journeys ---------------------------------------------------------------------------

    def kinds(self, company: str) -> dict[str, str]:
        """Each tool's kind at a company, the bank's discoverable tools among them."""
        pack = self._companies[company]
        found = {t.name: t.kind for t in pack.tools(pack.catalogue()[0].id)}
        found.update(pack.discoverable_kinds())
        return found

    def _gold(self, company: str, task: Task) -> tuple[journeys.GoldCall, ...]:
        kinds = self.kinds(company)
        return tuple(
            journeys.normalise(c.name, c.arguments, kinds)
            for c in TauSuite(self._companies[company]).gold(task.id)
            if c.side != "customer"
        )

    def _eligible(
        self, template: journeys.Template, company: str, candidates: tuple[str, ...]
    ) -> tuple[str, ...]:
        """The draw's candidates that transform and fit the scenario, as principal task ids."""
        pack = self._companies[company]
        found: list[str] = []
        for base in candidates:
            task = pack.principal_of(base)
            if task is None:
                self.refused[f"{template.name}/{company}/{base}"] = ("not in the principal set",)
                continue
            why = journeys.ineligible(company, self._gold(company, task), template, task.id)
            if why is not None:
                self.refused[f"{template.name}/{company}/{base}"] = (why,)
                continue
            found.append(task.id)
        return tuple(found)

    def processes(self, company: str, task: Task) -> tuple[str, ...]:
        """B143.8: the processes a visit exercises at its company: answering (every visit
        verifies the customer and looks things up), then each consequential gold write's
        defining process, in gold order (telecom's stage for its device fixes)."""
        if company == "telecom":
            gold = TauSuite(self._companies[company]).gold(task.id)
            return (INFORM, process_of(company, tuple(c for c in gold if c.side != "customer")))
        defining = DEFINING.get(company, {})
        found = [
            defining.get(SUFFIX.sub("", c.name), SUFFIX.sub("", c.name))
            for c in self._gold(company, task)
            if c.write
        ]
        return tuple(dict.fromkeys((INFORM, *found)))

    def _laid_out(self, layout: str, principal: str) -> tuple[Journey, ...]:
        """B143.8: a layout's journeys, one per scenario in the scenarios' order; a visit whose
        task is not in the one-customer set, or whose gold does not fit its scenario, refuses
        the layout naming it."""
        found: list[Journey] = []
        for name, template in journeys.TEMPLATES.items():
            visits = self.layouts[layout].get(name)
            if visits is None:
                continue
            missing = [c for c in template.companies if c not in visits]
            if missing or set(visits) - set(template.companies):
                raise ValueError(
                    f"layout {layout!r}, {name}: a visit per company of "
                    f"{', '.join(template.companies)} in that order"
                )
            steps: list[JourneyStep] = []
            for company in template.companies:
                base = visits[company]
                task = self._companies[company].principal_of(base)
                if task is None:
                    raise ValueError(
                        f"layout {layout!r}, {name}: {company} task {base!r} is not in the "
                        "one-customer set (note 117)"
                    )
                why = journeys.ineligible(company, self._gold(company, task), template, task.id)
                if why is not None:
                    raise ValueError(f"layout {layout!r}, {name}: {company} task {base!r}: {why}")
                steps.append(
                    JourneyStep(
                        company=company, task=task.id, processes=self.processes(company, task)
                    )
                )
            found.append(build_journey(name, steps, principal, self.seed, layout=layout))
        return tuple(found)

    def _build(self) -> dict[str, Journey]:
        principal = shared_principal().email
        built: dict[str, Journey] = {}
        for layout in self.layouts:
            self._laid[layout] = self._laid_out(layout, principal)
            for journey in self._laid[layout]:
                built.setdefault(journey.id, journey)
        for name, (candidates, size) in self.draws.items():
            template = journeys.TEMPLATES[name]
            eligible = {
                c: self._eligible(template, c, candidates.get(c, ())) for c in template.companies
            }
            for row in journeys.draw(self.seed, template, eligible, size):
                pairs = zip(template.companies, row, strict=True)
                steps = [JourneyStep(company=c, task=t) for c, t in pairs]
                journey = build_journey(template.name, steps, principal, self.seed)
                built[journey.id] = journey
        return built

    def _journeys(self) -> dict[str, Journey]:
        with self._lock:
            if self._built is None:
                self._built = self._build()
            return self._built

    def journey(self, task_id: str) -> Journey:
        found = self._journeys().get(task_id)
        if found is None:
            raise KeyError(f"commerce has no journey {task_id!r}")
        return found

    def layout(self, name: str) -> tuple[Journey, ...]:
        """Design note 143 §2: a layout's journeys, one per scenario, in the scenarios' order."""
        self._journeys()
        found = self._laid.get(name)
        if found is None:
            raise KeyError(f"commerce has no layout {name!r}")
        return found

    def companies(self) -> tuple[str, ...]:
        """The companies a journey may visit: every scenario's, in order."""
        names = (*self.draws, *(n for scenarios in self.layouts.values() for n in scenarios))
        return tuple(dict.fromkeys(c for n in names for c in journeys.TEMPLATES[n].companies))

    # -- the environment pack -----------------------------------------------------------------

    def catalogue(self) -> tuple[TaskInfo, ...]:
        # Note 126: the journeys are open tasks, never sealed (their steps never come from a
        # sealed task); Habitat draws their validation and evaluation splits.
        return tuple(TaskInfo(id=i, native_split="train") for i in self._journeys())

    def policy(self) -> str:
        return ""

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:  # noqa: ARG002
        return ()

    def reset(self, task_id: str, seed: int) -> EnvState:
        content = canonical_json({"journey": task_id})
        return EnvState(
            pack=PACK, task_id=task_id, seed=seed, content=content, digest=sha256_hex(content)
        )

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        return StepResult(
            state=state, result=ToolResult(call_id=call.id, content=NO_SESSION, error=True)
        )

    def snapshot(self, state: EnvState) -> Snapshot:
        return Snapshot(
            pack=PACK,
            task_id=state.task_id,
            seed=state.seed,
            content=state.content.encode("utf-8"),
            digest=state.digest,
        )

    def restore(self, snapshot: Snapshot) -> EnvState:
        content = snapshot.content.decode("utf-8")
        return EnvState(
            pack=PACK,
            task_id=snapshot.task_id,
            seed=snapshot.seed,
            content=content,
            digest=sha256_hex(content),
        )


class CommerceSuite:
    """The commerce domain's suite: a journey is graded visit by visit, each by its company's
    τ grader (note 127 §5), so `commerce` itself has no gold and no grader."""

    name: str = PACK
    domain: str = DOMAIN

    def __init__(self, pack: CommerceEnvironment) -> None:
        self._pack = pack

    def basis(self, task_id: str) -> tuple[str, ...]:  # noqa: ARG002
        return ("journey",)

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:  # noqa: ARG002
        return ()

    def graders(self) -> tuple[()]:
        return ()
