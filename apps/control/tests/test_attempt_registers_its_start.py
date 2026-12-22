"""An attempt proposes its change against a start registered in its own run (design note 020:
a proposal's parent is registered in the run; note 144 §2: a settled model screens nothing).

The overnight run of 20 Nov 2026: learning loop 3 started with the agent's model settled, so
its models step screened nothing, and only a screen had registered the start's context and
harness in the loop's run. The context step's candidate was then refused with its parent
`unknown_artefact`, three attempts in a row, and the chain stopped."""

import dataclasses
from pathlib import Path

from habitat_core.context import context_id
from habitat_core.events import ArtefactRegistered, CandidateProposed
from habitat_core.jsonl import Loaded, load
from habitat_core.lab_types import LabConfig
from habitat_core.registry import active_artefact, registry

from habitat_control.shell.lab import AttemptAsk
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import LearnService, service_attempt, service_plan
from habitat_control.shell.runner import ensure_run, resolve_context

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for
from .test_quick_scan_stack import RUN, FakeLearn, write_spec

EARLIER = "exp-layers-phased-layers-earlier"


def test_an_attempt_on_a_start_its_run_never_registered_proposes_against_it(
    tmp_path: Path,
) -> None:
    root = copy_reference(tmp_path)
    settings = dataclasses.replace(settings_for(root, tmp_path / "runs"), judges=None)
    fakes = FakeServices()
    learn = FakeLearn()

    def service(round_id: str) -> LearnService:
        return LearnService(
            url="http://learn", round_id=round_id, client=learn.client, retries=(0.0,),
            poll=0.0, sleep=lambda _: None,
        )  # fmt: skip

    # The agent's context lives in the artefact store from an earlier run of the experiment.
    with fakes.client() as http:
        earlier = ensure_run(settings, EARLIER, 0)
        start = resolve_context(settings, REGISTRY, earlier, "gus", http)
    assert start is not None
    started = context_id(start)

    loaded = write_spec(root)
    learners = LabLearners(
        context=lambda _: None,  # type: ignore[arg-type,return-value]
        harness=lambda _: None,  # type: ignore[arg-type,return-value]
        searcher=None,  # type: ignore[arg-type]
        planner=lambda round_id: service_plan(service(round_id)),
        attempter=lambda round_id: service_attempt(service(round_id)),
    )
    executor = StackExecutor(
        settings=settings, services=REGISTRY, run_id=RUN, spec=loaded.spec, seed=0,
        learners=learners, client=fakes.client,
    )  # fmt: skip
    store = ensure_run(settings, RUN, 0)
    assert active_artefact(registry(store.read()), "gus", "context") is None

    attempted = executor.attempt(
        AttemptAsk(
            layer="prompt", step=1, attempt=1, of=1,
            incumbent=LabConfig(context=started), diagnosed=None,
        )
    )  # fmt: skip

    assert attempted.candidate is not None, attempted.refused
    path = settings.data_dir / RUN / "events.jsonl"
    found = load(path.read_text())
    assert isinstance(found, Loaded), found
    registered = [
        e.payload.artefact_id for e in found.log if isinstance(e.payload, ArtefactRegistered)
    ]
    proposed = [e.payload for e in found.log if isinstance(e.payload, CandidateProposed)]
    assert len(proposed) == 1
    assert proposed[0].parent == started
    assert started in registered
    assert registered.index(started) < registered.index(proposed[0].candidate)
