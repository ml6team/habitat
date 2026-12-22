"""A phased learning loop on the stack executor (design note 138), offline: fake env, rollout
and grader, a learn service that answers the planner and the attempt over its round protocol,
and the candidate the attempt made served by any run's artefact route (B136.1)."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi.testclient import TestClient
from habitat_core.context import PlaybookItem, Scope
from habitat_core.episodes import Outcome
from habitat_core.events import (
    AttemptProposed,
    CandidateProposed,
    EpisodeStarted,
    LabStepped,
    Log,
    LoopPlanned,
    PhaseDiagnosed,
    PhaseFinished,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.lab_types import Analysis
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    PlanRequest,
    PlanResult,
    RoundStart,
)
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control.api import create_app
from habitat_control.shell.lab import LabRunner, LoadedLab, load_layers, spec_file
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import LearnService, service_attempt, service_plan
from habitat_control.shell.runner import artefact_store, ensure_run

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

SPEC = "layers-phased"
RUN = f"exp-{SPEC}-layers-s0"
BETTER = "Follow the policy. Quote order ids with their #."


def passes_with_better(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    del department, task
    return ("pass" if resolve == BETTER else "fail"), False


class FakeLearn:
    """The learn service's round protocol: the planner answers a plan, the attempt the new
    resolve instructions (with `items`, attempt n also adds the playbook item `items[n - 1]`);
    every request is kept."""

    def __init__(self, items: tuple[str, ...] = ()) -> None:
        self.plans: list[PlanRequest] = []
        self.attempts: list[AttemptRequest] = []
        self.items = items

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        round_id = request.url.path.rsplit("/", 1)[-1]
        start = RoundStart.model_validate(json.loads(request.content))
        if start.command == "plan":
            self.plans.append(PlanRequest.model_validate(start.request))
            result: Any = PlanResult(
                summary="Rewrite resolve to quote order ids.",
                focus="orders quoted without their #",
                hypotheses=("quote order ids with their #",),
            )
        else:
            asked = AttemptRequest.model_validate(start.request)
            self.attempts.append(asked)
            item = self.items[asked.attempt - 1] if len(self.items) >= asked.attempt else None
            playbook = (
                (
                    *asked.context.playbook,
                    PlaybookItem(
                        id="p1", type="strategy", scope=Scope(department="retail"), text=item,
                        source="reflection", episodes=("e1",),
                    ),
                )
                if item is not None
                else None
            )  # fmt: skip
            result = AttemptResult(
                analysis=Analysis(
                    pattern="the agent drops the # of order ids",
                    evidence=tuple(f.episode_id for f in asked.failures[:1]),
                    surface="resolve",
                    aim="quote order ids with their # so lookups succeed",
                ),
                surface="resolve",
                instructions={"resolve": BETTER},
                playbook=playbook,
                lines=("resolve: quote order ids with their #",),
            )
        body = {
            "round": round_id, "command": start.command, "state": "succeeded", "attempt": "a",
            "result": result.model_dump(mode="json"), "reason": "",
        }  # fmt: skip
        return httpx.Response(200, json=body)


def write_spec(root: Path, validate: bool = False) -> LoadedLab:
    spec = {
        "version": 0, "kind": "layers", "profile": "local", "agent": "gus",
        "departments": ["retail"], "seeds": [0], "budget": {"tokens": 50_000_000},
        "panel": {"tasks": 2, "repeats": 1},
        "layers": {"prompt": {"budget": 8, "minibatch": 2, "validation_limit": 1,
                              "components": ["resolve"], "attempts": 2}},
        "policy": {"schedule": "phases", "diagnose": 3, "promote_probability": 0.6,
                   **({"validate": True} if validate else {})},
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": False,
    }  # fmt: skip
    path = spec_file(root, "constitution", SPEC)
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    workspace = load_workspace(root)
    assert isinstance(workspace, Workspace), workspace
    found = load_layers(path, SPEC, models=workspace.models, profile="local")
    assert isinstance(found, LoadedLab), found
    return found


def run_loop(
    tmp: Path, items: tuple[str, ...] = (), *, validate: bool = False
) -> tuple[Any, Log, FakeLearn, Any]:
    root = copy_reference(tmp)
    data = tmp / "runs"
    settings = dataclasses.replace(settings_for(root, data), judges=None)
    fakes = FakeServices()
    fakes.behaviour = passes_with_better
    learn = FakeLearn(items)

    def service(round_id: str) -> LearnService:
        return LearnService(
            url="http://learn", round_id=round_id, client=learn.client, retries=(0.0,),
            poll=0.0, sleep=lambda _: None,
        )  # fmt: skip

    learners = LabLearners(
        context=lambda _: None,  # type: ignore[arg-type,return-value]
        harness=lambda _: None,  # type: ignore[arg-type,return-value]
        searcher=None,  # type: ignore[arg-type]
        planner=lambda round_id: service_plan(service(round_id)),
        attempter=lambda round_id: service_attempt(service(round_id)),
    )
    loaded = write_spec(root, validate)
    executor = StackExecutor(
        settings=settings, services=REGISTRY, run_id=RUN, spec=loaded.spec, seed=0,
        learners=learners, client=fakes.client,
    )  # fmt: skip
    LabRunner(store=ensure_run(settings, RUN, 0), loaded=loaded, seed=0, executor=executor).run()
    path = data / RUN / "events.jsonl"
    found = load(path.read_text())
    assert isinstance(found, Loaded), found
    return settings, found.log, learn, fakes


def test_a_prompt_phase_on_the_stack(tmp_path: Path) -> None:
    """B138.11, B138.14: the diagnosis plays train tasks, the planner reads the dossier, the
    attempt reads the diagnosis's failures and its candidate is registered and played."""
    _, log, learn, _ = run_loop(tmp_path)
    diagnosed = next(e.payload for e in log if isinstance(e.payload, PhaseDiagnosed))
    assert isinstance(diagnosed, PhaseDiagnosed)
    assert len(diagnosed.runs) == 3
    started = [
        e.payload
        for e in log
        if isinstance(e.payload, EpisodeStarted) and e.payload.split == "train"
    ]
    assert len(started) == 3
    assert learn.plans
    assert any("Baseline condition" in line for line in learn.plans[0].dossier)
    assert learn.attempts
    asked = learn.attempts[0]
    assert asked.surfaces == ("resolve",)
    assert len(asked.failures) == 3
    assert asked.hypothesis == "quote order ids with their #"
    planned = next(e.payload for e in log if isinstance(e.payload, LoopPlanned))
    assert isinstance(planned, LoopPlanned)
    assert planned.source == "planner"
    proposed = next(e.payload for e in log if isinstance(e.payload, AttemptProposed))
    assert isinstance(proposed, AttemptProposed)
    assert proposed.candidate is not None
    assert proposed.aim == "quote order ids with their # so lookups succeed"
    steps = [e.payload for e in log if isinstance(e.payload, LabStepped)]
    attempt = next(s for s in steps if s.layer == "prompt")
    assert attempt.candidate == proposed.candidate
    assert attempt.runs
    finished = next(e.payload for e in log if isinstance(e.payload, PhaseFinished))
    assert isinstance(finished, PhaseFinished)
    assert finished.layer == "prompt"


def test_an_attempts_candidate_opens_from_any_run(tmp_path: Path) -> None:
    """B136.1: the attempt's context is served with its parent by its run's name; a run not in
    the data volume, or an artefact that run never registered, is 404."""
    settings, log, _, _ = run_loop(tmp_path)
    proposed = next(e.payload for e in log if isinstance(e.payload, AttemptProposed))
    assert isinstance(proposed, AttemptProposed)
    assert proposed.candidate is not None
    candidate = proposed.candidate.context
    logs = {RUN: log}
    app = create_app((), web_dir=None, artefacts=artefact_store(settings), run_log=logs.get)
    client = TestClient(app)
    found = client.get(f"/api/artefacts/{candidate}", params={"run": RUN})
    assert found.status_code == 200, found.text
    assert found.json()["kind"] == "context"
    assert found.json()["parents"] == [proposed.parent.context]
    elsewhere = client.get(f"/api/artefacts/{candidate}", params={"run": "no-such-run"})
    assert elsewhere.status_code == 404
    assert client.get(f"/api/artefacts/{candidate}").status_code == 404
    stranger = "sha256:" + "0" * 64
    assert client.get(f"/api/artefacts/{stranger}", params={"run": RUN}).status_code == 404


def test_two_positive_branches_are_combined_and_validated_on_the_stack(tmp_path: Path) -> None:
    """B139.11, B139.12, B139.15: both attempts are positive; their contexts are combined (the
    larger gain's resolve instructions, both playbook items), registered with the start as
    parent by the improver `validation`, played against the start's outcomes and adopted."""
    settings, log, _, _ = run_loop(
        tmp_path, ("Check the order is delivered.", "Ask for the new item ids."), validate=True
    )
    steps = [e.payload for e in log if isinstance(e.payload, LabStepped)]
    branches = [s for s in steps if s.layer == "prompt" and s.phase == "planned"]
    assert [s.outcome for s in branches] == ["positive", "positive"], [s.reasons for s in branches]
    validation = next(s for s in steps if s.phase == "validate")
    assert validation.combines == tuple(s.step for s in branches)
    assert validation.outcome == "promoted", validation.reasons
    assert validation.candidate is not None
    proposed = next(
        e.payload
        for e in log
        if isinstance(e.payload, CandidateProposed) and e.payload.improver == "validation"
    )
    assert isinstance(proposed, CandidateProposed)
    assert proposed.candidate == validation.candidate.context
    assert proposed.parent == branches[0].incumbent.context
    from habitat_control.shell.artefacts import get_context

    combined = get_context(artefact_store(settings), validation.candidate.context)
    assert [i.text for i in combined.playbook] == [
        "Check the order is delivered.",
        "Ask for the new item ids.",
    ]
    assert len({i.id for i in combined.playbook}) == 2
    assert combined.instructions["resolve"] == BETTER
    finished = next(e.payload for e in log if isinstance(e.payload, PhaseFinished))
    assert isinstance(finished, PhaseFinished)
    assert finished.adopted_by == validation.step
