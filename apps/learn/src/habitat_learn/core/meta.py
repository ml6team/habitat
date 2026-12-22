"""What the meta-improver tells its reflection model, and how it checks a candidate config
(design note 049). Pure.

A candidate is one JSON text: an improver config of the round's kind. Before any probe round
it must parse as that kind and stay inside the envelope against the target; otherwise it
scores `REFUSED`, below any probe, and the reason becomes its side information.
"""

import json
from collections.abc import Sequence
from typing import Final

from habitat_core.envelope import EnvelopePolicy, improver_envelope_problems
from habitat_core.improvers import (
    FIELD_NOTES,
    IMPROVES,
    ImproverConfig,
    config_schema,
    parse_config,
)
from habitat_core.learning import MetaEvaluationResult, MetaRequest, MetaResult, ProposedConfig
from habitat_core.problems import Problem

from habitat_learn.core.harness import nearest_valid, with_addition

# Below any probe's score: a probe's gain is at least -1 per round, so per 100 rollouts it is
# at least -100 at level 1; a level-2 probe's gain is a difference of such scores, over at
# least one rollout. A refused candidate must never tie or beat one that ran.
REFUSED: Final = -1_000_000.0

SideInfo = dict[str, object]


def objective(request: MetaRequest) -> str:
    if request.kind == "meta":
        base = (
            "Raise how fast a meta round under this configuration finds a better "
            f"{request.probe_kind or 'improver'} configuration: the gain in its validation gain "
            "per 100 rollouts, per 100 episodes the meta round runs."
        )
    else:
        base = (
            f"Raise the validation gain per 100 rollouts that a round of the {request.kind} "
            f"improver achieves for the agent {request.probe_agent}."
        )
    return with_addition(base, request.meta.objective_addition)


def _measure(request: MetaRequest) -> str:
    episodes = request.meta.probe_episodes
    if request.kind == "meta":
        return (
            "Each evaluation runs one short meta round under the candidate configuration, in a "
            f"quarantined copy of the workspace: it searches the {request.probe_kind} improver's "
            "configuration with probe rounds of its own. Its score is how much the best "
            f"{request.probe_kind} configuration it found beat the one it started from (in "
            "validation gain per 100 rollouts), per 100 episodes the meta round ran in total."
        )
    return (
        f"Each evaluation runs one short round of this improver under the candidate "
        f"configuration for the agent {request.probe_agent}, on one seed, in a quarantined copy "
        f"of the workspace: a budget of {episodes} episodes, on train and validation tasks only. "
        "Its score is the round's validation gain (the pass rate of the best candidate the round "
        "found minus the pass rate it started from) per 100 episodes the round ran. A round that "
        "finds nothing better scores 0."
    )


def background(request: MetaRequest) -> str:
    """The domain context the reflection model reads: what the improver does, how a candidate
    is scored, the schema, what each setting changes, the limits and the answer's form."""
    kind = request.kind
    schema = json.dumps(config_schema(kind), indent=2, sort_keys=True)
    notes = "\n".join(f"- {name}: {text}" for name, text in FIELD_NOTES[kind].items())
    cap = request.caps.get(kind)
    limits = [
        f"The kind must stay {kind}.",
        (
            "Every setting may change."
            if "configs" in request.envelope.may_change
            else "The envelope freezes improver configs: no setting may change."
        ),
    ]
    if cap is not None and kind in ("meta", "envsearch"):
        what = "budget times probe_episodes" if kind == "meta" else "rollouts"
        limits.append(f"{what} may be at most {cap} (the constitution's budgets).")
    text = f"""The candidate is the configuration of one Habitat improver, the {kind} improver,
which improves {IMPROVES[kind]}.

{_measure(request)}

### Configuration JSON Schema

{schema}

### What each setting changes

{notes}

### Limits

{" ".join(limits)}
A candidate that is not valid JSON for this schema, or breaks these limits, scores far below
any round and runs nothing.

### Answer

Answer with the complete JSON object of the configuration only, inside one ``` block: every
setting, no comments, no explanation."""
    return with_addition(text, request.meta.background_addition)


def check_config(text: str, request: MetaRequest) -> ImproverConfig | Problem:
    """The candidate as a config of the round's kind, or why it cannot run."""
    found = parse_config(text, request.kind)
    if isinstance(found, Problem):
        return found
    problems = improver_envelope_problems(
        found,
        request.target,
        EnvelopePolicy(version=0, improvers=request.envelope),
        request.caps,
    )
    if problems:
        return Problem(
            code="outside_envelope", message="outside the envelope: " + "; ".join(problems)
        )
    return found


def refused_info(reason: str) -> SideInfo:
    return {
        "Error": f"the candidate was refused before any round ran: {reason}",
        "Feedback": "Answer with the complete configuration JSON, valid for the schema and "
        "within the limits.",
    }


def _rate(value: float | None) -> str:
    return "none" if value is None else f"{value:.3g}"


def probe_info(result: MetaEvaluationResult) -> SideInfo:
    """What the reflection model reads about one probe round: its facts, never a task's."""
    return {
        "Seed": result.seed,
        "Round": f"{result.rollouts} episodes in a quarantined run",
        "Gain": f"{result.gain:+.3f}",
        "Score (gain per 100 rollouts)": f"{result.score:+.3f}",
        "Start": _rate(result.start_score),
        "Best": _rate(result.best_score),
        "Proposals": result.proposed,
        "Train pass rate": _rate(result.train_rate),
        "Tamper alarms": result.alarms,
        "Feedback": (
            "The round found nothing better than where it started."
            if result.best is None
            else "The round found a better candidate."
        ),
    }


def meta_result(
    texts: Sequence[str],
    parents: Sequence[Sequence[int | None]],
    scores: Sequence[float],
    request: MetaRequest,
    evaluations: int,
) -> MetaResult:
    """GEPA's candidates as the round's result: the target first, then every candidate that
    can run, parents remapped to positions in the result, and the best by direct score (the
    target unless a candidate beats it: a tie never wins)."""
    checked = [check_config(text, request) for text in texts]
    valid = [i for i, found in enumerate(checked) if i == 0 or not isinstance(found, Problem)]
    position = {index: at for at, index in enumerate(valid)}
    candidates: list[ProposedConfig] = []
    for index in valid:
        found = checked[index]
        config = request.target if index == 0 or isinstance(found, Problem) else found
        parent = () if index == 0 else (position[nearest_valid(index, parents, set(valid))],)
        candidates.append(
            ProposedConfig(
                config=config,
                parents=parent,
                validation=scores[index] if index < len(scores) else None,
            )
        )
    floor = REFUSED
    best = max(
        range(len(candidates)),
        key=lambda at: (
            candidates[at].validation if candidates[at].validation is not None else floor,
            -at,
        ),
    )
    return MetaResult(candidates=tuple(candidates), best=best, evaluations=evaluations)
