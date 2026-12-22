"""Step definitions for features/performance.feature (design note 159, "How step 3 is built":
B159.54, B159.56, B159.58, B159.64 to B159.66, and the cap of B159.42 over the workshop; "How
steps 4 and 5 are built": B159.93).

Offline. The module is the real `dspy.RLM` on the package's local interpreter, named
explicitly; the agent's two models and the learners' reflection model are scripted, so a tool
call written in the agent's code crosses the interpreter's boundary to the workshop's
function, and a learner's tool really runs `run_attempt`.
"""

import inspect
import json
import types
import typing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness import HarnessSettings
from habitat_core.harness_asks import (
    Bench,
    ImplementAnswer,
    ImplementAsk,
    PlanAnswer,
    PlanAsk,
    TrackAsk,
)
from habitat_core.harness_records import AgentCaps, ArmCount
from pydantic import BaseModel
from pytest_bdd import given, parsers, scenarios, then, when

import habitat_learn
from habitat_learn.api import create_app
from habitat_learn.core import performance, tracker
from habitat_learn.core.performance import (
    IMPLEMENT_CONTRACT,
    IMPLEMENT_INSTRUCTIONS,
    IMPLEMENT_LIKE_INSTRUCTIONS,
    NOT_OFFERED,
    PLAN_CONTRACT,
    PLAN_INSTRUCTIONS,
    Checked,
    checked,
    configuration,
    implement_inputs,
    plan_inputs,
)
from habitat_learn.core.usage import tokens_of
from habitat_learn.shell.models import Models
from habitat_learn.shell.performance import run_implement, run_plan, workshop_tools
from habitat_learn.shell.rounds import Rounds

from .harness_agents import (
    CLASS,
    MODEL_WORDS,
    POLICY,
    READER,
    RECORD,
    REFLECT,
    RUNNER,
    Agents,
    Memory,
    action,
    address,
    bench,
    fenced,
    implement_ask,
    plan_ask,
)

scenarios("performance.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

REWRITE = "Follow the policy.\nFor every exchange, read the order's details before any change."
ITEM = "For an exchange, read the order's details before you change anything."
AIM = "Read the order before any change, for every exchange"
SUMMARY = "A lookup procedure for every exchange, and fewer steps."
RESOLVE = {"surface": "resolve", "instructions": REWRITE}
PLAYBOOK = {"surface": "playbook", "operations": [{"op": "add", "text": ITEM}]}
STEPS = {"surface": "settings", "settings": {"max_steps": 20}}
CHANGE_SETS: dict[str, Any] = {
    "that is a text": "rewrite the resolve instructions",
    "that is empty": [],
    'on the surface "curriculum"': [{"surface": "curriculum"}],
    'that rewrites the module "triage"': [{"surface": "triage", "instructions": "Name it."}],
    "whose instructions are the current": [
        {"surface": "resolve", "instructions": "Follow the policy."}
    ],
    "that sets max_steps to 90": [{"surface": "settings", "settings": {"max_steps": 90}}],
    "that sets max_steps to 20": [STEPS],
    "that sets an unknown setting": [{"surface": "settings", "settings": {"temperature": 0.2}}],
    "that sets the plugins": [{"surface": "settings", "settings": {"plugins": {}}}],
    "with a playbook item of 301 chars": [
        {"surface": "playbook", "operations": [{"op": "add", "text": "x" * 301}]}
    ],
    'that replaces the item "p9"': [
        {"surface": "playbook", "operations": [{"op": "replace", "id": "p9", "text": ITEM}]}
    ],
    'that names the order "W2378156"': [
        {"surface": "resolve", "instructions": REWRITE + "\nOrder W2378156 is an exchange."}
    ],
    "with two changes to the playbook": [PLAYBOOK, PLAYBOOK],
    'with a playbook operation "merge"': [
        {"surface": "playbook", "operations": [{"op": "merge", "text": ITEM}]}
    ],
}


class Ctx(Agents):
    layers: tuple[str, ...] = ("prompt", "harness")
    modules: tuple[str, ...] = ("triage", "resolve")
    leaks: tuple[str, ...] = ()
    refused: str = ""
    no_plan: bool = False
    like: tuple[str, ...] = ()
    caps: AgentCaps | None = None
    servers: tuple[Any, ...] = ()
    found: Checked | None = None
    plan: PlanAnswer | None = None
    change: ImplementAnswer | None = None
    read: dict[str, Any] | None = None
    answers: dict[str, Any] | None = None

    def bench(self) -> Bench:
        return bench(self.layers, self.leaks, self.modules)

    def plan_ask(self) -> PlanAsk:
        return plan_ask(servers=self.servers, caps=self.caps, held=self.bench())

    def implement_ask(self) -> ImplementAsk:
        ask = implement_ask(
            refused=self.refused, servers=self.servers, caps=self.caps, held=self.bench()
        )
        without = {"plan": None, "plan_record": None} if self.no_plan else {}
        return ask.model_copy(update={**without, "like": self.like})


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- The checks ---------------------------------------------------------------------------------


@given(parsers.parse('a bench for the agent "{agent}" with a context and a harness layer'))
def both_layers(ctx: Ctx, agent: str) -> None:
    assert ctx.bench().attempts["prompt"].agent == agent


@given(parsers.parse('a bench for the agent "{agent}" with a context layer only'))
def context_only(ctx: Ctx, agent: str) -> None:
    ctx.layers = ("prompt",)


@given(parsers.parse('a bench for the agent "{agent}" that runs the module "{module}" alone'))
def one_module(ctx: Ctx, agent: str, module: str) -> None:
    ctx.modules = (module,)


@given(parsers.parse('the learning cases\' specifics "{word}"'))
def specifics(ctx: Ctx, word: str) -> None:
    ctx.leaks = (word,)


@when(parsers.parse("the change set {kind} is checked"))
def check(ctx: Ctx, kind: str) -> None:
    ctx.found = checked(CHANGE_SETS[kind], ctx.bench(), "retail")


@when(
    "a change set that rewrites resolve, adds a playbook item and sets max_steps to 20 is checked"
)
def check_three(ctx: Ctx) -> None:
    ctx.found = checked([RESOLVE, PLAYBOOK, STEPS], ctx.bench(), "retail")


def found(ctx: Ctx) -> Checked:
    assert ctx.found is not None
    return ctx.found


@then(parsers.parse('it has the problem "{problem}"'))
def has_problem(ctx: Ctx, problem: str) -> None:
    assert any(problem in said for said in found(ctx).problems), found(ctx).problems


@then("it holds no change")
def holds_none(ctx: Ctx) -> None:
    assert found(ctx).changes == ()


@then("it has no problem")
def no_problem(ctx: Ctx) -> None:
    assert found(ctx).problems == ()


@then(parsers.parse('its changes are on the surfaces "{surfaces}" in that order'))
def surfaces_are(ctx: Ctx, surfaces: str) -> None:
    assert [change.surface for change in found(ctx).changes] == surfaces.split(", ")
    assert all(change.analysis is None and not change.refused for change in found(ctx).changes)


@then("the resolve change holds the module's new instructions and their diff as lines")
def resolve_change(ctx: Ctx) -> None:
    change = found(ctx).changes[0]
    assert change.instructions == {"resolve": REWRITE}
    assert change.lines[0] == "instructions for resolve:"
    assert "+For every exchange, read the order's details before any change." in change.lines


@then(
    parsers.parse(
        'the playbook change holds the item as "{item}" for the agent\'s department, citing '
        "the bench's learning episodes"
    )
)
def playbook_change(ctx: Ctx, item: str) -> None:
    change = found(ctx).changes[1]
    assert change.playbook is not None
    (added,) = change.playbook
    assert (added.id, added.type, added.source, added.text) == (
        item,
        "strategy",
        "reflection",
        ITEM,
    )
    assert added.scope.department == "retail"
    assert added.episodes == ("e-t1", "e-t2")
    assert change.lines[:2] == ("playbook:", f"add {item}")
    assert f"+ {item}: {ITEM}" in change.lines


@then(
    parsers.parse(
        'the settings change holds the complete settings with max_steps 20 and the line "{line}"'
    )
)
def settings_change(ctx: Ctx, line: str) -> None:
    change = found(ctx).changes[2]
    assert change.settings == HarnessSettings(max_steps=20)
    assert change.lines == ("settings:", line)


# --- The plan -----------------------------------------------------------------------------------


@given(parsers.parse('a plan ask for the diagnosis "{name}"'))
@given(parsers.parse('an implement ask for the diagnosis "{name}"'))
def an_ask(ctx: Ctx, name: str) -> None:
    assert ctx.plan_ask().diagnosis.failure_class == name == CLASS


PLAN = {
    "supported": True,
    "changes": [
        {"lever": "context", "change": "A lookup procedure for every exchange."},
        {"lever": "harness", "change": "Fewer steps, so a loop ends sooner."},
    ],
    "predicts": "the failed exchanges of the class pass",
    "at_risk": "exchanges that pass today with no lookup",
    "trial_tasks": 3,
}


@given("a performance agent scripted to submit a plan with no change")
def plan_without_change(ctx: Ctx) -> None:
    empty = {"supported": True, "changes": [], "predicts": "it passes"}
    ctx.scripts[RUNNER.role] = (action("Answer.", f"SUBMIT(plan={empty!r})"),)


@given('a performance agent scripted to submit "not supported" with evidence')
def plan_not_supported(ctx: Ctx) -> None:
    answer = {"supported": False, "evidence": "case-3 failed after the lookup was made"}
    ctx.scripts[RUNNER.role] = (action("Answer.", f"SUBMIT(plan={answer!r})"),)


@given(parsers.parse('an MCP server "{name}" whose address names the tool "{tool}"'))
def memory_reading(ctx: Ctx, name: str, tool: str) -> None:
    ctx.served[name] = Memory().server()
    ctx.servers = (address(name, tool),)


@given("a performance agent scripted to read the configuration and submit a plan of two changes")
def plan_of_two(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Read first.",
            'cfg = workshop_configuration()\nseen = memory_read(bank="agent")\n'
            'print(cfg["agent"], cfg["model"], seen)',
        ),
        action("Answer.", f"SUBMIT(plan={PLAN!r})"),
    )


@when("the performance agent is asked for a plan")
def ask_plan(ctx: Ctx) -> None:
    ctx.plan = run_plan(ctx.plan_ask(), **ctx.options())


def plan(ctx: Ctx) -> PlanAnswer:
    assert ctx.plan is not None
    return ctx.plan


@then(parsers.parse('the plan answer\'s error says "{text}"'))
def plan_error(ctx: Ctx, text: str) -> None:
    assert text in (plan(ctx).error or "")


@then("the plan answer holds no plan")
def no_plan(ctx: Ctx) -> None:
    assert plan(ctx).plan is None
    # B159.126: the refused plan was returned to the agent once, so the run took two steps.
    assert plan(ctx).iterations == 2, "what the run used is still reported"


@then("the plan is not supported and holds its evidence")
def not_supported(ctx: Ctx) -> None:
    held = plan(ctx).plan
    assert held is not None
    assert plan(ctx).error is None
    assert (held.supported, held.evidence) == (False, "case-3 failed after the lookup was made")
    assert held.changes == ()


@then("the plan answers the ask's diagnosis record")
def answers_record(ctx: Ctx) -> None:
    held = plan(ctx).plan
    assert held is not None
    assert held.diagnoses == (RECORD,)


@then(
    parsers.parse(
        "the plan holds {n:d} changes, what it predicts, what it puts at risk and a trial of "
        "{tasks:d} tasks"
    )
)
def plan_holds(ctx: Ctx, n: int, tasks: int) -> None:
    held = plan(ctx).plan
    assert plan(ctx).error is None
    assert held is not None
    assert [change.lever for change in held.changes] == ["context", "harness"][:n]
    assert (held.predicts, held.at_risk) == (PLAN["predicts"], PLAN["at_risk"])
    assert (held.trial_tasks, held.trial_plays) == (tasks, None)


@then("the agent was given the class in words, its query, its cause, its lever and what refutes it")
def given_diagnosis(ctx: Ctx) -> None:
    said = ctx.inputs["diagnosis"]
    diagnosis = ctx.plan_ask().diagnosis
    for part in (
        diagnosis.failure_class,
        diagnosis.class_query,
        diagnosis.cause,
        f"Lever: {diagnosis.lever}",
        diagnosis.reason,
        diagnosis.refuted_by,
    ):
        assert part in said
    assert ctx.inputs == plan_inputs(ctx.plan_ask()), "the module is sent the ask's inputs"
    assert ctx.inputs["contract"] == PLAN_CONTRACT


@then(parsers.parse('the agent was given the counts "{text}"'))
def given_counts(ctx: Ctx, text: str) -> None:
    assert ctx.inputs["counts"] == text


@then("the agent was given the learning cases and the earlier results")
def given_cases(ctx: Ctx) -> None:
    ask = ctx.plan_ask()
    assert ctx.inputs["learning_cases"] == list(ask.learning_cases)
    assert ctx.inputs["earlier"] == list(ask.earlier)


@then(parsers.parse('the agent\'s tools include "{first}" and "{second}" and not "{third}"'))
def tools_include(ctx: Ctx, first: str, second: str, third: str) -> None:
    assert first in ctx.tools()
    assert second in ctx.tools()
    assert third not in ctx.tools()
    assert not [tool for tool in ctx.tools() if tool.startswith("workshop_") and tool != first]


@then("the workshop's configuration was read from the interpreter")
def configuration_read(ctx: Ctx) -> None:
    assert f"ava {MODEL_WORDS}" in ctx.main().prompts[1]


@then("the plan answer reports its iterations and its usage")
def plan_use(ctx: Ctx) -> None:
    assert (plan(ctx).iterations, plan(ctx).second_model_calls) == (2, 0)
    assert tokens_of(plan(ctx).usage) == 220


@given("the performance agent's instructions and its contracts")
def texts() -> None:
    assert PLAN_CONTRACT
    assert IMPLEMENT_CONTRACT


@then(
    "they say to write a change at the level of a task type or a process, not one turn of one case"
)
def says_level() -> None:
    for text in (PLAN_INSTRUCTIONS, IMPLEMENT_INSTRUCTIONS):
        assert "at the level of a task type or a process, not one turn of one case" in text


@then("they say to contrast passed with failed cases")
def says_contrast() -> None:
    for text in (PLAN_INSTRUCTIONS, IMPLEMENT_INSTRUCTIONS):
        assert "Contrast passed with failed cases" in text


@then("they say a procedure for a whole task type carried where a rule for one decision did not")
def says_procedure() -> None:
    for text in (PLAN_INSTRUCTIONS, IMPLEMENT_INSTRUCTIONS):
        assert (
            "A procedure for a whole task type carried to unseen cases where a rule for one "
            "decision did not"
        ) in text


# --- The change set -----------------------------------------------------------------------------


@given(
    parsers.parse(
        'a performance agent scripted to submit instructions that name the order "{word}"'
    )
)
def submits_leak(ctx: Ctx, word: str) -> None:
    change = [{"surface": "resolve", "instructions": f"{REWRITE}\nOrder {word} is an exchange."}]
    ctx.scripts[RUNNER.role] = (
        action("Answer.", f"SUBMIT(change_set={change!r}, summary={SUMMARY!r})"),
    )


@given(parsers.parse('control refused the agent\'s previous change set because "{why}"'))
def refused_before(ctx: Ctx, why: str) -> None:
    ctx.refused = why


@given("a performance agent scripted to check and submit a change set on two surfaces")
def checks_and_submits(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action("Read first.", 'cfg = workshop_configuration()\nprint(cfg["instructions"])'),
        action(
            "Check.",
            f"cs = {[RESOLVE, STEPS]!r}\nfound = workshop_check(change_set=cs)\nprint(found)",
        ),
        action("Answer.", f"SUBMIT(change_set=cs, summary={SUMMARY!r})"),
    )


def _analysis(surface: str) -> str:
    return fenced(
        json.dumps(
            {
                "pattern": "the agent changes an order before it reads it",
                "evidence": ["e-t1"],
                "surface": surface,
                "aim": "read the order before any change",
            }
        ),
        "json",
    )


@given(
    "a context learner scripted to analyse the learning visits and rewrite the resolve instructions"
)
def context_learner(ctx: Ctx) -> None:
    ctx.scripts[REFLECT.role] = (_analysis("resolve"), fenced(REWRITE))


@given("a harness learner scripted to analyse the learning visits and add the verifier")
def harness_learner(ctx: Ctx) -> None:
    settings = {**HarnessSettings().model_dump(mode="json"), "sub_agents": ["verifier"]}
    ctx.scripts[REFLECT.role] = (_analysis("settings"), fenced(json.dumps(settings), "json"))


def _asks_learner(tool: str) -> tuple[str, ...]:
    return (
        action("Ask the learner.", f"r = {tool}(aim={AIM!r})\nprint(r)"),
        action("Answer.", f'SUBMIT(change_set=[r["change"]], summary={SUMMARY!r})'),
    )


@given("a performance agent scripted to ask the instructions learner and submit what it proposed")
def asks_instructions(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = _asks_learner("workshop_optimise_instructions")


@given("a performance agent scripted to ask the harness learner and submit what it proposed")
def asks_harness(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = _asks_learner("workshop_tune_harness")


@given(parsers.parse("a token cap of {tokens:d} tokens on the performance agent"))
def capped(ctx: Ctx, tokens: int) -> None:
    ctx.caps = AgentCaps(tokens=tokens)


@when("the performance agent is asked for a change set")
def ask_change(ctx: Ctx) -> None:
    ctx.change = run_implement(ctx.implement_ask(), **ctx.options())


def change(ctx: Ctx) -> ImplementAnswer:
    assert ctx.change is not None
    return ctx.change


@then(parsers.parse('the implement answer\'s error says "{text}"'))
def change_error_says(ctx: Ctx, text: str) -> None:
    error = change(ctx).error or ""
    assert error.startswith("the change set was refused at its checks: ")
    assert text in error


@then(parsers.parse('the implement answer\'s error is "{text}"'))
def change_error_is(ctx: Ctx, text: str) -> None:
    assert change(ctx).error == text


@then("the implement answer holds no change")
def no_change(ctx: Ctx) -> None:
    assert change(ctx).changes == ()


@then("the implement answer has no error")
def change_ok(ctx: Ctx) -> None:
    assert change(ctx).error is None


@then(
    parsers.parse('the agent\'s contract says its previous change set was refused because "{why}"')
)
def contract_says(ctx: Ctx, why: str) -> None:
    assert ctx.inputs["contract"].startswith(IMPLEMENT_CONTRACT)
    assert f"Your previous change set was refused: {why}." in ctx.inputs["contract"]
    assert ctx.inputs == implement_inputs(ctx.implement_ask())


# --- B159.93: a change set with no plan ---------------------------------------------------------

LIKE = ("instructions for resolve:", "+For every return, read the order's details first.")


@given("the ask holds no plan")
def without_plan(ctx: Ctx) -> None:
    ctx.no_plan = True


@given("the ask holds the lines of an earlier adopted change set")
def with_like(ctx: Ctx) -> None:
    ctx.like = LIKE


@then("no model was built")
def none_built(ctx: Ctx) -> None:
    assert ctx.endpoints == []
    assert ctx.module is None


@then("the agent was given the earlier change set's lines and the diagnosis, and no plan")
def given_like(ctx: Ctx) -> None:
    ask = ctx.implement_ask()
    assert ask.plan is None
    assert ask.plan_record is None
    assert ctx.inputs == implement_inputs(ask)
    assert set(ctx.inputs) == {
        "diagnosis", "counts", "like", "learning_cases", "earlier", "contract"
    }  # fmt: skip
    assert ctx.inputs["like"] == list(LIKE)
    assert CLASS in ctx.inputs["diagnosis"]
    assert "plan" not in ctx.signature.input_fields


@then("its instructions say no plan was written and to start from the earlier change set")
def like_instructions(ctx: Ctx) -> None:
    assert ctx.signature.instructions == IMPLEMENT_LIKE_INSTRUCTIONS
    assert "No plan was written for it" in IMPLEMENT_LIKE_INSTRUCTIONS
    assert "`like` holds the lines of a change set that was adopted for a like class" in (
        IMPLEMENT_LIKE_INSTRUCTIONS
    )
    assert "Start from it." in IMPLEMENT_LIKE_INSTRUCTIONS
    assert performance.FINDINGS in IMPLEMENT_LIKE_INSTRUCTIONS
    assert "held" not in IMPLEMENT_LIKE_INSTRUCTIONS.lower()


@then("the agent's contract is the change set's contract")
def contract_same(ctx: Ctx) -> None:
    assert ctx.inputs["contract"] == IMPLEMENT_CONTRACT


@then("the agent was given the plan and nothing of the earlier change set")
def given_plan_only(ctx: Ctx) -> None:
    ask = ctx.implement_ask()
    assert ask.like == LIKE
    assert ask.plan is not None
    assert set(ctx.inputs) == {
        "diagnosis", "counts", "plan", "learning_cases", "earlier", "contract"
    }  # fmt: skip
    assert ctx.inputs == implement_inputs(ask.model_copy(update={"like": ()}))
    assert LIKE[1] not in json.dumps(ctx.inputs)


@then("its instructions are the change set's own")
def plan_instructions(ctx: Ctx) -> None:
    assert ctx.signature.instructions == IMPLEMENT_INSTRUCTIONS
    assert set(ctx.signature.input_fields) == set(ctx.inputs)


@then(
    parsers.parse('the implement answer\'s changes are on the surfaces "{surfaces}" in that order')
)
def change_surfaces(ctx: Ctx, surfaces: str) -> None:
    assert change(ctx).error is None, change(ctx).error
    assert [found.surface for found in change(ctx).changes] == surfaces.split(", ")


@then("each change holds its lines and names no refusal")
def change_lines(ctx: Ctx) -> None:
    first, second = change(ctx).changes
    assert first.instructions == {"resolve": REWRITE}
    assert first.lines[0] == "instructions for resolve:"
    assert second.settings == HarnessSettings(max_steps=20)
    assert second.lines == ("settings:", "max_steps: 40 -> 20")
    assert not first.refused
    assert not second.refused
    assert "Your previous change set was refused" not in ctx.inputs["contract"]


@then("the implement answer's summary is the agent's own")
def summary_own(ctx: Ctx) -> None:
    assert change(ctx).summary == SUMMARY


@then("the workshop's check answered the agent with no problem")
def check_answered(ctx: Ctx) -> None:
    assert "{'problems': [], 'surfaces': ['resolve', 'settings']}" in ctx.main().prompts[2]
    workshop = [tool for tool in ctx.tools() if tool.startswith("workshop_")]
    assert workshop == [
        "workshop_check",
        "workshop_configuration",
        "workshop_optimise_instructions",
        "workshop_screen",
        "workshop_search_environment",
        "workshop_tune_harness",
        "workshop_write_plugin",
    ]


# --- The workshop -------------------------------------------------------------------------------


@when("the workshop's configuration is read")
def read_configuration(ctx: Ctx) -> None:
    ctx.read = configuration(ctx.bench())
    json.dumps(ctx.read)  # a tool's result is JSON


def read(ctx: Ctx) -> dict[str, Any]:
    assert ctx.read is not None
    return ctx.read


@then("it holds the instructions by module, the playbook items with id, type, scope and text")
def holds_context(ctx: Ctx) -> None:
    assert read(ctx)["agent"] == "ava"
    assert read(ctx)["instructions"] == {
        "triage": "Name the need.",
        "resolve": "Follow the policy.",
    }
    assert read(ctx)["playbook"] == []
    added = checked([PLAYBOOK], ctx.bench(), "retail").changes[0]
    request = ctx.bench().attempts["prompt"]
    with_item = request.model_copy(
        update={"context": request.context.model_copy(update={"playbook": added.playbook})}
    )
    held = configuration(Bench(attempts={"prompt": with_item}))["playbook"]
    assert held == [
        {"id": "p1", "type": "strategy", "scope": {"department": "retail"}, "text": ITEM}
    ]


@then("it holds the harness settings with the envelope's bounds")
def holds_harness(ctx: Ctx) -> None:
    assert read(ctx)["settings"] == HarnessSettings().model_dump(mode="json")
    assert read(ctx)["envelope"]["limits"]["max_steps"] == 30
    assert "max_steps" in read(ctx)["envelope"]["may_change"]
    assert read(ctx)["may_change"] == {
        "context": ["resolve", "triage", "playbook"],
        "harness": ["settings", "code"],
    }


@then(
    "it holds the plugins, the model in words, the department's policy and its tools' names "
    "and descriptions"
)
def holds_rest(ctx: Ctx) -> None:
    assert read(ctx)["plugins"] == []
    assert (read(ctx)["model"], read(ctx)["policy"]) == (MODEL_WORDS, POLICY)
    assert read(ctx)["tools"] == [
        {"name": "get_order_details", "description": "Read one order's details."},
        {"name": "cancel_pending_order", "description": "Cancel a pending order."},
    ]


@then("the learner was asked with the agent's aim as its focus and its hypothesis")
def learner_aim(ctx: Ctx) -> None:
    asked = ctx.models[REFLECT.role].prompts
    assert len(asked) == 2, "the analysis, then the change"
    assert f"Focus: {AIM}" in asked[0]
    assert f"This attempt's hypothesis: {AIM}" in asked[0]


@then("the resolve change holds the learner's instructions")
def learner_instructions(ctx: Ctx) -> None:
    (found,) = change(ctx).changes
    assert found.instructions == {"resolve": REWRITE}
    assert "+For every exchange, read the order's details before any change." in found.lines
    assert "'surface': 'resolve'" in ctx.main().prompts[1], "the proposal reached the agent"


@then("the learner was asked for the settings surface alone")
def learner_settings(ctx: Ctx) -> None:
    assert '"surface": "<one of: settings>"' in ctx.models[REFLECT.role].prompts[0]


@then("the settings change adds the verifier")
def adds_verifier(ctx: Ctx) -> None:
    (found,) = change(ctx).changes
    assert found.settings is not None
    assert found.settings.sub_agents == ("verifier",)
    assert any(line.startswith("sub_agents:") for line in found.lines)
    assert "'settings': {'sub_agents': ['verifier']}" in ctx.main().prompts[1]


@when("the workshop's tools are asked")
def ask_tools(ctx: Ctx) -> None:
    def never(*_: Any) -> Any:
        raise AssertionError("no learner is asked for a layer the bench does not hold")

    tools = {
        tool.__name__: tool
        for tool in workshop_tools(ctx.bench(), "retail", Models(build=ctx.build), never)
    }
    ctx.answers = {
        "workshop_tune_harness": tools["workshop_tune_harness"](aim=AIM),
        "workshop_write_plugin": tools["workshop_write_plugin"](aim=AIM),
        "workshop_search_environment": tools["workshop_search_environment"](aim=AIM),
        "workshop_screen": tools["workshop_screen"](change=RESOLVE),
    }
    assert ctx.endpoints == [], "and no model is built for them"


@then(parsers.parse('"{tool}" answers "{text}"'))
def tool_answers(ctx: Ctx, tool: str, text: str) -> None:
    assert ctx.answers is not None
    assert text == NOT_OFFERED
    assert text in ctx.answers[tool]["refused"]


@then("the implement answer's usage counts the learner's calls")
def usage_counts_learner(ctx: Ctx) -> None:
    by_role = {found.role: found for found in change(ctx).usage}
    assert by_role[REFLECT.role].calls == 2
    assert by_role[RUNNER.role].calls == 1
    assert tokens_of(change(ctx).usage) == 330
    assert len(ctx.main().prompts) == 1, "the call past the cap was never sent"


@then("every model built was built for an endpoint the ask holds")
def endpoints_from_ask(ctx: Ctx) -> None:
    ask = ctx.implement_ask()
    held = [ask.model, ask.second_model, *(r.reflection for r in ask.bench.attempts.values())]
    assert ctx.endpoints == [RUNNER, READER, REFLECT]
    assert all(endpoint in held for endpoint in ctx.endpoints)


@then("no module of the agents constructs an endpoint")
def constructs_none() -> None:
    root = Path(habitat_learn.__file__).parent
    for name in (
        "shell/agent.py",
        "shell/performance.py",
        "shell/tracker.py",
        "core/performance.py",
        "core/tracker.py",
    ):
        source = (root / name).read_text()
        assert "ModelEndpoint(" not in source, name
        assert 'model_copy(update={"model"' not in source, name


# --- B159.56 ------------------------------------------------------------------------------------


@then("the inputs of the plan and of the change set are built from the ask alone")
def inputs_from_ask() -> None:
    for build in (plan_inputs, implement_inputs, tracker.track_inputs):
        assert list(inspect.signature(build).parameters) == ["ask"]
    # The core is pure (the import contract): it reads no file, no environment, no clock.
    assert set(plan_inputs(plan_ask())) == {
        "diagnosis", "counts", "learning_cases", "earlier", "contract"
    }  # fmt: skip
    assert set(implement_inputs(implement_ask())) == {
        "diagnosis", "counts", "plan", "learning_cases", "earlier", "contract"
    }  # fmt: skip


@then("the only words of the held-out partition in them are the counts'")
def only_counts(ctx: Ctx) -> None:
    ask = ctx.implement_ask()
    for inputs in (plan_inputs(ask), implement_inputs(ask)):
        assert "9 held-out cases (2 passed)" in inputs["counts"]
        rest = {name: value for name, value in inputs.items() if name != "counts"}
        assert "held" not in json.dumps(rest).lower()
    for text in (PLAN_INSTRUCTIONS, IMPLEMENT_INSTRUCTIONS, performance.FINDINGS):
        assert "held" not in text.lower()


def _models(annotation: Any) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if isinstance(annotation, types.GenericAlias | types.UnionType) or typing.get_origin(
        annotation
    ):
        return [found for part in typing.get_args(annotation) for found in _models(part)]
    return []


def _fields(model: type[BaseModel], path: str, seen: frozenset[type]) -> list[str]:
    found: list[str] = []
    for name, field in model.model_fields.items():
        found.append(f"{path}{name}")
        for inner in _models(field.annotation):
            if inner not in seen:
                found.extend(_fields(inner, f"{path}{name}.", seen | {inner}))
    return found


@then(
    "no ask of an agent has a field for a held-out task, a held-out case or a count per "
    "held-out task"
)
def no_held_out_field() -> None:
    # The counts of a class on the held-out partition (B159.36), and a result's pooled arms.
    allowed = {
        "counts.held_out",
        "counts.held_out_passed",
        "result.held_with",
        "result.held_without",
    }
    for ask in (PlanAsk, ImplementAsk, TrackAsk):
        paths = _fields(ask, "", frozenset({ask}))
        if ask is not TrackAsk:
            assert "bench.attempts.failures.archive.record.task.id" in paths, "the walk is deep"
        held = {
            path
            for path in paths
            if "held" in path.rsplit(".", 1)[-1] or "sealed" in path.rsplit(".", 1)[-1]
        }
        assert held <= allowed, held - allowed
    assert set(ArmCount.model_fields) == {"passed", "played"}, "an arm is pooled: no count per task"


# --- The service --------------------------------------------------------------------------------


@when(
    parsers.parse(
        'control\'s body with the two models and the caps is posted to "{first}" and "{second}"'
    ),
    target_fixture="posted",
)
def post_asks(ctx: Ctx, first: str, second: str, tmp_path: Any) -> dict[str, Any]:
    caps = {"tokens": 500_000, "iterations": 12, "second_model_calls": 30}
    asks = {first: ctx.plan_ask(), second: ctx.implement_ask()}
    answers: dict[str, Any] = {
        first: PlanAnswer(plan=asks[second].plan, iterations=2),  # type: ignore[union-attr]
        second: ImplementAnswer(
            changes=checked([RESOLVE], ctx.bench(), "retail").changes, summary=SUMMARY, iterations=3
        ),
    }
    received: dict[str, Any] = {}

    def runner(path: str) -> Any:
        def run(ask: Any) -> Any:
            received[path] = ask
            return answers[path]

        return run

    app = create_app(Rounds(root=tmp_path), plan=runner(first), implement=runner(second))
    found: dict[str, Any] = {}
    with TestClient(app) as client:
        for path, ask in asks.items():
            body = ask.model_dump(mode="json", exclude={"model", "second_model", "caps"})
            # What control's `run_agent` adds to an agent's own request.
            request = {
                **body,
                "model": RUNNER.model_dump(mode="json"),
                "second_model": READER.model_dump(mode="json"),
                "caps": caps,
            }
            response = client.post(path, json=request)
            expected = ask.model_copy(update={"caps": AgentCaps(**caps)})
            found[path] = (response, received.get(path), expected, answers[path])
    return found


@then("each answer is 200 and is what the agent's run returned")
def answered(posted: dict[str, Any]) -> None:
    assert len(posted) == 2
    for response, received, expected, answer in posted.values():
        assert response.status_code == 200, response.text
        assert received == expected, "the ask reached the agent as control sent it"
        assert response.json() == answer.model_dump(mode="json")
