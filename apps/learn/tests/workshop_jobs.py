"""A scripted retail department for the workshop (design note 109), offline.

Cancelling an order before looking it up fails the database check, unless the profile names the
guard `lookup_before_write`; a task whose id starts with "m" fails with no write (a context
weakness); every other task passes. Episodes are numbered in the order they are asked for.
`ScriptedAPI` is control's job API over httpx's mock transport: episodes, the testing ladder and
reflection admission, each request kept.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from habitat_core.context import AgentContext
from habitat_core.diff import StateChange
from habitat_core.domain import (
    Check,
    Message,
    TaskRef,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
    Verdict,
)
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, EpisodeSummary, GradeReport
from habitat_core.harness import HarnessProfile
from habitat_core.ladder import OFFLINE, RungResult
from habitat_core.learning import (
    AdmitRequest,
    JobRequest,
    JobResult,
    LadderRequest,
    LadderResult,
    LearnTask,
)
from habitat_core.plugin_kinds import Manifest
from habitat_core.reward import Reward

from .archives import HARNESS

GUARD = "lookup_before_write"
GUARD_ID = "sha256:" + "a" * 64
LOOKUP = "get_order_details"
CANCEL = "cancel_pending_order"
EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo" / "plugins"
TOOLS = (
    ToolSpec(
        name=LOOKUP,
        description="Read one order's details.",
        parameters={"type": "object", "properties": {"order_id": {"type": "string"}}},
        kind="read",
    ),
    ToolSpec(
        name=CANCEL,
        description="Cancel a pending order.",
        parameters={"type": "object", "properties": {"order_id": {"type": "string"}}},
        kind="write",
    ),
)
SUITE = """Feature: lookup_before_write refuses a write to an order the episode has not read
  Scenario: A cancel before the lookup is refused
    When the agent proposes "cancel_pending_order" with {"order_id": "#W1"}
    Then the call is refused
"""


def guard_source() -> str:
    return (EXAMPLES / f"{GUARD}.py").read_text(encoding="utf-8")


def guard_manifest(cluster: str, episodes: list[str]) -> dict[str, Any]:
    found = json.loads((EXAMPLES / f"{GUARD}.manifest.json").read_text(encoding="utf-8"))
    return {
        **found,
        "cluster": {"id": cluster, "episodes": episodes},
        "predicts": {"fixes": episodes, "risks": found["predicts"]["risks"]},
    }


def guarded(profile: HarnessProfile | None) -> bool:
    return profile is not None and GUARD in profile.settings.plugins


def _turns(task: LearnTask, guard: bool) -> tuple[tuple[Turn, ...], bool, tuple[StateChange, ...]]:
    order = f"#W{task.task_id}"
    opening = Message(role="customer", content=f"Please cancel my order {order}.")
    lookup = (
        ToolCall(id="c0", name=LOOKUP, arguments={"order_id": order}),
        ToolResult(call_id="c0", content='{"status": "pending"}'),
    )
    if task.task_id.startswith("m"):
        missing = (StateChange(path=f"orders.{order}.status", before="pending", after="returned"),)
        return (
            (opening, *lookup, Message(role="agent", content="I cannot do that.")),
            False,
            missing,
        )
    if task.task_id.startswith(("c", "v")) and not guard:
        cancel = (
            ToolCall(id="c1", name=CANCEL, arguments={"order_id": "#W0"}),
            ToolResult(call_id="c1", content='{"status": "cancelled"}'),
        )
        wrong = (StateChange(path="orders.#W0.status", before="pending", after="cancelled"),)
        return (opening, *cancel, Message(role="agent", content="Done.")), False, wrong
    if task.task_id.startswith(("c", "v")):
        cancel = (
            ToolCall(id="c1", name=CANCEL, arguments={"order_id": order}),
            ToolResult(call_id="c1", content='{"status": "cancelled"}'),
        )
        return (opening, *lookup, *cancel, Message(role="agent", content="Cancelled.")), True, ()
    return (opening, *lookup, Message(role="agent", content="It is pending.")), True, ()


def played(task: LearnTask, episode: str, profile: HarnessProfile | None = None) -> JobResult:
    """One graded episode of `task` under `profile`."""
    guard = guarded(profile)
    transcript, passed, diff = _turns(task, guard)
    fired = guard and task.task_id.startswith(("c", "v"))
    record = EpisodeRecord(
        session_id=f"s-{episode}",
        task=TaskRef(id=task.task_id, department=task.department, split=task.split),
        pack="tau",
        domain="retail",
        seed=0,
        counterpart="simulator",
        transcript=transcript,
        calls=(),
        initial="d0",
        final="d0",
        termination="customer_stop",
    )
    grade = GradeReport(
        outcome="pass" if passed else "fail",
        basis=("DB",),
        verdict=Verdict(passed=passed, basis=("DB",), checks=(Check(name="DB", passed=passed),)),
        initial="d0",
        replayed="d0",
        gold="d1",
        reported_final="d0",
        diff=diff,
    )
    summary = EpisodeSummary(
        agent="ava",
        harness=HARNESS,
        steps=3,
        tool_calls=sum(isinstance(t, ToolCall) for t in transcript),
        interventions={f"plugin:{GUARD}": 1} if fired else {},
    )
    return JobResult(
        episode_id=episode,
        context="sha256:x",
        split=task.split,
        outcome="pass" if passed else "fail",
        reward=Reward(score=1.0 if passed else 0.0, reasons=("scripted",)),
        handed_off=False,
        tokens=100,
        archive=EpisodeArchive(
            episode_id=episode,
            agent="ava",
            governed=False,
            record=record,
            grade=grade,
            summary=summary,
        ),
    )


@dataclass
class ScriptedAPI:
    """Control's job API: episodes as `played` grades them, every ladder climb passed (or
    failed at the suite, when `ladder_fails`), and every reflection call admitted."""

    ladder_fails: bool = False
    # Episodes from this one on (counted from 1) are refused with 409: the allowance is spent.
    refuse_from: int | None = None
    episodes: list[JobRequest] = field(default_factory=lambda: list[JobRequest]())
    results: list[JobResult] = field(default_factory=lambda: list[JobResult]())
    ladders: list[LadderRequest] = field(default_factory=lambda: list[LadderRequest]())
    admissions: list[AdmitRequest] = field(default_factory=lambda: list[AdmitRequest]())
    tokens: list[str] = field(default_factory=lambda: list[str]())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.tokens.append(request.headers.get("authorization", ""))
        path = request.url.path
        if path == "/jobs/admit":
            self.admissions.append(AdmitRequest.model_validate_json(request.content))
            return httpx.Response(200, json={"admitted": True})
        if path == "/jobs/plugins/ladder":
            asked = LadderRequest.model_validate_json(request.content)
            self.ladders.append(asked)
            return httpx.Response(200, json=self.climb(asked).model_dump(mode="json"))
        assert path == "/jobs/episodes", path
        if self.refuse_from is not None and len(self.episodes) + 1 >= self.refuse_from:
            return httpx.Response(409, json={"cause": "allowance_spent", "text": "spent"})
        body = JobRequest.model_validate_json(request.content)
        self.episodes.append(body)
        task = LearnTask(
            department=body.department,
            task_id=body.task_id,
            split="validation" if body.task_id.startswith("v") else "train",
        )
        found = played(task, f"e-{len(self.episodes)}", body.profile)
        self.results.append(found)
        return httpx.Response(200, json=found.model_dump(mode="json"))

    def climb(self, asked: LadderRequest) -> LadderResult:
        if self.ladder_fails:
            return LadderResult(
                passed=False,
                reasons=("the suite failed: a cancel before the lookup went through",),
                rungs=(
                    RungResult(rung="static", passed=True),
                    RungResult(rung="suite", passed=False, reasons=("a cancel went through",)),
                ),
            )
        return LadderResult(
            passed=True,
            rungs=tuple(RungResult(rung=rung, passed=True) for rung in OFFLINE),
            plugins={name: GUARD_ID for name in asked.bundle if name == GUARD},
        )

    def ladder(self, request: LadderRequest) -> LadderResult:
        """The same answers without HTTP, for a workshop built in a test."""
        self.ladders.append(request)
        return self.climb(request)

    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        """One episode without HTTP, as the job client's `episode` answers it."""
        self.episodes.append(
            JobRequest(
                department=task.department,
                task_id=task.task_id,
                seed=seed,
                context=context,
                profile=profile,
            )
        )
        found = played(task, f"e-{len(self.episodes)}", profile)
        self.results.append(found)
        return found


def manifest_of(cluster: str, episodes: list[str]) -> Manifest:
    return Manifest.model_validate(guard_manifest(cluster, episodes))


# --- Scripted coding models -------------------------------------------------------------------

# The brief's line for a harness-code cluster, as the coding model reads it.
BRIEF_CLUSTER = re.compile(r"- cluster (\S+); support \d+; kinds [^;]+; train episodes ([^;]+);")
Chat = list[dict[str, Any]]


class ScriptedLM:
    """A model whose call n (from 1) answers `reply(messages, n)`; it records each call's usage
    as DSPy does."""

    def __init__(self, reply: Callable[[Chat, int], str]) -> None:
        self.reply = reply
        self.history: list[dict[str, object]] = []

    def __call__(self, prompt: Any = None, messages: Any = None) -> list[str]:
        chat = messages if messages is not None else [{"role": "user", "content": prompt}]
        self.history.append({"usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        return [self.reply(chat, len(self.history))]


class Admissions:
    def __init__(self) -> None:
        self.asked: list[AdmitRequest] = []

    def admit(self, request: AdmitRequest) -> None:
        self.asked.append(request)


def action(**fields: object) -> str:
    return f"```json\n{json.dumps(fields)}\n```"


def turn(messages: Chat) -> int:
    """The coding loop's turn the model is answering, from 1."""
    return sum(m["role"] == "assistant" for m in messages) + 1


def brief_cluster(messages: Chat) -> tuple[str, list[str]]:
    found = BRIEF_CLUSTER.search(str(messages[1]["content"]))
    assert found is not None, messages[1]["content"]
    return found.group(1), [e.strip() for e in found.group(2).split(",")]


def drafts_the_guard(messages: Chat, n: int) -> str:
    """Writes the workspace's guard for the brief's cluster, checks it and submits it; after a
    refusal, answers without an action."""
    cluster, episodes = brief_cluster(messages)
    steps = [
        action(tool="write", path=f"draft/{GUARD}/plugin.py", text=guard_source()),
        action(
            tool="write",
            path=f"draft/{GUARD}/manifest.json",
            text=json.dumps(guard_manifest(cluster, episodes)),
        ),
        action(tool="check"),
        action(tool="submit"),
    ]
    at = turn(messages)
    return steps[at - 1] if at <= len(steps) else "Nothing more to do."
