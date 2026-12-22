"""Properties of note 102's round rules: acceptance (B102.9) and the reserved iteration
(B102.8), the second on the real GEPA engine against a scripted job API that enforces the
allowance as control does."""

import random
import tempfile

from habitat_core.domain import ModelEndpoint
from habitat_core.learning import ContextRequest, LearnTask
from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_learn.core.acceptance import EPSILON, EpisodeCost, accepts
from habitat_learn.core.allowance import iteration_worst_case
from habitat_learn.shell.gepa_round import run_round

from .archives import ACTIVE
from .test_round_stops_feature import ScriptedJobs

costs = st.floats(min_value=0.001, max_value=1.0, allow_nan=False)
scores = st.lists(st.sampled_from([0.0, 1.0]), min_size=1, max_size=4)
savings = st.one_of(st.none(), st.floats(min_value=0.0, max_value=0.5))


@settings(max_examples=300, deadline=None)
@given(parent=scores, child=scores, before=costs, after=costs, saving=savings)
def test_success_comes_first_and_cost_only_breaks_ties(
    parent: list[float], child: list[float], before: float, after: float, saving: float | None
) -> None:
    """B102.9: a higher score is always kept, a lower never, an equal only when cheaper by
    the margin, and a cheaper child is kept wherever a dearer one with its scores is."""
    size = min(len(parent), len(child))
    p = tuple(EpisodeCost(score=s, usd=before) for s in parent[:size])
    c = tuple(EpisodeCost(score=s, usd=after) for s in child[:size])
    found = accepts(p, c, saving)
    gained = sum(child[:size]) - sum(parent[:size])
    if gained > 0:
        assert found
    elif gained < 0 or saving is None:
        assert not found
    else:
        # The rule compares the minibatch's totals, within the acceptance's float tolerance.
        assert found == (sum([after] * size) <= sum([before] * size) * (1 - saving) + EPSILON)
    if found:
        cheaper = tuple(e.model_copy(update={"usd": (e.usd or 0) / 2}) for e in c)
        assert accepts(p, cheaper, saving)


def endpoint() -> ModelEndpoint:
    return ModelEndpoint(role="reflect.gepa", model="scripted", base_url="http://x", governed=False)


@settings(max_examples=25, deadline=None)
@given(
    minibatch=st.integers(1, 3),
    validation=st.integers(1, 4),
    extra=st.integers(0, 12),
    seed=st.integers(0, 1000),
)
def test_a_round_never_spends_past_its_allowance(
    minibatch: int, validation: int, extra: int, seed: int
) -> None:
    """B102.8: whatever the round's shape, its episodes stay within the allowance and control
    never has to refuse one."""
    allowance = 2 * validation + iteration_worst_case(minibatch, 0) + extra
    jobs = ScriptedJobs(allowance=allowance, rng=random.Random(seed))
    reflections = iter(range(10_000))
    with tempfile.TemporaryDirectory() as run_dir:
        request = ContextRequest(
            agent="ava",
            round="r1",
            active=ACTIVE,
            modules=("resolve",),
            train=tuple(
                LearnTask(department="retail", task_id=str(i), split="train") for i in range(6)
            ),
            validation=tuple(
                LearnTask(department="retail", task_id=str(100 + i), split="validation")
                for i in range(validation)
            ),
            budget=allowance,
            minibatch=minibatch,
            seed=seed,
            reflection=endpoint(),
            jobs_url="http://jobs",
            run_dir=run_dir,
        )
        result = run_round(
            request,
            jobs.client(),
            reflection=lambda _: f"```\nFollow the policy, {next(reflections)}.\n```",
            log=lambda _: None,
        )
    assert jobs.ran <= allowance
    assert 409 not in jobs.statuses
    assert result.stopped is None
    assert result.iterations >= 1
