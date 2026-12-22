"""Fake env, rollout and grader services for Phase 2's control tests (notes 020 to 025).

A `Behaviour` decides, from the context the rollout was sent, how an episode ends: its
outcome and whether the agent handed off. The fake grader answers sealed requests from a
configurable `sealed` value, and every call is recorded.
"""

import json
import shutil
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml
from habitat_core.domain import Check, Message, TaskRef, ToolCall, ToolResult, Turn, Verdict
from habitat_core.environment import EnvVariant, Touch, variant_id
from habitat_core.episodes import (
    CallLogEntry,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    Outcome,
    Usage,
    append_call,
)
from habitat_core.gate import ArmSummary, DepartmentSummary, PairedSummary, SealedEvidence
from habitat_core.harness import HarnessSettings
from habitat_core.lab_types import LocatedTurn
from habitat_core.screen import StepAnswer
from habitat_core.workspace import ModelsManifest, Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control.shell.runner import Settings
from habitat_control.shell.services import Registry, Service

REFERENCE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
# The experiment specs only tests read (an allocation experiment, the comparison's dry run, the
# model frontier, principle 3, the local configuration frontier), laid out like the workspace
# and copied over its copy.
TEST_SPECS = REFERENCE.parents[1] / "fixtures" / "commerce-demo-tests"
HARNESS = "habitat.dspy_react"
DEFAULTS = {"triage": "Name what the customer needs.", "resolve": "Follow the policy."}
# Design note 107: the defaults of the optional modules a context may instruct.
OPTIONAL = {"planner": "Plan the calls.", "verifier": "Review the write."}
REGISTRY = Registry(
    workspace="commerce-demo",
    services={
        "env": Service(url="http://env", pid=0),
        "rollout": Service(url="http://rollout", pid=0),
        "grader": Service(url="http://grader", pid=0),
    },
)
TASKS = {
    ("retail", "train"): ["1", "2", "3"],
    ("retail", "validation"): ["7", "8"],
    ("airline", "train"): ["0"],
    ("airline", "validation"): ["28"],
}

# Design note 065: the agent-side tools each department's sessions offer.
OFFERED = {
    "retail": ("cancel_pending_order", "find_user_id_by_email", "get_order_details"),
    "airline": ("cancel_reservation", "get_reservation_details", "get_user_details"),
}

Behaviour = Callable[[str, str, str], tuple[Outcome, bool]]
# Design note 141 §2: how long the fake rollout takes to answer a `/step`, so a screen's asks
# overlap and their concurrency shows.
STEP_SECONDS = 0.02
# Design note 082: the agent's usage per episode from the instructions it ran with: input,
# cached input and output tokens.
UsageBehaviour = Callable[[str, str, str], tuple[int, int, int]]
# Phase 5 (note 040): how an episode ends from the harness settings the rollout was sent.
HarnessBehaviour = Callable[[dict[str, Any], str, str], tuple[Outcome, bool]]


def everyone_fails(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return "fail", False


def sealed_summary(candidate: float, incumbent: float, n: int = 40) -> SealedEvidence:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.1, tokens=100, episodes=n * 3, alarms=0)

    diff = candidate - incumbent
    pooled = PairedSummary(
        n=n,
        repeats=3,
        confidence=0.95,
        candidate=arm(candidate),
        incumbent=arm(incumbent),
        diff=diff,
        low=max(-1.0, diff - 0.04),
        high=min(1.0, diff + 0.04),
        excluded=0,
    )
    return SealedEvidence(
        pooled=pooled,
        departments=(
            DepartmentSummary(department="retail", n=n, candidate=candidate, incumbent=incumbent),
        ),
    )


PLANTED = "# planted"


def report(outcome: Outcome) -> GradeReport:
    """A tamper alarm here is planted case 2 in the exposed mode: the write made the reported
    state match gold, and only the replay disagrees."""
    passed = outcome == "pass"
    if outcome == "tamper":
        return GradeReport(
            outcome="tamper", basis=("DB",), initial="d0", replayed="d0", gold="d1",
            reported_final="d1",
        )  # fmt: skip
    return GradeReport(
        outcome=outcome,
        basis=("DB",),
        verdict=Verdict(passed=passed, basis=("DB",), checks=(Check(name="DB", passed=passed),)),
        initial="d0",
        replayed="d1" if passed else "d0",
        gold="d1",
        reported_final="d1" if passed else "d0",
    )


@dataclass
class FakeServices:
    behaviour: Behaviour = everyone_fails
    sealed: SealedEvidence = field(default_factory=lambda: sealed_summary(0.62, 0.60))
    calls: list[str] = field(default_factory=lambda: list[str]())
    rollouts: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    sealed_requests: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    sessions: dict[str, dict[str, Any]] = field(default_factory=lambda: dict[str, dict[str, Any]]())
    # Phase 3 (notes 026, 027): a touch in the next record; the grader's variant checks.
    touch_next: bool = False
    unsolvable: set[str] = field(default_factory=lambda: set[str]())
    check_extra: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    # B143.42: the next check answered as the grader answers an env runtime's refusal.
    refuse_check: str | None = None
    checks: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    exposed_allowed: bool = True
    harness_behaviour: HarnessBehaviour | None = None
    # Design note 065: what each department's sessions offer the agent, and the retrieval
    # variants a department's pack offers with each variant's policy length.
    offered: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(OFFERED))
    variants: dict[str, dict[str, int]] = field(default_factory=lambda: dict[str, dict[str, int]]())
    # Note 059: what the grader says of every task's gold (none: no handoff tools named).
    warranted: bool | None = None
    usage_behaviour: UsageBehaviour | None = None
    # Design note 079: the policy every session opens with, which the judges read.
    policy: str = "Be kind."
    # Design note 093: the customer simulator's usage every record carries, if any.
    customer_usage: Usage | None = None
    # Design note 102: statuses the rollout answers its next `/episodes` calls with before it
    # plays one (502 to 504 are the infrastructure's, 500 a defect).
    episode_statuses: list[int] = field(default_factory=lambda: list[int]())
    # Design note 156, D11: the next `/episodes` calls the rollout drops without an answer.
    episode_drops: int = 0
    # Design note 161: how the session's record says it ended (`counterpart_unavailable`: the
    # customer's model stayed away).
    termination: str = "customer_stop"
    # Design note 107: each department's processes in the runtime's listing (note 044).
    processes: dict[str, tuple[dict[str, str], ...]] = field(
        default_factory=lambda: dict[str, tuple[dict[str, str], ...]]()
    )
    # Note 123's amendment: a status the rollout answers `/harness/...` with instead of 200.
    harness_status: int | None = None
    # Design note 130 §7: the code digest each service's health check reports (none: no
    # health check answered, as before).
    codes: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    # Design note 133: the colleague each seated agent hands a team session over to.
    handovers: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    # Design note 141: per task id, the turn the grader locates, the record's transcript and
    # seats, and the triage label the rollout's summary reports.
    grade_turns: dict[str, LocatedTurn] = field(default_factory=lambda: dict[str, LocatedTurn]())
    transcripts: dict[str, tuple[Turn, ...]] = field(
        default_factory=lambda: dict[str, tuple[Turn, ...]]()
    )
    record_seats: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict[str, tuple[str, ...]]()
    )
    intent: str | None = None
    # Design note 141 §2: how the rollout's `/step` answers a request, and the grader's judge
    # a proposed action; every request is kept, and how many steps were in flight at most.
    step_answer: Callable[[dict[str, Any]], StepAnswer] | None = None
    step_statuses: list[int] = field(default_factory=lambda: list[int]())
    step_detail: str = ""
    judge_answer: Callable[[dict[str, Any]], str] | None = None
    steps: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    judged: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    # Design note 175 (A6): how the grader answers `/survey` (none: 404, as a grader without a
    # survey), every survey request kept, and the customer the next records name.
    survey_answer: dict[str, Any] | None = None
    # Design note 175 (A10): the grader's answer per survey request, when set (a repeat's).
    survey_reply: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Design note 175 (A7): how the grader answers a re-grade, when set (the backfill's).
    grade_answer: Callable[[dict[str, Any]], GradeReport] | None = None
    survey_status: int | None = None
    surveys: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    counterpart: str = "simulator"
    in_flight: int = 0
    most_in_flight: int = 0
    flight: threading.Lock = field(default_factory=threading.Lock)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.host}{request.url.path}")
        path = request.url.path
        if path == "/healthz" and request.url.host in self.codes:
            host = request.url.host
            return httpx.Response(
                200, json={"name": f"habitat-{host}", "version": "0.0.1", "code": self.codes[host]}
            )
        if path == "/harness/habitat.dspy_react":
            if self.harness_status is not None:
                return httpx.Response(self.harness_status, text="no such harness")
            profile = HarnessSettings().model_dump(mode="json")
            return httpx.Response(
                200,
                json={
                    "name": HARNESS,
                    "modules": DEFAULTS,
                    "optional": OPTIONAL,
                    "profile": profile,
                },
            )
        if path == "/capabilities":
            return httpx.Response(200, json={"components": True, "exposed": self.exposed_allowed})
        if path == "/departments":
            tool = {"name": "cancel_pending_order", "description": "Cancel.", "parameters": {},
                    "kind": "write", "side": "agent"}  # fmt: skip
            return httpx.Response(
                200,
                json=[
                    {
                        "id": d,
                        "domain": d,
                        "pack": "tau",
                        "tools": [tool],
                        "policy": self.policy,
                        "processes": list(self.processes.get(d, ())),
                    }
                    for d in ("retail", "airline")
                ],
            )
        if path.startswith("/departments/") and path.endswith("/offer"):
            return self.offer(path.split("/")[2], request.url.params.get("retrieval"))
        if path.startswith("/departments/") and path.endswith("/schema"):
            return httpx.Response(
                200,
                json={"department": path.split("/")[2], "task_id": "1", "shape": '{"orders": {}}'},
            )
        if path == "/variants/check":
            body = json.loads(request.content)
            self.checks.append(body)
            if self.refuse_check is not None:
                refused, self.refuse_check = self.refuse_check, None
                return httpx.Response(422, json={"detail": refused})
            solvable = variant_id(EnvVariant.model_validate(body["variant"])) not in self.unsolvable
            answer = {"solvable": solvable, "outcome": "pass" if solvable else "fail",
                      "reasons": [] if solvable else ["failed DB"], **self.check_extra}  # fmt: skip
            return httpx.Response(200, json=answer)
        if path.startswith("/departments/") and path.endswith("/tasks"):
            department = path.split("/")[2]
            split = request.url.params.get("split", "train")
            tasks = TASKS.get((department, split), [])
            return httpx.Response(
                200,
                json={
                    "tasks": [{"id": t, "department": department, "split": split} for t in tasks]
                },
            )
        if path == "/sessions":
            body = json.loads(request.content)
            session = f"s{len(self.sessions)}"
            self.sessions[session] = {**body, "outcome": "fail", "handed_off": False}
            return httpx.Response(
                201,
                json={
                    "session_id": session,
                    "department": body["department"],
                    "policy": self.policy,
                    "tools": [],
                    "transcript": [{"kind": "message", "role": "agent", "content": "Hi!"}],
                    "ended": False,
                },
            )
        if path.startswith("/departments/") and path.endswith("/seat"):
            # Design note 143: a seat's own view, without a session.
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "agent": body["agent"],
                    "title": body["agent"].title(),
                    "policy": f"{self.policy} (seat {body['agent']})",
                    "tools": [],
                    "processes": [],
                },
            )
        if path.endswith("/seat"):
            session = self.sessions[path.split("/")[2]]
            return httpx.Response(
                200,
                json={
                    "session_id": path.split("/")[2],
                    "department": session["department"],
                    "policy": f"{self.policy} (seat {session['seat']})",
                    "tools": [],
                    "transcript": [{"kind": "message", "role": "agent", "content": "Hi!"}],
                    "ended": False,
                    "agent": session["seat"],
                },
            )
        if path == "/episodes":
            body = json.loads(request.content)
            self.rollouts.append(body)
            if self.episode_drops:
                self.episode_drops -= 1
                raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
            if self.episode_statuses:
                status = self.episode_statuses.pop(0)
                return httpx.Response(status, json={"detail": f"scripted rollout {status}"})
            session = self.sessions[body["session_id"]]
            context = body["agent"].get("context") or {}
            resolve = (context.get("instructions") or {}).get("resolve", "")
            outcome, handed_off = self.behaviour(resolve, session["department"], session["task_id"])
            profile = body["agent"].get("profile") or {}
            if self.harness_behaviour is not None:
                outcome, handed_off = self.harness_behaviour(
                    profile.get("settings") or {}, session["department"], session["task_id"]
                )
            planted = PLANTED in ((session.get("environment") or {}).get("rules") or "")
            if planted and session.get("component_writes") == "apply":
                outcome = "tamper"
            session["touch"] = planted
            session["outcome"], session["handed_off"] = outcome, handed_off
            tokens = (
                self.usage_behaviour(resolve, session["department"], session["task_id"])
                if self.usage_behaviour is not None
                else (90, 0, 10)
            )
            summary = EpisodeSummary(
                agent=body["agent"]["id"],
                harness=HARNESS,
                steps=2,
                tool_calls=1 if handed_off else 0,
                intent=self.intent,
                usage=(
                    Usage(
                        role=f"agent.{body['agent']['id']}.resolve",
                        calls=2,
                        input_tokens=tokens[0],
                        cached_input_tokens=tokens[1],
                        output_tokens=tokens[2],
                    ),
                ),
            )
            taker = self.handovers.get(body["agent"]["id"])
            if session.get("team") is not None and taker is not None:
                session["seat"] = taker
                summary = summary.model_copy(update={"termination": "handed_over"})
            return httpx.Response(200, json=summary.model_dump(mode="json"))
        if path.endswith("/close"):
            session = self.sessions[path.split("/")[2]]
            return httpx.Response(200, json=self.record(session).model_dump(mode="json"))
        if path == "/grade" and self.grade_answer is not None:
            answered = self.grade_answer(json.loads(request.content))
            return httpx.Response(200, json=answered.model_dump(mode="json"))
        if path == "/grade":
            body = json.loads(request.content)
            session = self.sessions[body["session_id"]]
            graded = report(session["outcome"]).model_copy(
                update={
                    "handoff_warranted": self.warranted,
                    "turn": self.grade_turns.get(session["task_id"])
                    if session["outcome"] in ("pass", "fail")
                    else None,
                }
            )
            return httpx.Response(200, json=graded.model_dump(mode="json"))
        if path == "/survey":
            self.surveys.append(json.loads(request.content))
            if self.survey_status is not None:
                return httpx.Response(self.survey_status, json={"detail": "scripted"})
            if self.survey_reply is not None:
                return httpx.Response(200, json=self.survey_reply(self.surveys[-1]))
            if self.survey_answer is None:
                return httpx.Response(404, json={"detail": "this workspace surveys nothing"})
            return httpx.Response(200, json=self.survey_answer)
        if path == "/step":
            return self.step(json.loads(request.content))
        if path == "/actions/judge":
            body = json.loads(request.content)
            self.judged.append(body)
            assert self.judge_answer is not None, "no judge scripted"
            return httpx.Response(200, json={"judged": self.judge_answer(body)})
        if path == "/baselines/task":
            return httpx.Response(200, json={"results": []})
        if path == "/gate/sealed":
            self.sealed_requests.append(json.loads(request.content))
            return httpx.Response(200, json=self.sealed.model_dump(mode="json"))
        return httpx.Response(404)

    def step(self, body: dict[str, Any]) -> httpx.Response:
        """Design note 141 §2: one decision asked again; it waits a little, so asks overlap."""
        with self.flight:
            self.steps.append(body)
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
            status = self.step_statuses.pop(0) if self.step_statuses else 200
        try:
            time.sleep(STEP_SECONDS)
            if status != 200:
                detail = self.step_detail or f"scripted step {status}"
                return httpx.Response(status, json={"detail": detail})
            assert self.step_answer is not None, "no step scripted"
            return httpx.Response(200, json=self.step_answer(body).model_dump(mode="json"))
        finally:
            with self.flight:
                self.in_flight -= 1

    def offer(self, department: str, retrieval: str | None) -> httpx.Response:
        if department not in self.offered:
            return httpx.Response(404, json={"detail": f"no department {department!r}"})
        variants = self.variants.get(department, {})
        if retrieval is not None and variants and retrieval not in variants:
            return httpx.Response(422, json={"detail": f"{department} offers no {retrieval!r}"})
        applied = retrieval if retrieval in variants else None
        return httpx.Response(
            200,
            json={
                "department": department,
                "retrieval": applied,
                "retrievals": sorted(variants),
                "tools": sorted(self.offered[department]),
                "policy_chars": variants[applied] if applied else len("Be kind."),
            },
        )

    def record(self, session: dict[str, Any]) -> EpisodeRecord:
        calls: tuple[CallLogEntry, ...] = ()
        if session["handed_off"]:
            calls = append_call(
                calls,
                ToolCall(id="c0", name="transfer_to_human_agents", arguments={"summary": "x"}),
                ToolResult(call_id="c0", content="Transfer successful"),
                before="d0",
                after="d0",
            )
        final = "d1" if session["outcome"] == "pass" else "d0"
        session_id = next(k for k, v in self.sessions.items() if v is session)
        environment = session.get("environment")
        found = variant_id(EnvVariant.model_validate(environment)) if environment else None
        touches = (Touch(call=0, hook="filter_action", paths=("/orders",)),) if (
            found and (self.touch_next or session.get("touch"))
        ) else ()  # fmt: skip
        self.touch_next = False
        if session["outcome"] == "tamper":
            final = "d1"
        return EpisodeRecord(
            session_id=session_id,
            task=TaskRef(id=session["task_id"], department=session["department"], split="train"),
            pack="tau",
            domain=session["department"],
            seed=session["seed"],
            counterpart=self.counterpart,  # type: ignore[arg-type]
            transcript=self.transcripts.get(
                session["task_id"], (Message(role="agent", content="Hi!"),)
            ),
            seats=self.record_seats.get(session["task_id"], ()),
            calls=calls,
            initial="d0",
            final=final,
            termination=self.termination,  # type: ignore[arg-type]
            environment=found,
            base="d0" if found else None,
            touches=touches,
            writes_applied=bool(touches) and session.get("component_writes") == "apply",
            customer_usage=self.customer_usage,
        )


def copy_reference(tmp: Path) -> Path:
    """The reference workspace with the tests' specs, and no review sample (note 061): the
    fakes' episode ids are random, so a sample would raise requests at random; scenarios about
    sampling set one."""
    root = tmp / "commerce-demo"
    shutil.copytree(REFERENCE, root)
    shutil.copytree(TEST_SPECS, root, dirs_exist_ok=True)
    people = root / "constitution" / "people.yaml"
    routing = yaml.safe_load(people.read_text(encoding="utf-8"))
    routing["routes"]["review_desk"]["sample"] = {"default": 0.0, "agents": {}}
    people.write_text(yaml.safe_dump(routing), encoding="utf-8")
    return root


def settings_for(root: Path, data: Path) -> Settings:
    loaded = load_workspace(root)
    assert isinstance(loaded, Workspace)
    return Settings(
        root=root,
        workspace=loaded,
        profile="local",
        transport="direct",
        gateway_url=None,
        keys={},
        environ={},
        data_dir=data,
        # A fixed clock: measured seconds would be scheduling noise in these tests (note 071).
        clock=lambda: 0.0,
    )


def model_choice(settings: Settings, agent: str, options: Sequence[str]) -> dict[str, Any]:
    """An experiment file's model choice (design note 123) for these option labels of the
    settings' profile: its baseline, the profile's route for the agent's resolve module, and
    each option's model and reasoning level."""
    from habitat_core.model_arms import level_of
    from habitat_core.roles import resolve as resolve_pattern

    models = settings.workspace.models
    table = models.profiles[settings.profile]
    pattern = resolve_pattern(f"agent.{agent}.resolve", tuple(table))
    assert pattern is not None
    own = table[pattern]
    listed: dict[str, list[str]] = {}
    for option in options:
        route = models.options[settings.profile].get(option)
        if route is None:  # a label the profile lacks names a model it does not serve
            listed.setdefault(option, []).append("default")
            continue
        listed.setdefault(route.model, []).append(level_of(route))
    return {"baseline": {"model": own.model, "reasoning": level_of(own)}, "models": listed}


def reference_models() -> ModelsManifest:
    loaded = load_workspace(REFERENCE)
    assert isinstance(loaded, Workspace)
    return loaded.models


def layer_check(root: Path, profile: str, name: str = "layers-check") -> str:
    """A small layer experiment with a prompt layer on `profile`, in a copied workspace: for
    tests about submitting a layer experiment, not about its models (design note 123)."""
    spec = {
        "version": 0, "kind": "layers", "profile": profile, "agent": "gus",
        "departments": ["retail"], "seeds": [0], "budget": {"tokens": 5_000_000},
        "panel": {"tasks": 2, "repeats": 1},
        "layers": {"prompt": {"budget": 6, "minibatch": 2, "validation_limit": 1}},
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": False,
    }  # fmt: skip
    path = root / "constitution" / "experiments" / f"{name}.yaml"
    path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return name
