"""Partitions (design note 159 §2, B159.30): which agents of the harness may read a unit of
work. Control assigns every task (in the lab) or case (in an export) to learning or held out,
once, before any agent runs; a subject with no row is in no view.
"""

import random
from collections.abc import Collection, Mapping, Sequence
from typing import Literal

from .domain import Value

Part = Literal["learning", "held_out"]
SubjectKind = Literal["task", "case"]


class Partition(Value):
    """One row of `harness.partitions`: a subject of a department and its part."""

    subject_kind: SubjectKind = "task"
    subject: str
    department: str
    part: Part


def assign(
    subjects: Mapping[str, Sequence[str]],
    seed: int,
    have: Collection[Partition] = (),
    kind: SubjectKind = "task",
) -> tuple[Partition, ...]:
    """B159.30: the rows to add. Each department's subjects with no row in `have` are drawn
    by the seed into learning and held out so that the department ends half each (learning
    takes the odd one); a subject that has a row keeps it."""
    rows: list[Partition] = []
    for department in sorted(subjects):
        held = {p.subject: p.part for p in have if p.department == department}
        fresh = sorted(s for s in set(subjects[department]) if s not in held)
        random.Random(f"partitions:{seed}:{department}").shuffle(fresh)
        learning = sum(1 for part in held.values() if part == "learning")
        held_out = len(held) - learning
        for subject in fresh:
            part: Part = "learning" if learning <= held_out else "held_out"
            learning += part == "learning"
            held_out += part == "held_out"
            rows.append(
                Partition(subject_kind=kind, subject=subject, department=department, part=part)
            )
    return tuple(rows)
