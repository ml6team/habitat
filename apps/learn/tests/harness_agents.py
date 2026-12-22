"""What the feature tests of the harness's agents share (design note 159, steps 3 to 5): models
whose provider is scripted, the asks control sends, a bench built from the attempt fixtures,
and an in-process `memory` server. Offline: no model and no network is called.

The module is the real `dspy.RLM`, and the interpreter the package's local CPython worker,
named explicitly: it is never the default (B159.39).
"""

import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import dspy
import litellm
from habitat_core.dataset import ClassCounts, Diagnosis
from habitat_core.domain import ModelEndpoint
from habitat_core.harness import HarnessProfile
from habitat_core.harness_asks import (
    Bench,
    ImplementAsk,
    LabAsk,
    LegalMove,
    PlanAsk,
    ReviewAsk,
    ServerAddress,
    TrackAsk,
)
from habitat_core.harness_loop import (
    ChangeSetInHand,
    DiagnosisInHand,
    LoopState,
    PlanInHand,
    legal_moves,
)
from habitat_core.harness_records import (
    AgentCaps,
    ArmCount,
    ImprovementPlan,
    LoopResult,
    PlannedChange,
)
from habitat_core.learning import AttemptRequest
from mcp import Client, types
from mcp.server.mcpserver import MCPServer
from pydantic import JsonValue

from habitat_learn.shell.agent import LocalInterpreterFactory

from .archives import ACTIVE, HARNESS, job
from .workshop_jobs import TOOLS

CLASS = "refunds issued without a lookup"
RECORD = "sha256:" + "d" * 64
PLAN_RECORD = "sha256:" + "e" * 64
POLICY = "An exchange needs the order's details first."
MODEL_WORDS = "a small open-weight model served locally"
Reply = Callable[[int, str], str]


def endpoint(role: str) -> ModelEndpoint:
    return ModelEndpoint(
        role=role, model="openai/scripted", base_url="http://x.invalid", governed=False
    )


RUNNER, READER, REFLECT = endpoint("lab.runner"), endpoint("lab.reader"), endpoint("reflect.gepa")


def action(reasoning: str, code: str) -> str:
    """One step of an agent, as DSPy's chat adapter reads it."""
    return (
        f"[[ ## note ## ]]\n{reasoning}\n\n"
        f"[[ ## code ## ]]\n```python\n{code}\n```\n\n[[ ## completed ## ]]"
    )


def fenced(text: str, language: str = "") -> str:
    return f"```{language}\n{text}\n```"


class ScriptedLM(dspy.BaseLM):  # type: ignore[misc]
    """A model whose provider is scripted: call n (from 1) answers `reply(n, prompt)`, or
    `replies[n - 1]` (the last one again once the script is spent), and reports 100 prompt
    tokens and 10 completion tokens. With no reply it cannot be reached."""

    def __init__(self, endpoint: ModelEndpoint, replies: tuple[str, ...] | Reply) -> None:
        super().__init__(model=endpoint.model, cache=False)
        self.replies = replies
        self.prompts: list[str] = []

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        if not self.replies:
            raise ConnectionError("the model cannot be reached")
        self.prompts.append(
            prompt
            if prompt is not None
            else "\n\n".join(str(message["content"]) for message in messages)
        )
        number = len(self.prompts)
        reply = (
            self.replies(number, self.prompts[-1])
            if callable(self.replies)
            else self.replies[min(number, len(self.replies)) - 1]
        )
        return litellm.ModelResponse(
            model=self.model,
            choices=[
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": reply},
                }
            ],
            usage=litellm.Usage(prompt_tokens=100, completion_tokens=10, total_tokens=110),
        )


def attempt_request(layer: str, modules: tuple[str, ...] = ("triage", "resolve")) -> AttemptRequest:
    """A layer's attempt request as control builds one: the class's learning visits as its
    failed episodes."""
    return AttemptRequest.model_validate(
        {
            "round": f"harness-s1-{layer}",
            "layer": layer,
            "attempt": 1,
            "agent": "ava",
            "surfaces": ("resolve", "triage", "playbook")
            if layer == "prompt"
            else ("settings", "code"),
            "context": ACTIVE,
            "profile": HarnessProfile(agent="ava", harness=HARNESS),
            "failures": (job("t1", "train", "fail"), job("t2", "train", "fail")),
            "reflection": REFLECT,
            "jobs_url": "http://jobs.invalid",
            "modules": modules,
            "tools": TOOLS,
        }
    )


def bench(
    layers: tuple[str, ...] = ("prompt", "harness"),
    leaks: tuple[str, ...] = (),
    modules: tuple[str, ...] = ("triage", "resolve"),
) -> Bench:
    return Bench(
        attempts={layer: attempt_request(layer, modules) for layer in layers},
        policy=POLICY,
        model=MODEL_WORDS,
        leaks=leaks,
    )


def the_diagnosis() -> Diagnosis:
    return Diagnosis(
        scope="department:retail",
        department="retail",
        agent="ava",
        failure_class=CLASS,
        class_query="SELECT case_id FROM cases WHERE outcome = 'failed'",
        cases=("case-1", "case-2"),
        cause="the agent refunds before it reads the order",
        lever="context",
        reason="the instructions never ask for the lookup",
        covers=12,
        refuted_by="failed cases where the lookup was made first",
    )


def the_plan() -> ImprovementPlan:
    return ImprovementPlan(
        diagnoses=(RECORD,),
        changes=(
            PlannedChange(lever="context", change="A lookup procedure for every exchange."),
            PlannedChange(lever="harness", change="Fewer steps, so a loop ends sooner."),
        ),
        predicts="the failed exchanges of the class pass",
        at_risk="exchanges that pass today with no lookup",
        trial_tasks=3,
    )


def plan_ask(
    *,
    servers: tuple[ServerAddress, ...] = (),
    caps: AgentCaps | None = None,
    held: Bench | None = None,
) -> PlanAsk:
    return PlanAsk(
        model=RUNNER,
        second_model=READER,
        servers=servers,
        caps=caps or AgentCaps(),
        experiment="harness-1",
        loop=2,
        agent="ava",
        department="retail",
        diagnosis=the_diagnosis(),
        record=RECORD,
        counts=ClassCounts(learning=12, learning_passed=3, held_out=9, held_out_passed=2),
        learning_cases=("case-1", "case-2", "case-3"),
        bench=held or bench(),
        earlier=("Learning loop 1: a rule for one decision, refused at its trial.",),
    )


def implement_ask(*, refused: str = "", **given: Any) -> ImplementAsk:
    return ImplementAsk.model_validate(
        {
            **plan_ask(**given).model_dump(),
            "plan": the_plan(),
            "plan_record": PLAN_RECORD,
            "refused": refused,
        }
    )


def track_ask(*, servers: tuple[ServerAddress, ...] = ()) -> TrackAsk:
    return TrackAsk(
        model=RUNNER,
        second_model=READER,
        servers=servers,
        experiment="harness-1",
        experiment_run=1,
        loop=2,
        agent="ava",
        department="retail",
        diagnosis=the_diagnosis(),
        record=RECORD,
        plan=the_plan(),
        change_lines=("instructions for resolve:", "+Look the order up before any change."),
        result=LoopResult(
            diagnosis=RECORD,
            plan=PLAN_RECORD,
            verdict="refused_at_trial",
            text="refused at its trial: passed 2 of 6 with the change, 3 of 6 without",
            trial_with=ArmCount(passed=2, played=6),
            trial_without=ArmCount(passed=3, played=6),
            seconds=540.0,
            tokens=81_000,
        ),
        figures={"loop_minutes": 9.0, "trial": {"with": "2 of 6", "without": "3 of 6"}},
    )


OTHER = "sha256:" + "a" * 64
GOALS = (
    "1. Raise task success across all agents.\n"
    "2. Raise your own learning rate. The first goal ranks above the second."
)
LAB_STRATEGY = "Diagnose before any plan. Rank diagnoses by the failed cases they select."
LEGAL = (
    LegalMove(move="review", arguments="record: a diagnosis or a plan", does="A review of it."),
    LegalMove(
        move="plan", arguments="diagnoses: one diagnosis", does="The performance agent's plan."
    ),
    LegalMove(move="end_experiment_run", arguments="reason", does="Ends the experiment run."),
    LegalMove(move="stop", arguments="reason"),
)
LAB_MOVES = ("1. observe: 48 tasks played, 31 passed", "2. diagnose: 2 diagnoses recorded")
POSITION = (
    "experiment run 2 of 3",
    "loops used: 1 of 3",
    "moves used: 2 of 12",
    "minutes to the deadline: 340",
)
LAB_RECORDS = (f"{RECORD}: diagnosis, {CLASS}", f"{OTHER}: diagnosis, late refunds")


CHANGE_SET = "sha256:" + "c" * 64
# A loop's state as control computes it (design note 160, stage C): the survey is made and
# `observe` used up; the first diagnosis can be planned for, the other has a plan, whose
# change set of this loop had a trial that did not favour it.
LAB_STATE = LoopState(
    experiment_run=2,
    loop=1,
    moves_used=2,
    first_move=False,
    surveyed=True,
    observes=2,
    diagnosed=True,
    agents=("ava", "kai"),
    diagnoses=(
        DiagnosisInHand(record=RECORD, statement=CLASS, agent="ava", candidate=True),
        DiagnosisInHand(
            record=OTHER, statement="late refunds", agent="kai", candidate=True, plan=PLAN_RECORD
        ),
    ),
    plans=(PlanInHand(record=PLAN_RECORD, diagnosis=OTHER, implemented=True),),
    change_sets=(
        ChangeSetInHand(
            record=CHANGE_SET, diagnosis=OTHER, plan=PLAN_RECORD, agent="kai", trial="not_favoured"
        ),
    ),
)
# What control posts with a `diagnose` beside its scope and its question, with no key: the
# diagnostic agent's servers, `memory` narrowed to `read` (B159.57), and its caps.
DIAGNOSE_FRAME: dict[str, JsonValue] = {
    "servers": [
        {"name": "interactions", "url": "http://gateway:3001/mcp"},
        {"name": "memory", "url": "http://gateway:3001/mcp", "tools": ["read"]},
    ],
    "caps": {"tokens": 200_000, "iterations": 20, "second_model_calls": 50},
}


def lab_ask(
    *,
    servers: tuple[ServerAddress, ...] = (),
    refused: str = "",
    strategy: str = LAB_STRATEGY,
    moves: tuple[str, ...] = LAB_MOVES,
    state: LoopState | None = None,
    asks: dict[str, dict[str, JsonValue]] | None = None,
) -> LabAsk:
    """A lab ask. With no `state` its legal moves are the four of `LEGAL`, by name alone;
    with one they are the state's, as control computes them."""
    return LabAsk(
        model=RUNNER,
        second_model=READER,
        servers=servers,
        caps=AgentCaps(iterations=6),
        experiment="harness-1",
        experiment_run=2,
        loop=4,
        goals=GOALS,
        strategy=strategy,
        strategy_version=2,
        position=POSITION,
        moves=moves,
        records=LAB_RECORDS,
        legal=LEGAL if state is None else legal_moves(state),
        refused=refused,
        state=state,
        asks=asks or {},
    )


def review_ask(
    *,
    servers: tuple[ServerAddress, ...] = (),
    strategy: str = "",
    others: tuple[str, ...] = (f"{OTHER}: late refunds",),
) -> ReviewAsk:
    return ReviewAsk(
        model=RUNNER,
        second_model=READER,
        servers=servers,
        experiment="harness-1",
        loop=4,
        record=RECORD,
        kind="diagnosis",
        content=the_diagnosis().model_dump(mode="json"),
        others=others,
        strategy=strategy,
    )


def _said(found: dict[str, Any]) -> types.CallToolResult:
    """A tool's answer as the stack's servers give it: JSON text, and nothing structured."""
    return types.CallToolResult(content=[types.TextContent(text=json.dumps(found))])


def _refusal(reason: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=f"Error: {reason}")], is_error=True)


@dataclass
class Memory:
    """An in-process `memory` server: the five tools of its writing address, answering as the
    stack's does: JSON text for what it did, and a tool error with its reason for a write it
    refuses."""

    entries: dict[tuple[str, str], int] = field(
        default_factory=lambda: dict[tuple[str, str], int]()
    )
    refuses: tuple[str, ...] = ()
    calls: list[tuple[str, dict[str, Any]]] = field(
        default_factory=lambda: list[tuple[str, dict[str, Any]]]()
    )

    def _write(self, tool: str, bank: str, entry: str, given: dict[str, Any]) -> Any:
        self.calls.append((tool, {"bank": bank, "entry": entry, **given}))
        if bank in self.refuses:
            return _refusal(f"the tracker may not write the bank {bank}")
        held = (bank, entry) in self.entries
        if tool == "remember" and held:
            return _refusal(f"the bank {bank} holds an entry {entry!r}: use edit")
        if tool == "edit" and not held:
            return _refusal(f"the bank {bank} holds no entry {entry!r}: use remember")
        self.entries[(bank, entry)] = self.entries.get((bank, entry), 0) + 1
        return _said(
            {
                "bank": bank,
                "entry": entry,
                "version": self.entries[(bank, entry)],
                "written_by": "tracker",
                "written_at": "2026-12-11T10:00:00+00:00",
            }
        )

    def server(self) -> MCPServer:
        served = MCPServer("memory")

        def read(
            bank: str, search: str = "", about: dict[str, Any] | None = None
        ) -> types.CallToolResult:
            """The current entries of a memory bank, newest first."""
            self.calls.append(("read", {"bank": bank, "search": search}))
            found = [{"bank": b, "entry": e, "version": v} for (b, e), v in self.entries.items()]
            return _said({"bank": bank, "entries": [f for f in found if f["bank"] == bank]})

        def remember(
            bank: str,
            entry: str,
            content: str,
            about: dict[str, Any] | None = None,
            from_record: str | None = None,
        ) -> types.CallToolResult:
            """Adds an entry to a bank, at version 1."""
            return self._write("remember", bank, entry, {"content": content, "about": about})

        def edit(
            bank: str, entry: str, content: str, about: dict[str, Any] | None = None
        ) -> types.CallToolResult:
            """A new version of an entry."""
            return self._write("edit", bank, entry, {"content": content, "about": about})

        def index(
            experiment_run: int | None = None, loop: int | None = None
        ) -> types.CallToolResult:
            """Adds the record's graded episodes to the index."""
            return _said({"episodes": 0, "rows": 0})

        def report(scope: dict[str, Any]) -> types.CallToolResult:
            """The scope's figures."""
            return _said({"scope": scope})

        for tool in (read, remember, edit, index, report):
            served.add_tool(tool, name=tool.__name__)
        return served

    def written(self) -> list[tuple[str, dict[str, Any]]]:
        return [call for call in self.calls if call[0] in ("remember", "edit")]


@dataclass
class Agents:
    """One scenario's stand-ins: the scripts per role, the models built from them, the module
    as it was built and called, and the in-process servers."""

    scripts: dict[str, tuple[str, ...] | Reply] = field(
        default_factory=lambda: dict[str, tuple[str, ...] | Reply]()
    )
    models: dict[str, ScriptedLM] = field(default_factory=lambda: dict[str, ScriptedLM]())
    endpoints: list[ModelEndpoint] = field(default_factory=lambda: list[ModelEndpoint]())
    served: dict[str, MCPServer] = field(default_factory=lambda: dict[str, MCPServer]())
    built: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    inputs: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    module: Any = None
    # The signature the module was built from: its instructions are the agent's.
    signature: Any = None

    def build(self, endpoint: ModelEndpoint) -> ScriptedLM:
        self.endpoints.append(endpoint)
        replies = self.scripts.get(endpoint.role, ("They were refunded before the lookup.",))
        self.models[endpoint.role] = ScriptedLM(endpoint, replies)
        return self.models[endpoint.role]

    def recorded(self, *args: Any, **kwargs: Any) -> Any:
        """The real module, with what it was built from and called with kept."""
        self.built = kwargs
        self.signature = args[0] if args else None
        self.module = module = dspy.RLM(*args, **kwargs)

        def call(**inputs: Any) -> Any:
            self.inputs = inputs
            return module(**inputs)

        call.generate_action = module.generate_action  # type: ignore[attr-defined]
        return call

    @asynccontextmanager
    async def connect(self, server: Any) -> AsyncGenerator[Any]:
        async with Client(self.served[server.name]) as client:
            yield client

    def options(self) -> dict[str, Any]:
        """What every agent's run takes in place of its models, module, servers and sandbox."""
        return {
            "build": self.build,
            "module": self.recorded,
            "connect": self.connect,
            "interpreter_factory": LocalInterpreterFactory(),
        }

    def main(self) -> ScriptedLM:
        return self.models[RUNNER.role]

    def tools(self) -> list[str]:
        return sorted(self.module.tools)


def address(name: str, *tools: str) -> ServerAddress:
    return ServerAddress(name=name, url=f"http://{name}.invalid/mcp", tools=tools)
