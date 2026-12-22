"""Design note 156 (B156.21): an attempt request names the agent's departments.

`-5`'s learning loop 6 of 25 Nov 2026: Gus at the Shop had no located failure, so its learners
were asked on the efficiency route (B144.33) with no failed episode; the curator read "the
agent's departments: none", and every playbook item it scoped was dropped as not the agent's."""

import dataclasses
from pathlib import Path

from habitat_core.context import context_id
from habitat_core.lab_types import LabConfig

from habitat_control.shell.lab import AttemptAsk
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import LearnService, service_attempt, service_plan
from habitat_control.shell.runner import ensure_run, resolve_context

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for
from .test_quick_scan_stack import RUN, FakeLearn, write_spec

EARLIER = "exp-layers-phased-layers-earlier"


def test_b15621_an_attempt_request_names_the_agents_departments(tmp_path: Path) -> None:
    root = copy_reference(tmp_path)
    settings = dataclasses.replace(settings_for(root, tmp_path / "runs"), judges=None)
    fakes = FakeServices()
    learn = FakeLearn()

    def service(round_id: str) -> LearnService:
        return LearnService(
            url="http://learn", round_id=round_id, client=learn.client, retries=(0.0,),
            poll=0.0, sleep=lambda _: None,
        )  # fmt: skip

    with fakes.client() as http:
        earlier = ensure_run(settings, EARLIER, 0)
        start = resolve_context(settings, REGISTRY, earlier, "gus", http)
    assert start is not None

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
    executor.attempt(
        AttemptAsk(
            layer="prompt", step=1, attempt=1, of=1,
            incumbent=LabConfig(context=context_id(start)), diagnosed=None,
        )
    )  # fmt: skip

    assert len(learn.attempts) == 1
    assert learn.attempts[0].departments == ("retail",)
