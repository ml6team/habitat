"""Design note 171, parts 1 and 2: what the diagnostic and performance agents claim, checked by
control against the source and the agent's tools. Pure.

- A diagnosis that claims its symptom is a mistake in every case is no candidate when the
  source holds a passing case of its agent that shows the symptom: for a transfer, a passing
  case that handed over, a required escalation that succeeded (B171.1).
- A diagnosis of the lever `tooling` is answered by a recommendation, never by a change set
  (B171.2).
- A plan that hides a tool names the work that requires it as a slice and a test that it is
  preserved (B171.3).
- A plan that needs a tool the agent does not have is a capability request (B171.4).
"""

from collections.abc import Collection, Mapping, Sequence
from typing import Final

from .dataset import Diagnosis
from .harness_records import ImprovementPlan
from .lab_types import VisitRecord

# The located kinds a passing case can show, and how: a transfer by its hand-overs.
SHOWN_ON_A_PASS: Final = frozenset({"transfer"})
TOOLING: Final = "a tooling recommendation: no change of an agent is planned"
TOOLING_PLAYS_NOTHING: Final = (
    "a tooling recommendation changes nothing the lab can play; it is recorded for the platform"
)
CAPABILITY: Final = "an absent tool is a capability request, never an experiment"
TOOLS_UNKNOWN: Final = "the agent's tools are not known here"


def counterexamples(kind: str, agent: str, source: Sequence[VisitRecord]) -> int | None:
    """B171.1: the passing cases of `agent` on the source that show `kind`; none when no
    passing case can show it (a pass has no located failure)."""
    if kind not in SHOWN_ON_A_PASS:
        return None
    return sum(1 for v in source if v.agent == agent and v.outcome == "pass" and v.handovers > 0)


def diagnosis_problem(
    diagnosis: Diagnosis, agent: str, source: Sequence[VisitRecord]
) -> str | None:
    """B171.1, B171.2: why a diagnosis is no candidate by what it claims; none when it may be
    one."""
    if diagnosis.lever == "tooling":
        return TOOLING
    symptom = diagnosis.symptom
    if symptom is None or not symptom.every:
        return None
    found = counterexamples(symptom.kind, agent, source)
    if not found:
        return None
    return (
        f'claims every "{symptom.kind}" is a mistake, and {found} passing cases of the source '
        "hand over: a required handoff that succeeded"
    )


def diagnosis_line(diagnosis: Diagnosis, agent: str, source: Sequence[VisitRecord]) -> str:
    """B171.1: the counterexamples of a candidate's symptom, in words; empty when it states
    none."""
    symptom = diagnosis.symptom
    if symptom is None:
        return ""
    found = counterexamples(symptom.kind, agent, source)
    if found is None:
        return f"no passing case can show a {symptom.kind}"
    return f"{found} counterexamples on the source"


def hidden_tools(plan: ImprovementPlan) -> tuple[str, ...]:
    return tuple(dict.fromkeys(tool for change in plan.changes for tool in change.hides))


def plan_problem(plan: ImprovementPlan) -> str | None:
    """B171.3: why a plan is refused by what it hides; none when every tool it hides has a
    slice about it and a preservation test that names it."""
    for tool in hidden_tools(plan):
        sliced = any(s.tool == tool for s in plan.slices)
        tested = any(tool in test for test in plan.preserves)
        if not (sliced and tested):
            return (
                f"hiding {tool} needs the work that requires it as a slice and a test that it "
                "is preserved"
            )
    return None


def unplayable(plan: ImprovementPlan, tools: Collection[str] | None) -> str:
    """B171.2, B171.4: why a recorded plan has no change set to play: a tooling
    recommendation, or a capability request for the tools it needs that the agent lacks
    (`tools`; none when the executor cannot say). Empty when it can be implemented."""
    if plan.recommendation and not plan.changes:
        return TOOLING_PLAYS_NOTHING
    if tools is None:
        return ""
    absent = [tool for tool in plan.needs if tool not in tools]
    return f"{CAPABILITY}: {', '.join(absent)}" if absent else ""


def plan_line(plan: ImprovementPlan, tools: Collection[str] | None) -> str:
    """B171.4: what control could not check of a plan, in words; empty when it checked all."""
    if plan.needs and tools is None:
        return f"{TOOLS_UNKNOWN}: needs {', '.join(plan.needs)} unchecked"
    return ""


def recommendations(
    diagnoses: Sequence[Diagnosis],
    plans: Sequence[tuple[str, ImprovementPlan]],
    tools: Mapping[str, Collection[str] | None],
) -> tuple[str, ...]:
    """B171.2, B171.4: what an experiment run leaves for the platform, in words: each tooling
    diagnosis, each plan's recommendation, and each capability request (`plans` pairs a plan
    with its agent; `tools` gives each agent's tools, none when not known)."""
    found: list[str] = []
    for d in diagnoses:
        if d.lever == "tooling":
            found.append(f"a tooling recommendation for {d.agent or d.scope}: {d.cause}")
    for agent, plan in plans:
        if plan.recommendation:
            found.append(f"a recommendation for {agent}: {plan.recommendation}")
        have = tools.get(agent)
        absent = [t for t in plan.needs if have is not None and t not in have]
        if absent:
            found.append(f"a capability request for {agent}: {', '.join(absent)}")
    return tuple(dict.fromkeys(found))
