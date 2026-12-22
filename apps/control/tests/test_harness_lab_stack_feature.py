"""Step definitions for features/harness_lab_stack.feature (design note 159, steps 4 and 5:
the lab agent's port on the stack). Offline: step 3's stack executor on the journey fakes,
its spec given a lab agent, a learn service that records what it is asked, and the `memory`
server's tools as a function of the test."""

import dataclasses
import json
from typing import Any

from habitat_core.harness_asks import (
    ImplementAsk,
    LabAsk,
    LegalMove,
    PlanAsk,
    ReviewAsk,
    TrackAsk,
)
from habitat_core.harness_loop import GOALS, LoopState
from habitat_core.harness_records import LoopResult
from habitat_core.lab import LabAgentSpec
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell import lab_stack_harness as port
from habitat_control.shell.agents import agent_tag
from habitat_control.shell.lab_harness import (
    ChangeAsk,
    ChooseAsk,
    DiagnoseAsk,
    RememberAsk,
    ReviewQuery,
    TrackQuery,
)

from . import test_harness_stack_feature as stack
from .test_harness_stack_feature import (
    NAME,
    USAGE,
    Ctx,
    _diagnosis,  # pyright: ignore[reportPrivateUsage]
    _whole,  # pyright: ignore[reportPrivateUsage]
    ctx,  # noqa: F401  (the fixture)  # pyright: ignore[reportUnusedImport]
)

scenarios("harness_lab_stack.feature")

WRITING = "http://dataset-memory:8080/mcp/tracker"
LAB_ADDRESS = "http://dataset-memory:8080/mcp/lab"
LIKE = ("playbook: + look the record up before a write",)
# What the test's `memory` server was called with, and how it answers.
CALLS: list[tuple[str, str, dict[str, Any]]] = []
MEMORY: dict[str, Any] = {"held": False, "down": False}


def _memory(url: str, tool: str, arguments: Any) -> dict[str, object]:
    CALLS.append((url, tool, dict(arguments)))
    if MEMORY["down"]:
        raise RuntimeError("the connection was refused")
    if tool == "remember" and MEMORY["held"]:
        raise RuntimeError(
            "the bank lab_agent holds an entry 'strategy': use edit to write its new version"
        )
    return {
        "bank": arguments["bank"], "entry": arguments["entry"],
        "version": 3 if tool == "edit" else 1, "written_by": "tracker",
    }  # fmt: skip


@given(
    "the stack executor of a harness experiment on fake services, with Dev's survey of tasks 0 "
    "and 5 played"
)
def surveyed(ctx: Ctx) -> None:  # noqa: F811
    stack.surveyed(ctx)


@given("the experiment's spec names a lab agent")
def lab_spec(ctx: Ctx) -> None:  # noqa: F811
    CALLS.clear()
    MEMORY.update(held=False, down=False)
    spec = ctx.executor.spec
    assert spec.harness is not None
    harness = spec.harness.model_copy(
        update={"lab": LabAgentSpec(max_loops=1, max_experiment_runs=1)}
    )
    ports = ctx.executor.harness_ports
    assert ports is not None
    ctx.executor = dataclasses.replace(
        ctx.executor, spec=spec.model_copy(update={"harness": harness}),
        harness_ports=dataclasses.replace(ports, memory=_memory),
    )  # fmt: skip
    ctx.answers["/lab"] = {
        "move": "plan", "arguments": {"diagnoses": ["829185a15588"]},
        "reason": "the diagnosis selects the most failed held-out cases",
        "iterations": 3, "second_model_calls": 1, "usage": USAGE, "error": None,
    }  # fmt: skip
    ctx.answers["/review"] = {
        "verdict": "duplicate", "duplicate_of": "sha256:other", "reasons": "the same cases",
        "iterations": 4, "second_model_calls": 0, "usage": USAGE, "error": None,
    }  # fmt: skip


# --- The servers ---------------------------------------------------------------------------------


@then(
    "the lab agent is given interactions, traces, metrics and memory at the lab agent's "
    "address with read alone"
)
def lab_servers() -> None:
    found = port.agent_servers({}, port.LAB)
    assert [s.name for s in found] == ["interactions", "traces", "metrics", "memory"]
    assert (found[-1].url, found[-1].tools) == (LAB_ADDRESS, ("read",))


@then("no other agent is given the lab agent's address")
def others() -> None:
    for agent in (port.DIAGNOSE, port.REVIEW, port.PLAN, port.IMPLEMENT, port.TRACK):
        assert LAB_ADDRESS not in [s.url for s in port.agent_servers({}, agent)]
    assert port.agent_servers({}, port.REVIEW) == port.agent_servers({}, port.DIAGNOSE)


@then("the lab agent's address is the environment's when it names it")
def named() -> None:
    environ = {"HABITAT_MEMORY_LAB_SERVER": "http://m/mcp/lab"}
    assert port.agent_servers(environ, port.LAB)[-1].url == "http://m/mcp/lab"
    assert port.agent_servers(environ, port.PLAN)[-1].url == "http://dataset-memory:8080/mcp"


# --- The lab agent -------------------------------------------------------------------------------


def _choose_ask(loop: int, move: int) -> ChooseAsk:
    return ChooseAsk(
        loop=loop, experiment=NAME, experiment_run=2, move=move, chosen=1, goals=GOALS,
        strategy="Start from the fixed order.", strategy_version=2,
        position=("experiment run 2 of 3",), moves=("learning loop 2, move 1, diagnose: 2",),
        records=("829185a15588: diagnosis of kai",),
        legal=(LegalMove(move="plan", arguments="diagnoses", does="A plan."),
               LegalMove(move="stop", arguments="reason", does="Ends the experiment.")),
        state=LoopState(), refused="trial: names no change set",
        bank=("strategy v2: Start from the fixed order.",),
    )  # fmt: skip


@when(parsers.parse("the lab agent is asked for move {move:d} of loop {loop:d}"))
def ask_lab(ctx: Ctx, move: int, loop: int) -> None:  # noqa: F811
    ctx.found = port.choose(ctx.executor, _choose_ask(loop, move))


@then('the learn service was asked at "/lab" with a body that is a lab agent\'s ask')
def lab_body(ctx: Ctx) -> None:  # noqa: F811
    ((path, body),) = ctx.asked
    assert path == "/lab"
    # The learn service forbids a field it does not know: the body validates whole.
    asked = LabAsk.model_validate(_whole(body))
    assert set(body) - {"model", "second_model", "caps"} <= set(LabAsk.model_fields)
    # Design note 160, stage C (B160.70): the loop's state, and what a `diagnose` posts.
    assert asked.state == LoopState()
    assert list(asked.asks) == ["diagnose"]
    assert "key" not in str(asked.asks)
    assert "move" not in body
    assert [s.name for s in asked.servers] == ["interactions", "traces", "metrics", "memory"]
    assert (asked.servers[-1].url, asked.servers[-1].tools) == (LAB_ADDRESS, ("read",))


@then(
    "the body holds the goals, the strategy, the position, the moves, the records, the legal "
    "moves and the bank"
)
def lab_fields(ctx: Ctx) -> None:  # noqa: F811
    asked = LabAsk.model_validate(_whole(ctx.last("/lab")))
    ask = _choose_ask(2, 3)
    assert (asked.experiment, asked.experiment_run, asked.loop) == (NAME, 2, 2)
    assert (asked.goals, asked.strategy, asked.strategy_version) == (GOALS, ask.strategy, 2)
    assert (asked.position, asked.moves, asked.records) == (ask.position, ask.moves, ask.records)
    assert asked.legal == ask.legal
    assert asked.refused == ask.refused
    assert asked.bank == ask.bank


@then(parsers.parse("the lab agent's caps are the spec's, {iterations:d} iterations"))
def lab_caps(ctx: Ctx, iterations: int) -> None:  # noqa: F811
    assert ctx.last("/lab")["caps"]["iterations"] == iterations


@then(parsers.parse('the agent\'s models send the tag of the work "{work}"'))
def tagged(ctx: Ctx, work: str) -> None:  # noqa: F811
    body = ctx.asked[-1][1]
    tag = agent_tag(None, work)
    assert tag in json.dumps(body["model"]), (tag, body["model"])
    assert tag in json.dumps(body["second_model"])


@then(
    "the answer is the move the service returned, with its arguments, its reason and what its "
    "run used"
)
def lab_answer(ctx: Ctx) -> None:  # noqa: F811
    found = ctx.found
    assert (found.move, found.arguments) == ("plan", {"diagnoses": ["829185a15588"]})
    assert found.reason == "the diagnosis selects the most failed held-out cases"
    assert (found.iterations, found.second_model_calls, found.error) == (3, 1, None)
    assert sum(u.input_tokens + u.output_tokens for u in found.usage) == 1000


@given("a learn service whose lab agent answers an error and nothing else")
def lab_failing(ctx: Ctx) -> None:  # noqa: F811
    ctx.answers["/lab"] = {"error": "the move was refused: deploy is not legal now"}


@then("the answer holds the error and no move")
def lab_error(ctx: Ctx) -> None:  # noqa: F811
    assert ctx.found.move is None
    assert ctx.found.error == "the move was refused: deploy is not legal now"


@given("a meter that admits no agent")
def no_meter(ctx: Ctx) -> None:  # noqa: F811
    stack.no_meter(ctx)


@then('the answer\'s error starts with "not admitted" and the learn service was asked nothing')
def not_admitted(ctx: Ctx) -> None:  # noqa: F811
    assert ctx.found.move is None
    assert ctx.found.error.startswith("not admitted")
    assert not ctx.asked


# --- A review ------------------------------------------------------------------------------------


@when(parsers.parse("a review of a diagnosis is asked for at move {move:d} of loop {loop:d}"))
def ask_review(ctx: Ctx, move: int, loop: int) -> None:  # noqa: F811
    diagnosis = _diagnosis()
    ctx.found = port.review(
        ctx.executor,
        ReviewQuery(
            loop=loop, experiment=NAME, move=move, record="sha256:mine", kind="diagnosis",
            content=diagnosis.model_dump(mode="json"),
            others=("sha256:other: hands over too early",), strategy="Name one class.",
        ),
    )  # fmt: skip


@then('the learn service was asked at "/review" with a body that is a review\'s ask')
def review_body(ctx: Ctx) -> None:  # noqa: F811
    ((path, body),) = ctx.asked
    assert path == "/review"
    asked = ReviewAsk.model_validate(_whole(body))
    assert (asked.experiment, asked.loop, asked.record, asked.kind) == (
        NAME, 2, "sha256:mine", "diagnosis"
    )  # fmt: skip
    assert asked.content == _diagnosis().model_dump(mode="json")
    assert asked.others == ("sha256:other: hands over too early",)
    assert asked.strategy == "Name one class."


@then("the review's servers and caps are the diagnostic agent's")
def review_servers(ctx: Ctx) -> None:  # noqa: F811
    body = ctx.last("/review")
    asked = ReviewAsk.model_validate(_whole(body))
    assert asked.servers == port.agent_servers({}, port.DIAGNOSE)
    harness = ctx.executor.spec.harness
    assert harness is not None
    assert body["caps"]["iterations"] == harness.diagnostic.iterations


@then("the answer is the review the service returned")
def review_answer(ctx: Ctx) -> None:  # noqa: F811
    found = ctx.found
    assert (found.verdict, found.duplicate_of, found.reasons) == (
        "duplicate", "sha256:other", "the same cases"
    )  # fmt: skip
    assert found.iterations == 4


# --- implement from a diagnosis, the strategy's parts, the experiment run's end ------------------


@when(
    parsers.parse(
        "the performance agent is asked for a change set from the diagnosis at move {move:d}"
    )
)
def ask_from_diagnosis(ctx: Ctx, move: int) -> None:  # noqa: F811
    of = dataclasses.replace(ctx.class_ask(), move=move)
    ctx.found = port.implement_change(
        ctx.executor, ChangeAsk(of=of, plan=None, plan_record=None, step=3, like=LIKE)
    )


@then('the learn service was asked at "/implement" with no plan and the lines to start from')
def implement_body(ctx: Ctx) -> None:  # noqa: F811
    ((path, body),) = ctx.asked
    assert path == "/implement"
    asked = ImplementAsk.model_validate(_whole(body))
    assert asked.plan is None
    assert asked.plan_record is None
    assert asked.like == LIKE
    assert ctx.found.use.error is None


@when("the diagnostic, the performance and the tracker agent are asked with a part of the strategy")
def ask_parts(ctx: Ctx) -> None:  # noqa: F811
    diagnosis = _diagnosis()
    port.diagnose_loop(
        ctx.executor,
        DiagnoseAsk(loop=1, experiment=NAME, scope="the organisation", question="Where?",
                    move=2, strategy="the diagnostic part"),
    )  # fmt: skip
    port.plan_change(
        ctx.executor, dataclasses.replace(ctx.class_ask(), move=3, strategy="the performance part")
    )
    port.track_loop(
        ctx.executor,
        TrackQuery(
            loop=1, experiment=NAME, agent="dev", store="airline", record="sha256:d",
            diagnosis=diagnosis, move=7, strategy="the tracker part",
            result=LoopResult(diagnosis="sha256:d", verdict="refused", text="refused"),
        ),
    )  # fmt: skip
    port.plan_change(ctx.executor, ctx.class_ask())


@then("each body holds its part")
def parts_held(ctx: Ctx) -> None:  # noqa: F811
    paths = [path for path, _ in ctx.asked]
    assert paths == ["/diagnose", "/plan", "/track", "/plan"]
    said = [body.get("strategy") for _, body in ctx.asked]
    assert said[:3] == ["the diagnostic part", "the performance part", "the tracker part"]
    assert PlanAsk.model_validate(_whole(ctx.asked[1][1])).strategy == "the performance part"
    assert TrackAsk.model_validate(_whole(ctx.asked[2][1])).strategy == "the tracker part"
    for (_, body), work in zip(
        ctx.asked[:3], ("diagnose-1-m2", "plan-1-m3", "track-1-m7"), strict=True
    ):
        assert agent_tag(None, work) in json.dumps(body["model"])


@then("a body asked with no part holds no strategy")
def no_part(ctx: Ctx) -> None:  # noqa: F811
    body = ctx.asked[-1][1]
    assert "strategy" not in body
    assert "like" not in body
    assert agent_tag(None, "plan-1") in json.dumps(body["model"])


@when(
    parsers.parse(
        "the tracker agent is asked at the end of experiment run {run:d}, at move {move:d}"
    )
)
def ask_run_end(ctx: Ctx, run: int, move: int) -> None:  # noqa: F811
    ctx.found = port.track_loop(
        ctx.executor,
        TrackQuery(
            loop=1, experiment=NAME, agent="", store="", record=None, diagnosis=None,
            result=LoopResult(diagnosis="", verdict="nothing_proposed", text="no result"),
            figures={"experiment_run_ended": {"gain_points": 0.0}}, experiment_run=run,
            move=move,
        ),
    )  # fmt: skip


@then(
    parsers.parse(
        'the learn service was asked at "/track" for experiment run {run:d} with no diagnosis'
    )
)
def run_end_body(ctx: Ctx, run: int) -> None:  # noqa: F811
    ((path, body),) = ctx.asked
    assert path == "/track"
    asked = TrackAsk.model_validate(_whole(body))
    assert asked.experiment_run == run
    assert asked.diagnosis is None
    assert asked.record is None
    assert (asked.agent, asked.department) == ("", "")
    assert "experiment_run_ended" in asked.figures
    assert ctx.found.error is None


@when(parsers.parse("the loop's index is asked for in experiment run {run:d}"))
def ask_index(ctx: Ctx, run: int) -> None:  # noqa: F811
    ctx.found = ctx.executor.index_loop(2, run)


@then(
    parsers.parse(
        "the memory server's index was called at the writing address with experiment run {run:d}"
    )
)
def index_called(ctx: Ctx, run: int) -> None:  # noqa: F811
    assert ctx.indexed == [(WRITING, run, 2)]
    assert ctx.found.rows == 31


# --- Control's own entries -----------------------------------------------------------------------

ABOUT: dict[str, Any] = {"experiment": NAME, "experiment_run": 1, "strategy": 1}


@given("a memory server whose bank holds the entry")
def held() -> None:
    MEMORY["held"] = True


@given("a memory server that does not answer")
def down() -> None:
    MEMORY["down"] = True


@when("control writes an experiment run's entry")
def write_run(ctx: Ctx) -> None:  # noqa: F811
    ctx.found = ctx.executor.remember(
        RememberAsk(loop=1, entry=f"experiment-run-{NAME}-1", content="Its figures.", about=ABOUT)
    )


@when("control writes the strategy's entry")
def write_strategy(ctx: Ctx) -> None:  # noqa: F811
    ctx.found = ctx.executor.remember(
        RememberAsk(loop=1, entry="strategy", content="Its text.", about={"version": 3})
    )


@then(
    "the memory server's remember was called at the writing address with the bank, the entry, "
    "the content and what it is about"
)
def remembered() -> None:
    assert [
        (
            WRITING, "remember",
            {"bank": "lab_agent", "entry": f"experiment-run-{NAME}-1", "content": "Its figures.",
             "about": ABOUT},
        )
    ] == CALLS  # fmt: skip


@then("the memory server's remember was refused and its edit was called")
def edited() -> None:
    assert [(url, tool) for url, tool, _ in CALLS] == [(WRITING, "remember"), (WRITING, "edit")]
    assert CALLS[1][2] == CALLS[0][2]


@then("the entry is the one written, at the version the server acknowledged")
def entry(ctx: Ctx) -> None:  # noqa: F811
    found = ctx.found.entry
    asked = CALLS[-1][2]
    assert (found.bank, found.entry, found.content) == (
        "lab_agent", asked["entry"], asked["content"]
    )  # fmt: skip
    assert found.about == asked["about"]
    assert found.version == (3 if CALLS[-1][1] == "edit" else 1)
    assert ctx.found.error == ""


@then("the answer holds no entry and says the memory server did not write it")
def not_written(ctx: Ctx) -> None:  # noqa: F811
    assert ctx.found.entry is None
    assert "the memory server did not write the entry" in ctx.found.error
    assert "the connection was refused" in ctx.found.error
