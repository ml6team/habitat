# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""A meta round: GEPA's `optimize_anything` over an improver config (design note 049).

The candidate is one JSON text. The evaluator checks it against the kind and the envelope
before anything runs, then asks control's job API for one probe round per (candidate, seed);
the score is the probe's validation gain per 100 rollouts. A refused candidate scores
`REFUSED` with the reason as side information and never reaches the job API.
"""

import sys
from collections.abc import Callable
from typing import Any, Protocol

from gepa.optimize_anything import (
    EngineConfig,
    GEPAConfig,
    ReflectionConfig,
    optimize_anything,
)
from habitat_core.improvers import ImproverConfig, config_text
from habitat_core.learning import MetaEvaluationResult, MetaRequest, MetaResult
from habitat_core.problems import Problem

from habitat_learn.core.meta import (
    REFUSED,
    SideInfo,
    background,
    check_config,
    meta_result,
    objective,
    probe_info,
    refused_info,
)
from habitat_learn.shell.jobs import JobError
from habitat_learn.shell.models import Models, text_model

Log = Callable[[str], None]
# GEPA's key for a plain-text candidate (`optimize_anything`'s str mode).
TEXT_KEY = "current_candidate"


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class MetaJobs(Protocol):
    def meta_evaluation(self, config: ImproverConfig, seed: int) -> MetaEvaluationResult: ...


class MetaEvaluator:
    """`optimize_anything`'s evaluator: (candidate text, seed) -> (score, side information)."""

    def __init__(self, request: MetaRequest, jobs: MetaJobs, log: Log = _stderr) -> None:
        self.request = request
        self.jobs = jobs
        self.log = log
        self.evaluations = 0
        self.refused = 0

    def __call__(self, candidate: str, example: int) -> tuple[float, SideInfo]:
        found = check_config(candidate, self.request)
        if isinstance(found, Problem):
            self.refused += 1
            self.log(f"config refused before any probe: {found.message}")
            return REFUSED, refused_info(found.message)
        try:
            result = self.jobs.meta_evaluation(found, example)
        except JobError as error:
            self.log(f"probe on seed {example} failed: {error}")
            return REFUSED, {"Seed": example, "Error": str(error)}
        self.evaluations += 1
        self.log(
            f"probe {self.evaluations}: seed {example}, gain {result.gain:+.3f} over "
            f"{result.rollouts} rollouts, score {result.score:+.3f}"
        )
        return result.score, probe_info(result)


def run_meta_round(
    request: MetaRequest,
    jobs: MetaJobs,
    *,
    reflection: Any = None,
    log: Log = _stderr,
    models: Models | None = None,
) -> MetaResult:
    """`reflection` replaces the reflection model (tests); `models` builds it and reports what
    it used (design note 100). The probe rounds' own learners report theirs to control."""
    built = models if models is not None else Models()
    evaluator = MetaEvaluator(request, jobs, log)
    config = GEPAConfig(
        engine=EngineConfig(
            run_dir=request.run_dir,
            seed=request.seeds[0],
            display_progress_bar=False,
            raise_on_exception=False,
            max_metric_calls=request.budget,
            # Cached probes cost no budget, so a reflection model that repeats a proposal
            # could loop; at most one proposal per probe round of the budget.
            max_candidate_proposals=request.budget,
            candidate_selection_strategy="pareto",
            acceptance_criterion=request.meta.acceptance,
            # A (config, seed) probe is minutes of episodes: run it once per round.
            cache_evaluation=True,
            # One Ollama slot: probe rounds run one after another (note 037).
            parallel=False,
        ),
        reflection=ReflectionConfig(
            reflection_lm=reflection or text_model(built.lm(request.reflection)),
            reflection_minibatch_size=request.meta.minibatch,
            module_selector="round_robin",
        ),
        merge=None,
        refiner=None,
    )
    found = optimize_anything(
        seed_candidate=config_text(request.target),
        evaluator=evaluator,
        dataset=list(request.seeds),
        valset=list(request.seeds),
        objective=objective(request),
        background=background(request),
        config=config,
    )
    texts = [candidate.get(TEXT_KEY, "") for candidate in found.candidates]
    log(
        f"meta round {request.round}: {len(texts)} candidates, {evaluator.evaluations} probe "
        f"rounds, {evaluator.refused} refused proposals"
    )
    result = meta_result(
        texts, found.parents, found.val_aggregate_scores, request, evaluator.evaluations
    )
    return result.model_copy(update={"usage": built.usage()})
