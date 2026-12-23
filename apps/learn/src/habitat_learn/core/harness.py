"""What the harness learner tells the reflection model, and how it checks a candidate
(design note 042). Pure.

A candidate is one JSON text: the settings of the agent's harness profile. Before any
episode it must parse as `HarnessSettings` and stay inside the envelope against the active
profile; otherwise it scores 0 and the reason becomes its side information. Episodes give
side information only from train tasks, as the context learner's records do (B023.11).

ADR information-rule (design note 107 §2): tool text is context. The background offers
`tool_notes` as a setting to keep, never as a lever; the envelope check refuses a candidate that
changes them.

Design note 109 §1: a round that searches code too carries each candidate's bundle beside its
settings; the settings' plugins are then the ones its episodes ran with.
"""

import json
from collections.abc import Sequence

from habitat_core.domain import Value
from habitat_core.envelope import (
    EnvelopePolicy,
    HarnessEnvelope,
    SessionOffers,
    harness_envelope_problems,
    offered_tools,
)
from habitat_core.harness import (
    MIDDLEWARE,
    SETTINGS_FIELDS,
    SUB_AGENTS,
    HarnessProfile,
    Retrieval,
    parse_settings,
    settings_schema,
)
from habitat_core.learning import HarnessResult, JobResult, ProposedHarness, SelectionLimits
from habitat_core.problems import Problem
from habitat_core.workshop import BundlePlugin

from habitat_learn.core.acceptance import EpisodeCost, best_by_cost
from habitat_learn.core.reflective import conversation, feedback, opening
from habitat_learn.core.scorecard import cost_line, judge_lines, objective_scores, review_lines

OBJECTIVE = (
    "Raise the share of the agent's episodes that end verified, without raising its tokens "
    "per episode."
)

SideInfo = dict[str, object]


def with_addition(text: str, addition: str | None) -> str:
    """An `optimize_anything` config's addition after the learner's own text (note 048)."""
    return text if addition is None else f"{text}\n\n{addition}"


def gate_objective(limits: SelectionLimits) -> str:
    """The objective with what the gate checks, so a candidate that costs too much or hands
    more customers to people fails here, not only at the gate (design note 082)."""
    basis = "resolved task" if limits.basis == "per_resolved_task" else "episode"
    costs = [
        *(
            (f"tokens per {basis} by more than +{limits.tokens:.0%}",)
            if limits.tokens is not None
            else ()
        ),
        *(
            (f"seconds per resolved task by more than +{limits.seconds:.0%}",)
            if limits.basis == "per_resolved_task" and limits.seconds is not None
            else ()
        ),
    ]
    cost = f" without raising {', or '.join(costs)}, and" if costs else ""
    return (
        "Raise the share of the agent's episodes that end verified, and the judges' task "
        f"completion and work quality,{cost} without handing customers to a person where the "
        "policy does not call for it."
    )


def objective(addition: str | None = None, limits: SelectionLimits | None = None) -> str:
    return with_addition(OBJECTIVE if limits is None else gate_objective(limits), addition)


def background(
    envelope: HarnessEnvelope,
    addition: str | None = None,
    sessions: SessionOffers | None = None,
) -> str:
    return with_addition(_background(envelope) + _tools(sessions), addition)


def _tools(sessions: SessionOffers | None) -> str:
    """The tools the agent's sessions offer per retrieval choice (note 065): the only names
    hidden_tools may use."""
    if sessions is None:
        return ""
    found: tuple[Retrieval | None, ...] = tuple(o.retrieval for o in sessions.offers)
    choices: tuple[Retrieval | None, ...] = (
        None,
        *(v for i, v in enumerate(found) if v is not None and v not in found[:i]),
    )
    lines = "\n".join(
        f"- {'without a retrieval choice' if choice is None else f'with retrieval {choice}'}: "
        f"{', '.join(offered_tools(sessions, choice)) or 'none'}"
        for choice in choices
    )
    return f"""

### Tools the sessions offer

hidden_tools may name only these tools; any other name scores 0 and runs no episode.
{lines}"""


def _background(envelope: HarnessEnvelope) -> str:
    """The domain context the reflection model reads: schema, catalogue, envelope, answer."""
    # Plugins are code: a code round proposes them and a person approves them (note 053), so a
    # harness round keeps the active profile's plugins as they are. Tool notes are context
    # (ADR information-rule): no harness candidate changes them, whatever the envelope lists.
    may_change = [name for name in envelope.may_change if name not in ("plugins", "tool_notes")]
    frozen = [name for name in SETTINGS_FIELDS if name not in may_change]
    middleware = "\n".join(f"- {name}: {text}" for name, text in MIDDLEWARE.items())
    sub_agents = "\n".join(f"- {name}: {text}" for name, text in SUB_AGENTS.items())
    schema = json.dumps(settings_schema(), indent=2, sort_keys=True)
    return f"""The candidate is the settings of one agent's harness profile: a JSON object the
Habitat DSPy harness reads before every customer service episode. Each episode is graded
by the department's own checks; an episode scores 1 when it passes, else 0. The agent's
instructions (its context) stay fixed; only these settings change.

### Settings JSON Schema

{schema}

### Middleware (`middleware` is a set of these)

{middleware}

### Sub-agents (`sub_agents` is a set of these)

{sub_agents}

### The envelope: what may change

Settings you may change: {", ".join(may_change) or "none"}.
Settings you must keep exactly as they are: {", ".join(frozen) or "none"}.
A changed max_steps may be at most {envelope.limits.max_steps}; keeping the current value is
allowed. No setting can add a tool or widen a badge: hidden_tools only hides tools the
session offers. Tool text is context, not harness: keep tool_notes exactly as they
are; what a tool's description should add is the context's tool guide, which another learner
writes.
A candidate that is not valid JSON for this schema, or breaks these rules, scores 0 and runs
no episode.

### Answer

Answer with the complete JSON object of the settings only, inside one ``` block: every
setting, no comments, no explanation."""


def check_candidate(
    text: str,
    active: HarnessProfile,
    envelope: HarnessEnvelope,
    sessions: SessionOffers | None = None,
) -> HarnessProfile | Problem:
    """The candidate as a profile of the active agent and harness, or why it cannot run. With
    the sessions' offers, its tool names and retrieval are checked too (note 065)."""
    settings = parse_settings(text)
    if isinstance(settings, Problem):
        return settings
    candidate = active.model_copy(update={"settings": settings})
    problems = harness_envelope_problems(
        candidate, active, EnvelopePolicy(version=0, harness=envelope), sessions=sessions
    )
    if problems:
        return Problem(
            code="outside_envelope", message="outside the envelope: " + "; ".join(problems)
        )
    return candidate


def refused_info(reason: str) -> SideInfo:
    return {
        "Error": f"the candidate was refused before any episode ran: {reason}",
        "Feedback": "Answer with the complete settings JSON, valid for the schema and inside "
        "the envelope.",
    }


def bundle_refused_info(reasons: Sequence[str]) -> SideInfo:
    """A bundle child refused before any episode (B109.2): the workshop's rules or the ladder's
    failed rung, with its reasons."""
    return {
        "Error": "the bundle was refused before any episode ran: " + "; ".join(reasons),
        "Feedback": "A bundle changes one plugin for one cluster routed to harness code, and "
        "passes the testing ladder's offline rungs before any episode runs.",
    }


def episode_info(result: JobResult) -> SideInfo:
    """Side information for one episode: everything for a train task, nothing that would
    teach the reflection model a validation task (B042.2)."""
    task = result.archive.record.task
    where = f"{task.department} task {task.id} ({result.split})"
    if result.split != "train":
        # Scores only: nothing that would teach the reflection a validation task (B082.1).
        return {"Task": where, "scores": objective_scores(result)}
    summary = result.archive.summary
    interventions = summary.interventions if summary else {}
    info: SideInfo = {
        "Task": where,
        "Customer's opening": opening(result),
        "Conversation": conversation(result),
        "Feedback": feedback(result),
        "Tokens": result.tokens,
        "Interventions": (
            ", ".join(f"{name} {count}" for name, count in sorted(interventions.items())) or "none"
        ),
        # Design note 082: GEPA tracks these beside the score; the reflection reads the rest.
        "scores": objective_scores(result),
    }
    if result.judges:
        info["Judges"] = " ".join(judge_lines(result.judges))
    if result.measures is not None:
        info["Cost"] = cost_line(result.measures)
    if result.reviews:
        info["People's reviews"] = " ".join(review_lines(result.reviews))
    return info


def nearest_valid(index: int, parents: Sequence[Sequence[int | None]], valid: set[int]) -> int:
    """The closest ancestor of `index` that is a valid candidate; the seed when none is."""
    seen: set[int] = set()
    current: int | None = index
    while current is not None and current not in seen:
        seen.add(current)
        found = [p for p in parents[current] if p is not None] if current < len(parents) else []
        current = found[0] if found else None
        if current is not None and current in valid:
            return current
    return 0


def valid_indices(
    checked: Sequence[HarnessProfile | Problem],
    bundles: Sequence["CandidateBundle | None"] | None = None,
) -> list[int]:
    """The GEPA candidates a result holds: the seed, and every one whose settings and bundle
    can run."""
    return [
        i
        for i, found in enumerate(checked)
        if i == 0
        or (isinstance(found, HarnessProfile) and (bundles is None or bundles[i] is not None))
    ]


class CandidateBundle(Value):
    """A candidate's bundle and the plugins its profile names with it (design note 109 §1)."""

    bundle: dict[str, BundlePlugin]
    plugins: dict[str, str]


def harness_result(
    texts: Sequence[str],
    parents: Sequence[Sequence[int | None]],
    scores: Sequence[float],
    active: HarnessProfile,
    envelope: HarnessEnvelope,
    episodes: int,
    sessions: SessionOffers | None = None,
    costs: Sequence[Sequence[EpisodeCost]] | None = None,
    bundles: Sequence[CandidateBundle | None] | None = None,
) -> HarnessResult:
    """GEPA's candidates as the round's result: the seed first, then every candidate that
    can run, with parents remapped to positions in the result and the best by validation
    (the seed unless a candidate beats it). With `costs`, each GEPA candidate's validation
    episodes in GEPA's order, tied candidates go to the cheapest (design note 102). With
    `bundles`, each GEPA candidate's bundle and plugins (design note 109); a candidate whose
    bundle cannot run (none) is left out like one whose settings cannot."""
    checked = [check_candidate(text, active, envelope, sessions) for text in texts]
    valid = valid_indices(checked, bundles)
    position = {index: at for at, index in enumerate(valid)}
    candidates: list[ProposedHarness] = []
    for index in valid:
        found = checked[index]
        settings = found.settings if isinstance(found, HarnessProfile) else active.settings
        parent = () if index == 0 else (position[nearest_valid(index, parents, set(valid))],)
        code = bundles[index] if bundles is not None else None
        candidates.append(
            ProposedHarness(
                settings=(
                    settings
                    if code is None
                    else settings.model_copy(update={"plugins": dict(code.plugins)})
                ),
                parents=parent,
                validation=scores[index] if index < len(scores) else None,
                bundle=dict(code.bundle) if code is not None else None,
            )
        )
    valued = [c.validation or 0.0 for c in candidates]
    best = (
        best_by_cost(valued, [costs[index] for index in valid])
        if costs is not None
        else max(range(len(candidates)), key=lambda at: (valued[at], -at))
    )
    return HarnessResult(candidates=tuple(candidates), best=best, episodes=episodes)
