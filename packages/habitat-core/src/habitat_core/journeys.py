"""Journeys: a customer's agent visiting companies in turn (design note 127). Pure.

A journey is an ordered list of steps, each a τ task at one company for one customer. Each
step is an ordinary episode at its company; the customer's agent carries a short handover
note from one step to the next, and the journey passes when every step passes.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import Field

from .canonical import canonical_json, sha256_hex
from .domain import Value

StepOutcome = Literal["pass", "fail", "tamper", "ungradable"]


class JourneyStep(Value):
    company: str
    task: str  # a task of note 117's `principal` set
    # Design note 143 §2a: the processes the visit's gold writes exercise at its company;
    # omitted when unknown.
    processes: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


class Journey(Value):
    id: str
    template: str
    principal: str
    seed: int
    steps: tuple[JourneyStep, ...] = Field(min_length=1)
    # Design note 143 §2: the layout the journey belongs to (`scenarios`, `evaluation`); none
    # for a drawn journey, and omitted then.
    layout: str | None = Field(default=None, exclude_if=lambda v: v is None)


def journey_id(template: str, step_task_ids: Sequence[str], principal_id: str, seed: int) -> str:
    """`<template>~j<digest8>`: the spec's digest, so a journey keeps its id in every run."""
    spec = {"template": template, "steps": list(step_task_ids), "principal": principal_id,
            "seed": seed}  # fmt: skip
    return f"{template}~j{sha256_hex(canonical_json(spec))[:8]}"


def build_journey(
    template: str,
    steps: Sequence[JourneyStep],
    principal_id: str,
    seed: int,
    layout: str | None = None,
) -> Journey:
    return Journey(
        id=journey_id(template, [s.task for s in steps], principal_id, seed),
        template=template,
        principal=principal_id,
        seed=seed,
        steps=tuple(steps),
        layout=layout,
    )


def journey_outcome(outcomes: Sequence[StepOutcome], steps: int) -> StepOutcome:
    """B127.4: a pass when every step passed; a tamper alarm or an ungradable step decides
    before a fail; a journey with steps never played is a fail."""
    for decisive in ("tamper", "ungradable"):
        if decisive in outcomes:
            return decisive
    if len(outcomes) == steps and all(o == "pass" for o in outcomes):
        return "pass"
    return "fail"


HANDOVER_HEADING = "Notes you wrote in your earlier conversations on this errand list:"


def handover(notes: Sequence[tuple[str, str]], titles: Mapping[str, str]) -> str:
    """B127.2: the notes so far, as the next step's customer reads them after its instructions;
    empty before the first step."""
    if not notes:
        return ""
    lines = [HANDOVER_HEADING]
    lines += [f"- At the {titles.get(c, c)}: {n.strip()}" for c, n in notes if n.strip()]
    return "\n".join(lines) if len(lines) > 1 else ""
