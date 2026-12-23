"""The organisation map (design note 110; ADR organisation). Pure.

One typed document for the workspace: objectives and invariants, and per unit (a department,
or a company) its roles, steps, controls and capacity. People own objectives, invariants,
controls and capacity; the optimiser may propose roles and steps, through the strict gate
(`organisation_change_problems`). Four invariants are mandatory and checked before any
simulation; they are never searched over. A workspace without the document runs on its seed,
today's single-agent desks.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Annotated, Final, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .problems import Problem, Problems
from .workspace import AgentManifest, OrgManifest

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
Invariant = Literal[
    "maker_is_not_checker",
    "human_path_on_every_case",
    "ai_disclosure",
    "checker_evidence_from_record",
]
MANDATORY: Final[tuple[Invariant, ...]] = (
    "maker_is_not_checker",
    "human_path_on_every_case",
    "ai_disclosure",
    "checker_evidence_from_record",
)
# A step's condition: one comparison of a case field with a number or a role's limit.
WHEN: Final = re.compile(
    r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)* (>|>=|<|<=|==) "
    r"(-?\d+(\.\d+)?|limits\.[a-z_][a-z0-9_]*)$"
)
DISCLOSURE: Final = "You are talking to an AI agent; a person can take over at any time."
# Plan decision 11's stated starting assumption for people's capacity (note 112 measures it).
ASSUMED_PEOPLE: Final = 2
ASSUMED_MINUTES: Final = 8.0
ASSUMED_CALENDAR: Final = "office_hours"
PEOPLE_ONLY: Final = ("objectives", "invariants")
UNIT_PEOPLE_ONLY: Final = ("controls", "capacity")


class Objectives(Value):
    """People's: what the organisation is for. Only the disclosure is read so far."""

    disclosure: str = ""


class Role(Value):
    """A job: an agent role (charter, the agents who fill it, tools, limits) or a person
    role (`person: true`)."""

    person: bool = False
    charter: str = ""
    agents: tuple[str, ...] = ()
    tools: Literal["all"] | tuple[str, ...] = "all"
    limits: dict[str, float] = Field(default_factory=dict[str, float])

    @model_validator(mode="after")
    def _kind(self) -> Self:
        if self.person and (self.agents or self.limits or self.tools != "all"):
            raise ValueError("a person role holds no agents, tools or limits")
        if not self.person and not self.charter.strip():
            raise ValueError("an agent role states its charter")
        return self


class Step(Value):
    """A step of a unit's process: its role, the step it follows, its condition, and the
    reads the runtime makes before it (its packet)."""

    id: Name
    role: str
    after: str | None = None
    when: str | None = None
    packet: tuple[str, ...] = ()


class Control(Value):
    """Which actions, above which amount, need which role."""

    actions: tuple[str, ...] = Field(min_length=1)
    above_eur: float | None = Field(default=None, ge=0)
    requires: str


class Capacity(Value):
    """A person role's capacity: people, minutes per review, calendar (assumptions until
    note 112 measures them)."""

    people: int = Field(ge=1)
    minutes_per_review: float = Field(gt=0)
    calendar: str = Field(min_length=1)


class Unit(Value):
    roles: dict[Name, Role] = Field(min_length=1)
    steps: tuple[Step, ...] = Field(min_length=1)
    controls: tuple[Control, ...] = ()
    capacity: dict[str, Capacity] = Field(default_factory=dict[str, Capacity])


class Organisation(Value):
    """`constitution/organisation.yaml`, kind `organisation` (note 110)."""

    version: Literal[0] = 0
    kind: Literal["organisation"] = "organisation"
    objectives: Objectives = Field(default_factory=Objectives)
    invariants: tuple[Invariant, ...] = ()
    units: dict[Name, Unit] = Field(min_length=1)


def _problem(file: str, path: str, message: str, code: str = "invalid_organisation") -> Problem:
    return Problem(code=code, message=message, file=file, path=path)


def load_organisation(data: object, file: str) -> Organisation | Problems:
    """The document's structure (B110.1): unknown sections and fields refused by path."""
    try:
        return Organisation.model_validate(data)
    except ValidationError as error:
        return tuple(
            _problem(file, ".".join(str(p) for p in e["loc"]) or "organisation", e["msg"])
            for e in error.errors(include_input=False, include_url=False)
        )


def _unit_problems(
    name: str,
    unit: Unit,
    grant: Sequence[str],
    badges: Mapping[str, Sequence[str]],
    file: str,
) -> list[Problem]:
    where = f"units.{name}"
    found: list[Problem] = []
    for role_name, role in unit.roles.items():
        path = f"{where}.roles.{role_name}"
        for agent in role.agents:
            if name not in badges.get(agent, ()):
                found.append(_problem(file, path, f"agent {agent!r} holds no {name} badge"))
        if role.tools != "all":
            for tool in role.tools:
                if tool not in grant:
                    found.append(_problem(file, path, f"tool {tool!r} is outside {name}'s grant"))
    seen: set[str] = set()
    for index, step in enumerate(unit.steps):
        path = f"{where}.steps.{index}"
        if step.id in seen:
            found.append(_problem(file, path, f"step {step.id!r} is named twice"))
        if step.role not in unit.roles:
            found.append(_problem(file, path, f"step {step.id!r} names no role {step.role!r}"))
        if step.after is not None and step.after not in seen:
            found.append(
                _problem(file, path, f"step {step.id!r} follows no earlier step {step.after!r}")
            )
        if step.when is not None and not WHEN.match(step.when):
            found.append(
                _problem(
                    file,
                    f"{path}.when",
                    f"when {step.when!r} is not one comparison of a field with a number or a limit",
                )
            )
        for read in step.packet:
            if read not in grant:
                found.append(_problem(file, path, f"packet read {read!r} is outside the grant"))
        seen.add(step.id)
    for index, control in enumerate(unit.controls):
        if control.requires not in unit.roles:
            found.append(
                _problem(
                    file,
                    f"{where}.controls.{index}",
                    f"control requires no role {control.requires!r}",
                )
            )
    for role_name in unit.capacity:
        role = unit.roles.get(role_name)
        if role is None or not role.person:
            found.append(
                _problem(
                    file,
                    f"{where}.capacity.{role_name}",
                    f"capacity is for person roles; {role_name!r} is none",
                )
            )
    return found


def organisation_problems(
    document: Organisation,
    grants: Mapping[str, Sequence[str]],
    badges: Mapping[str, Sequence[str]],
    file: str,
) -> Problems:
    """B110.1: the document against the workspace: units are departments (their tool grants
    from the tool lock), agents hold the unit's badge, steps and controls name declared roles
    and earlier steps, conditions follow the grammar, tools and packets stay in the grant."""
    found: list[Problem] = []
    for name, unit in document.units.items():
        if name not in grants:
            found.append(_problem(file, f"units.{name}", f"{name!r} is no department"))
            continue
        found.extend(_unit_problems(name, unit, grants[name], badges, file))
    return tuple(found)


def _can_perform(role: Role, action: str) -> bool:
    return not role.person and (role.tools == "all" or action in role.tools)


def invariant_problems(document: Organisation, file: str) -> Problems:
    """B110.2: the four mandatory invariants are listed and hold."""
    found: list[Problem] = []
    for missing in (i for i in MANDATORY if i not in document.invariants):
        found.append(
            _problem(file, "invariants", f"{missing} is mandatory and missing", "invariant")
        )
    if not document.objectives.disclosure.strip():
        found.append(
            _problem(
                file,
                "objectives.disclosure",
                "ai_disclosure: customers are told they deal with an AI; the text is empty",
                "invariant",
            )
        )
    for name, unit in document.units.items():
        where = f"units.{name}"
        if not any(r.person for r in unit.roles.values()):
            found.append(
                _problem(
                    file,
                    where,
                    f"human_path_on_every_case: {name} has no person role",
                    "invariant",
                )
            )
        acting = {s.role for s in unit.steps}
        for index, control in enumerate(unit.controls):
            makers = [
                r
                for r in acting
                if r in unit.roles and any(_can_perform(unit.roles[r], a) for a in control.actions)
            ]
            if control.requires in makers:
                found.append(
                    _problem(
                        file,
                        f"{where}.controls.{index}",
                        f"maker_is_not_checker: in {name}, {control.requires!r} could perform "
                        f"{', '.join(control.actions)} and also checks it",
                        "invariant",
                    )
                )
        for index, step in enumerate(unit.steps):
            role = unit.roles.get(step.role)
            if role is not None and role.person and not step.packet:
                found.append(
                    _problem(
                        file,
                        f"{where}.steps.{index}",
                        f"checker_evidence_from_record: in {name}, the person step "
                        f"{step.id!r} reads no packet from the system of record",
                        "invariant",
                    )
                )
    return tuple(found)


def _changed_paths(before: Organisation, after: Organisation) -> list[str]:
    """The people-only paths a change touches, and units added or removed."""
    paths = [
        section for section in PEOPLE_ONLY if getattr(before, section) != getattr(after, section)
    ]
    for name in sorted(set(before.units) ^ set(after.units)):
        paths.append(f"units.{name}")
    for name in sorted(set(before.units) & set(after.units)):
        for section in UNIT_PEOPLE_ONLY:
            if getattr(before.units[name], section) != getattr(after.units[name], section):
                paths.append(f"units.{name}.{section}")
    return paths


def organisation_change_problems(
    before: Organisation,
    after: Organisation,
    *,
    by: Literal["person", "optimiser"],
    grants: Mapping[str, Sequence[str]],
    badges: Mapping[str, Sequence[str]],
    file: str,
) -> Problems:
    """B110.3, B110.4: the strict gate's first check. The optimiser may change roles and
    steps only; any change must leave a document that holds together and keeps its
    invariants."""
    found: list[Problem] = []
    if by == "optimiser":
        found.extend(
            _problem(file, path, f"{path} is people's: the optimiser may not change it", "owner")
            for path in _changed_paths(before, after)
        )
    found.extend(organisation_problems(after, grants, badges, file))
    found.extend(invariant_problems(after, file))
    return tuple(found)


def seed_organisation(org: OrgManifest, agents: Sequence[AgentManifest]) -> Organisation:
    """B110.5: today's workspace as a document: per department one resolver role filled by
    every agent badged there, a supervising person with the assumed capacity, one step."""
    units = {
        department.id: Unit(
            roles={
                "resolver": Role(
                    charter=f"Resolve {department.name} cases within policy",
                    agents=tuple(sorted(a.id for a in agents if department.id in a.badges)),
                ),
                "supervisor": Role(person=True),
            },
            steps=(Step(id="resolve", role="resolver"),),
            capacity={
                "supervisor": Capacity(
                    people=ASSUMED_PEOPLE,
                    minutes_per_review=ASSUMED_MINUTES,
                    calendar=ASSUMED_CALENDAR,
                )
            },
        )
        for department in org.departments
    }
    return Organisation(
        objectives=Objectives(disclosure=DISCLOSURE), invariants=MANDATORY, units=units
    )


def organisation_digest(document: Organisation) -> str:
    """B110.7: the digest a baseline version names (note 119)."""
    body = canonical_json({"kind": "organisation", "body": document.model_dump(mode="json")})
    return "sha256:" + sha256_hex(body)
