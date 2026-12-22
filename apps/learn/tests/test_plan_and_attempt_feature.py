"""Step definitions for features/plan_and_attempt.feature (design note 138 §3, §4). Offline.

The reflection and coding models are scripted per call and reached through `Models`, as a
round reaches them, with admission watched. A scripted call can stop at its token limit: its
history entry then carries the provider's finish reason `length`, as DSPy records it.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    JobResult,
    LearnTask,
    ModelCard,
    PlanRequest,
    PlanResult,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.mining import routed_clusters
from habitat_learn.shell.attempt_round import run_attempt, run_plan
from habitat_learn.shell.models import Models

from .archives import ACTIVE, HARNESS, job
from .workshop_jobs import GUARD, GUARD_ID, TOOLS, Admissions, drafts_the_guard, played

scenarios("plan_and_attempt.feature")

REFLECT = ModelEndpoint(role="reflect.gepa", model="scripted", base_url="http://x", governed=False)
CODING = ModelEndpoint(role="reflect.code", model="scripted", base_url="http://x", governed=False)
Reply = Callable[[str, int], tuple[str, bool]]


class ScriptedLM:
    """A model whose call n (from 1) answers `reply(prompt, n)`, a text and whether it stopped
    at its token limit; it records each call's prompt and its history entry as DSPy does."""

    def __init__(self, reply: Reply) -> None:
        self.reply = reply
        self.history: list[dict[str, object]] = []
        self.prompts: list[str] = []

    def __call__(self, prompt: Any = None, messages: Any = None) -> list[str]:
        text = prompt if prompt is not None else json.dumps(messages)
        self.prompts.append(str(text))
        answer, cut = self.reply(str(text), len(self.prompts))
        self.history.append(
            {
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "response": {"choices": [{"finish_reason": "length" if cut else "stop"}]},
            }
        )
        return [answer]


def fenced(text: str, language: str = "") -> str:
    return f"```{language}\n{text}\n```"


@dataclass
class Ctx:
    reflection: ScriptedLM | None = None
    coding: ScriptedLM | None = None
    admissions: Admissions = field(default_factory=Admissions)
    analysis: Callable[[int], str] | None = None
    change: Reply | None = None
    request: AttemptRequest | None = None
    plan: PlanResult | None = None
    result: AttemptResult | None = None
    data: dict[str, Any] = field(default_factory=dict[str, Any])

    def models(self) -> Models:
        lms = {REFLECT.role: self.reflection, CODING.role: self.coding}
        return Models(build=lambda endpoint: lms[endpoint.role], admission=self.admissions)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- The planner ---------------------------------------------------------------------------------


def plan_text(summary: str = "Run the model phase first.", hypotheses: int = 1) -> str:
    return fenced(
        json.dumps(
            {
                "summary": summary,
                "focus": "the agent writes before it looks the order up",
                "hypotheses": [f"hypothesis {n}" for n in range(1, hypotheses + 1)],
                "avoid": ["rewording the first sentence"],
            }
        )
    )


# The 4B's way of reaching its limit after it answered (research note 11): it checks its answer
# again and again.
CHECKING = "\n\n*Wait, I need to check the JSON keys.* " * 40


@given("the planner starts a plan but stops at its token limit inside it")
def plan_cut(ctx: Ctx) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: ('```json\n{"summary": "Run the model', True))


@given("the planner answers a plan, then checks it again and again until its token limit")
def plan_then_checking(ctx: Ctx) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: (plan_text() + CHECKING, True))


@then(parsers.parse('the plan\'s summary is "{summary}", with {n:d} call cut off'))
def plan_summary(ctx: Ctx, summary: str, n: int) -> None:
    assert ctx.plan is not None
    assert not ctx.plan.discarded, ctx.plan.discarded
    assert ctx.plan.summary == summary
    assert ctx.plan.truncated == n


@given(parsers.parse('the planner answers "{text}"'))
def plan_prose(ctx: Ctx, text: str) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: (text, False))


@given(
    parsers.parse(
        "the planner answers a plan with an {size:d}-character summary and {n:d} hypotheses"
    )
)
def plan_long(ctx: Ctx, size: int, n: int) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: (plan_text("x" * size, n), False))


def _plan(ctx: Ctx, attempts: int = 3, shortlist: int = 0, steps: tuple[str, ...] = ()) -> None:
    request = PlanRequest(
        round="lab-s0-1-plan",
        loop=1,
        phase="prompt" if steps else "model",
        attempts=attempts,
        steps=steps,
        dossier=("Baseline condition retail-team v3: 18 of 39 panel items passed (46%).",),
        reflection=REFLECT,
        jobs_url="http://jobs",
        shortlist=shortlist,
        agent_card=("Fatima at the Bank: 14 tools, 2,300 policy words",) if shortlist else (),
        models=tuple(
            ModelCard(
                option=o, card=f"{o}: a card",
                screens=("Dev at the Airline, learning loop 1: positive, won 6, lost 1",),
            )
            for o in ("e4b-low", "e4b-none", "qwen2b-low")
        ) if shortlist else (),
    )  # fmt: skip
    ctx.plan = run_plan(request, ctx.models(), log=lambda _: None)


def plan_with_models(models: list[dict[str, str]], why: str = "") -> str:
    data: dict[str, object] = {
        "summary": "Run the model phase first.", "focus": "f", "hypotheses": ["h"], "avoid": [],
        "models": models,
    }  # fmt: skip
    if why:
        data["models_reason"] = why
    return fenced(json.dumps(data), "json")


OPENING = "Before you continue, please carefully think about which model fits this task.\n\n"


@given("the planner answers a sentence of its own, then a plan in a fenced block")
def plan_with_prose(ctx: Ctx) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: (OPENING + plan_text() + "\nDone.", False))


@given("the planner answers a plan naming e4b-low and qwen2b-low with a reason each")
def plan_naming(ctx: Ctx) -> None:
    models = [
        {"option": "e4b-low", "reason": "Gemma reasons over the policy better."},
        {"option": "qwen2b-low", "reason": "Faster at the same family."},
    ]
    ctx.reflection = ScriptedLM(lambda _, __: (plan_with_models(models), False))


@given("the planner answers a plan naming no model because no option is larger")
def plan_naming_none(ctx: Ctx) -> None:
    answer = plan_with_models([], "no option is larger than the agent's")
    ctx.reflection = ScriptedLM(lambda _, __: (answer, False))


@when("the loop's plan is asked for with a shortlist of 2 from e4b-low, e4b-none and qwen2b-low")
def ask_plan_shortlist(ctx: Ctx) -> None:
    _plan(ctx, shortlist=2)


@then(
    "the planner's prompt holds the agent's card and each option's card with its screens for "
    "other agents"
)
def prompt_cards(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    prompt = ctx.reflection.prompts[0]
    assert "shortlist at most 2 model options" in prompt
    assert "Fatima at the Bank: 14 tools" in prompt
    for option in ("e4b-low", "e4b-none", "qwen2b-low"):
        assert f"- {option}: a card" in prompt
    assert "screened for Dev at the Airline, learning loop 1: positive, won 6, lost 1" in prompt


@then("the plan shortlists e4b-low and qwen2b-low, each with its reason")
def shortlisted(ctx: Ctx) -> None:
    assert ctx.plan is not None
    assert [(m.option, m.reason) for m in ctx.plan.models] == [
        ("e4b-low", "Gemma reasons over the policy better."),
        ("qwen2b-low", "Faster at the same family."),
    ]


@then(parsers.parse('the plan shortlists no option and says "{why}"'))
def shortlisted_none(ctx: Ctx, why: str) -> None:
    assert ctx.plan is not None
    assert ctx.plan.models == ()
    assert ctx.plan.models_reason == why


@then("the planner's prompt does not ask about models and the plan shortlists no option")
def no_models_question(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    assert "models step" not in ctx.reflection.prompts[0]
    assert ctx.plan is not None
    assert ctx.plan.models == ()


@when("the loop's plan is asked for")
def ask_plan(ctx: Ctx) -> None:
    _plan(ctx)


@when(parsers.parse("the loop's plan is asked for with {attempts:d} attempts"))
def ask_plan_with(ctx: Ctx, attempts: int) -> None:
    _plan(ctx, attempts)


@then(parsers.parse('the plan is discarded saying "{why}"'))
def plan_discarded(ctx: Ctx, why: str) -> None:
    assert ctx.plan is not None
    assert ctx.plan.discarded == why


@then(parsers.parse("its summary, focus and hypotheses are empty, with {n:d} call cut off"))
def plan_empty(ctx: Ctx, n: int) -> None:
    assert ctx.plan is not None
    assert (ctx.plan.summary, ctx.plan.focus, ctx.plan.hypotheses) == ("", "", ())
    assert ctx.plan.truncated == n


@then(
    parsers.parse(
        "the plan's summary is at most {limit:d} characters and it holds {n:d} hypotheses"
    )
)
def plan_clipped(ctx: Ctx, limit: int, n: int) -> None:
    assert ctx.plan is not None
    assert not ctx.plan.discarded
    assert 0 < len(ctx.plan.summary) <= limit
    assert len(ctx.plan.hypotheses) == n


# --- Attempts -------------------------------------------------------------------------------------


def _attempt(
    ctx: Ctx,
    layer: str,
    failures: tuple[JobResult, ...],
    *,
    coding: bool = False,
    profile: HarnessProfile | None = None,
    **extra: Any,
) -> None:
    ctx.request = AttemptRequest.model_validate(
        {
            "round": "lab-s0-2-prompt-a1",
            "layer": layer,
            "attempt": 1,
            "agent": "ava",
            "surfaces": ("resolve", "triage", "playbook")
            if layer == "prompt"
            else ("settings", "code"),
            "context": ACTIVE,
            "profile": profile or HarnessProfile(agent="ava", harness=HARNESS),
            "failures": failures,
            "reflection": REFLECT,
            "jobs_url": "http://jobs",
            "modules": ("triage", "resolve"),
            "tools": TOOLS,
            **({"coding": CODING} if coding else {}),
            **extra,
        }
    )


@given("a prompt attempt on failed train episodes")
def prompt_attempt(ctx: Ctx) -> None:
    _attempt(ctx, "prompt", (job("t1", "train", "fail"), job("t2", "train", "fail")))


@given(
    "a prompt attempt on failed train episodes, with a focus, a hypothesis and an earlier attempt"
)
def prompt_attempt_planned(ctx: Ctx) -> None:
    _attempt(
        ctx,
        "prompt",
        (job("t1", "train", "fail"),),
        focus="FOCUS-agent-never-looks-up",
        hypothesis="HYPOTHESIS-look-up-first",
        earlier=("EARLIER attempt 1 (resolve): aim: ask for the id; no gain, -3 pts",),
    )


# Design note 144 §10 (B144.38): where the screen measures the change, in control's words.
SCREENED_AT = (
    "failure point in the shopping trip, at the Shop: went wrong at action 4, a missing write",
    "canary in the cancelled trip, at the Airline: decided at action 5: cancel_reservation, an "
    "expected write",
)
MEASURED = "### Where the change is measured"


@given("a prompt attempt on failed train episodes, measured at a failure point and a canary")
def prompt_attempt_measured(ctx: Ctx) -> None:
    _attempt(
        ctx,
        "prompt",
        (job("t1", "train", "fail"), job("t2", "train", "fail")),
        screened_at=SCREENED_AT,
    )


@given("a harness attempt on failed train episodes, measured at a failure point and a canary")
def harness_attempt_measured(ctx: Ctx) -> None:
    _attempt(ctx, "harness", (job("t1", "train", "fail"),), screened_at=SCREENED_AT)


@given("a harness attempt on failed train episodes")
def harness_attempt(ctx: Ctx) -> None:
    _attempt(ctx, "harness", (job("t1", "train", "fail"),))


@given("a harness attempt on failed train episodes, without a coding model")
def harness_attempt_no_code(ctx: Ctx) -> None:
    _attempt(ctx, "harness", (job("t1", "train", "fail"),))


@given("a harness attempt on failed train episodes, its profile naming a plugin")
def harness_attempt_plugin(ctx: Ctx) -> None:
    profile = HarnessProfile(
        agent="ava", harness=HARNESS, settings=HarnessSettings(plugins={GUARD: GUARD_ID})
    )
    _attempt(ctx, "harness", (job("t1", "train", "fail"),), profile=profile)


@given("a harness attempt on failed cancellations, with a coding model")
def harness_attempt_code(ctx: Ctx) -> None:
    failures = tuple(
        played(LearnTask(department="retail", task_id=f"c{n}", split="train"), f"e{n}")
        for n in range(1, 4)
    )
    _attempt(ctx, "harness", failures, coding=True)


def _analysis(surface: str, evidence: list[str] | None = None) -> Callable[[int], str]:
    def answer(_: int) -> str:
        return fenced(
            json.dumps(
                {
                    "pattern": "the agent writes before it looks the order up",
                    "evidence": evidence if evidence is not None else ["e-t1"],
                    "surface": surface,
                    "aim": "look the order up by its id before any change",
                }
            ),
            "json",
        )

    return answer


@given(parsers.parse('the analysis chooses "{surface}"'))
def analysis_chooses(ctx: Ctx, surface: str) -> None:
    ctx.analysis = _analysis(surface)


@given(
    parsers.parse(
        'the analysis chooses "{surface}", then checks it again and again until its token limit'
    )
)
def analysis_then_checking(ctx: Ctx, surface: str) -> None:
    answer = _analysis(surface)
    ctx.analysis = lambda n: answer(n) + CHECKING
    ctx.data["analysis_cut"] = True


@given(parsers.parse('the analysis chooses "{surface}" every time'))
def analysis_always(ctx: Ctx, surface: str) -> None:
    ctx.analysis = _analysis(surface)


@given(
    parsers.parse(
        'the analysis chooses "{surface}" citing a failed episode and one that does not exist'
    )
)
def analysis_cites(ctx: Ctx, surface: str) -> None:
    ctx.analysis = _analysis(surface, ["e-t1", "e-nowhere"])


@given("the reflection model stops at its token limit on every call")
def always_cut(ctx: Ctx) -> None:
    ctx.reflection = ScriptedLM(lambda _, __: ('{"pattern": "the agent', True))


@given("the reflection model answers the current resolve instructions every time")
def unchanged(ctx: Ctx) -> None:
    ctx.change = lambda _, __: (fenced(ACTIVE.instructions["resolve"]), False)


@given("the reflection model rewrites the resolve instructions")
def rewrites(ctx: Ctx) -> None:
    ctx.change = lambda _, __: (
        fenced("Follow the policy.\nLook the order up by its id before changing it."),
        False,
    )


def _settings(**changes: Any) -> str:
    settings = HarnessSettings().model_dump(mode="json")
    settings.update(changes)
    return fenced(json.dumps(settings), "json")


@given(
    parsers.parse('the reflection model answers settings with "{name}" set to "{value}" every time')
)
def bad_settings(ctx: Ctx, name: str, value: str) -> None:
    ctx.change = lambda _, __: (_settings(**{name: value}), False)


@given("the reflection model answers settings with the verifier sub-agent added")
def verifier_settings(ctx: Ctx) -> None:
    ctx.change = lambda _, __: (_settings(sub_agents=["verifier"]), False)


@given("the curator adds an item citing a failed episode")
def curator_adds(ctx: Ctx) -> None:
    operation = {
        "op": "add",
        "type": "strategy",
        "scope": {"department": "retail"},
        "text": "Look the order up by its id before changing it.",
        "episodes": ["e-t1"],
    }
    ctx.change = lambda _, __: (fenced(json.dumps([operation]), "json"), False)


@given("the coding model answers without an action")
def coding_idle(ctx: Ctx) -> None:
    ctx.coding = ScriptedLM(lambda _, __: ("I have nothing to add.", False))


@given("the coding model writes the guard, checks it and submits it")
def coding_guard(ctx: Ctx) -> None:
    def reply(prompt: str, n: int) -> tuple[str, bool]:
        return drafts_the_guard(json.loads(prompt), n), False

    ctx.coding = ScriptedLM(reply)


@when("the attempt runs")
def attempt_runs(ctx: Ctx) -> None:
    assert ctx.request is not None
    if ctx.reflection is None:
        analysis, change = ctx.analysis, ctx.change

        def reply(prompt: str, n: int) -> tuple[str, bool]:
            if prompt.startswith("You analyse "):
                assert analysis is not None
                return analysis(n), bool(ctx.data.get("analysis_cut"))
            assert change is not None, "a change was asked for that the scenario has not given"
            return change(prompt, n)

        ctx.reflection = ScriptedLM(reply)
    ctx.result = run_attempt(ctx.request, ctx.models(), log=lambda _: None)


@then(parsers.parse('it is refused saying "{why}"'))
def refused_saying(ctx: Ctx, why: str) -> None:
    assert ctx.result is not None
    assert ctx.result.refused == why, ctx.result.refused


@then(parsers.parse('it is refused naming "{why}"'))
def refused_naming(ctx: Ctx, why: str) -> None:
    assert ctx.result is not None
    assert why in ctx.result.refused, ctx.result.refused


@then(parsers.parse("{n:d} of its calls were cut off, and no change is proposed"))
def cut_calls(ctx: Ctx, n: int) -> None:
    result = ctx.result
    assert result is not None
    assert result.truncated == n
    assert not result.instructions
    assert result.playbook is None
    assert result.settings is None
    assert result.bundle is None


@then(
    parsers.parse(
        "the reflection model was asked {n:d} times, the last saying why the answer could not "
        "be used"
    )
)
def asked_times(ctx: Ctx, n: int) -> None:
    assert ctx.reflection is not None
    assert len(ctx.reflection.prompts) == n
    assert "could not be used: the instructions are unchanged" in ctx.reflection.prompts[-1]


@then("the analysis prompt holds the focus, the hypothesis and the earlier attempt's line")
def analysis_prompt_holds(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    first = ctx.reflection.prompts[0]
    for text in ("FOCUS-agent-never-looks-up", "HYPOTHESIS-look-up-first", "EARLIER attempt 1"):
        assert text in first


@then("the analysis's evidence is the failed episode only")
def evidence_only(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.analysis is not None
    assert ctx.result.analysis.evidence == ("e-t1",)


@then(parsers.parse("it proposes new resolve instructions, with {n:d} call cut off"))
def resolve_after_cut(ctx: Ctx, n: int) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.result.surface == "resolve"
    assert ctx.result.instructions.get("resolve")
    assert ctx.result.truncated == n


@then("the attempt proposes new resolve instructions")
def proposes_resolve(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused
    assert "Look the order up" in ctx.result.instructions["resolve"]
    assert ctx.result.surface == "resolve"


@then("its lines hold the diff of the instructions")
def resolve_lines(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.lines[0] == "instructions for resolve:"
    assert "+Look the order up by its id before changing it." in ctx.result.lines


@then("the attempt proposes a playbook with that item")
def proposes_playbook(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.result.playbook is not None
    assert [i.text for i in ctx.result.playbook] == [
        "Look the order up by its id before changing it."
    ]
    assert any("Look the order up by its id" in line for line in ctx.result.lines)


@then("the attempt proposes settings with the verifier and the profile's plugin")
def proposes_settings(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.result.settings is not None
    assert ctx.result.settings.sub_agents == ("verifier",)
    assert ctx.result.settings.plugins == {GUARD: GUARD_ID}
    assert any(line.startswith("sub_agents:") for line in ctx.result.lines)


@then("the attempt proposes a bundle with the guard and names no registered plugin")
def proposes_bundle(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.result.bundle is not None
    assert set(ctx.result.bundle) == {GUARD}
    assert ctx.result.plugins == {}
    assert ctx.result.surface == "code"


@then("the coding model's brief holds the analysis's aim")
def brief_holds(ctx: Ctx) -> None:
    assert ctx.coding is not None
    assert "look the order up by its id before any change" in ctx.coding.prompts[0]


@then("every call was admitted and its usage reported")
def admitted(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.reflection is not None
    assert ctx.coding is not None
    calls = len(ctx.reflection.prompts) + len(ctx.coding.prompts)
    assert len(ctx.admissions.asked) == calls
    used = {u.role: u.calls for u in ctx.result.usage}
    assert used == {REFLECT.role: len(ctx.reflection.prompts), CODING.role: len(ctx.coding.prompts)}


def test_a_playbook_prompt_reads_the_analysis_evidence_and_fits() -> None:
    """Note 138, amended 25 Oct 2026: the curator's prompt holds the evidence and fits."""
    from habitat_core.learning import LearnTask

    from habitat_learn.core.attempts import PROMPT_LIMIT

    ctx = Ctx()
    failures = tuple(
        played(LearnTask(department="retail", task_id=f"t{n}", split="train"), f"e-t{n}")
        for n in range(1, 8)
    )
    _attempt(ctx, "prompt", failures)
    ctx.analysis = _analysis("playbook", ["e-t1"])
    ctx.change = lambda _, __: ("no operations", False)
    attempt_runs(ctx)
    assert ctx.reflection is not None
    playbook_prompts = [p for p in ctx.reflection.prompts if "I keep a playbook" in p]
    assert playbook_prompts
    for found in playbook_prompts:
        assert len(found) <= PROMPT_LIMIT + 200
        assert "e-t1" in found
        assert "e-t7" not in found


# --- B138.31: an attempt addresses a pattern no earlier attempt of its layer addressed ---------


def _two_clusters(ctx: Ctx) -> tuple[str, str]:
    assert ctx.request is not None
    writes = frozenset(t.name for t in ctx.request.tools if t.kind == "write")
    found = [c.cluster.id for c in routed_clusters(ctx.request.failures, writes)]
    assert len(found) == 2, found
    return found[0], found[1]


@given(
    "a prompt attempt on failed train episodes of two clusters, after an earlier attempt on the "
    "first"
)
def prompt_attempt_two_clusters(ctx: Ctx) -> None:
    cancel = played(LearnTask(department="retail", task_id="c1", split="train"), "e1")
    _attempt(ctx, "prompt", (job("t1", "train", "fail"), cancel))
    first, second = _two_clusters(ctx)
    line = (
        f"loop 2, prompt attempt 1 (playbook): pattern: {first}; aim: verify the order first; "
        "no gain, gain +3 pts (95% interval -14 to +19 pts)"
    )
    ctx.request = ctx.request.model_copy(update={"earlier": (line,)}) if ctx.request else None
    ctx.data["clusters"] = (first, second)


def _naming(pattern: str) -> str:
    return fenced(
        json.dumps(
            {
                "pattern": pattern,
                "evidence": ["e-t1"],
                "surface": "playbook",
                "aim": "address the pattern",
            }
        ),
        "json",
    )


@given("the analysis names the first cluster, then the second")
def analysis_first_then_second(ctx: Ctx) -> None:
    first, second = ctx.data["clusters"]
    ctx.analysis = lambda n: _naming(first if n == 1 else second)


@given("the analysis names the first cluster every time")
def analysis_first_always(ctx: Ctx) -> None:
    first, _ = ctx.data["clusters"]
    ctx.analysis = lambda _: _naming(first)


@then("the analysis was asked twice, the second time naming the second cluster as not addressed")
def analysis_asked_twice(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    asked = [p for p in ctx.reflection.prompts if p.startswith("You analyse ")]
    assert len(asked) == 2
    _, second = ctx.data["clusters"]
    assert "already addressed" in asked[1]
    assert second in asked[1].split("could not be used:")[-1]


@then("the attempt's analysis names the second cluster")
def analysis_names_second(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.analysis is not None
    assert ctx.result.analysis.pattern == ctx.data["clusters"][1]
    assert not ctx.result.refused


# --- Design note 141: the located turn and variants ---------------------------------------------

WENT_WRONG = (
    "went wrong at action 8: modify_pending_order_items with item ids no expected action names"
)


@given("a prompt attempt on failed train episodes whose first went wrong at action 8")
def attempt_with_turn(ctx: Ctx) -> None:
    from habitat_core.lab_types import LocatedTurn

    turn = LocatedTurn(
        kind="wrong_write", action=8, turn=15, tool="modify_pending_order_items", text=WENT_WRONG
    )
    _attempt(
        ctx, "prompt", (job("t1", "train", "fail"), job("t2", "train", "fail")),
        turns={"e-t1": turn},
    )  # fmt: skip


@then(parsers.parse('the analysis prompt holds "{text}"'))
def analysis_holds(ctx: Ctx, text: str) -> None:
    assert ctx.reflection is not None
    assert text in ctx.reflection.prompts[0], ctx.reflection.prompts[0][-3000:]


@given("a prompt attempt on failed train episodes, asking for 3 variants")
def prompt_variants(ctx: Ctx) -> None:
    _attempt(ctx, "prompt", (job("t1", "train", "fail"), job("t2", "train", "fail")), variants=3)


@given("the curator adds a different item on each call")
def curator_varies(ctx: Ctx) -> None:
    texts = (
        "Look the order up by its id before changing it.",
        "Confirm the new items with the customer before the exchange.",
        "Read the order's status before any write.",
    )

    def change(_: str, n: int) -> tuple[str, bool]:
        operation = {
            "op": "add", "type": "strategy", "scope": {"department": "retail"},
            "text": texts[(n - 2) % len(texts)], "episodes": ["e-t1"],
        }  # fmt: skip
        return fenced(json.dumps([operation]), "json"), False

    ctx.change = change


@then(
    parsers.parse(
        "the attempt proposes a playbook and {n:d} more variants, each adding a different item"
    )
)
def playbook_variants(ctx: Ctx, n: int) -> None:
    result = ctx.result
    assert result is not None
    assert not result.refused, result.refused
    assert result.playbook is not None
    assert len(result.variants) == n, result.variants
    added = {i.text for i in result.playbook} - {i.text for i in ACTIVE.playbook}
    seen = [added]
    for variant in result.variants:
        assert variant.playbook is not None
        found = {i.text for i in variant.playbook} - {i.text for i in ACTIVE.playbook}
        assert found not in seen, found
        seen.append(found)


@then("each later variant was asked for with the earlier variants' changes")
def asked_with_earlier(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    later = [p for p in ctx.reflection.prompts if "different change" in p]
    assert len(later) == 2, len(later)
    assert "Look the order up by its id before changing it." in later[0]
    assert "Confirm the new items" in later[1]


@then("the attempt proposes a playbook and no more variants")
def no_more_variants(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.playbook is not None
    assert ctx.result.variants == ()


@given(
    "a harness attempt on failed train episodes, its profile naming a plugin, asking for 2 variants"
)
def harness_variants(ctx: Ctx) -> None:
    profile = HarnessProfile(
        agent="ava", harness=HARNESS, settings=HarnessSettings(plugins={GUARD: GUARD_ID})
    )
    _attempt(ctx, "harness", (job("t1", "train", "fail"),), profile=profile, variants=2)


@given(
    "the reflection model answers settings with the verifier sub-agent added, then with "
    "max_steps 30"
)
def settings_vary(ctx: Ctx) -> None:
    def change(_: str, n: int) -> tuple[str, bool]:
        return (_settings(sub_agents=["verifier"]) if n <= 2 else _settings(max_steps=30)), False

    ctx.change = change


@then(
    parsers.parse("the attempt proposes settings and {n:d} more variant, its plugin kept in each")
)
def settings_variants(ctx: Ctx, n: int) -> None:
    result = ctx.result
    assert result is not None
    assert not result.refused, result.refused
    assert result.settings is not None
    assert len(result.variants) == n, result.variants
    for found in (result.settings, *(v.settings for v in result.variants)):
        assert found is not None
        assert found.plugins == {GUARD: GUARD_ID}
    assert result.variants[0].settings is not None
    assert result.variants[0].settings.max_steps == 30


# --- B144.33 ---------------------------------------------------------------------------------


@given("a prompt attempt with no failed episode and two passed train episodes")
def prompt_attempt_passed(ctx: Ctx) -> None:
    _attempt(ctx, "prompt", (), passes=(job("p1", "train", "pass"), job("p2", "train", "pass")))


@then(
    "its prompts read the passed episodes, ask to keep the agent's decisions right and make it "
    "faster, and never say it failed"
)
def prompts_passed(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.reflection is not None
    prompts = ctx.reflection.prompts
    assert len(prompts) >= 2
    for prompt in prompts:
        assert "### Passed train episodes" in prompt
        assert "### Failed train episodes" not in prompt
        assert "No failed episode was recorded" not in prompt
        assert "the decisions it got right" in prompt
        assert "faster" in prompt
        assert "failed" not in prompt.split("### Passed train episodes")[0].lower()
    assert any("s-p1" in p or "p1" in p for p in prompts)


# --- B144.38 ---------------------------------------------------------------------------------


@then(
    "every prompt of the attempt names the failure point and the canary and says the change is "
    "measured there"
)
def prompts_measured(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert not ctx.result.refused, ctx.result.refused
    assert ctx.reflection is not None
    prompts = ctx.reflection.prompts
    assert len(prompts) >= 2
    for prompt in prompts:
        assert MEASURED in prompt
        assert "it must change the agent's answer at each failure point" in prompt
        assert "keep the agent's answer at each canary" in prompt
        for line in SCREENED_AT:
            assert f"- {line}" in prompt
    assert ctx.request is not None
    assert ctx.request.model_dump(mode="json")["screened_at"] == list(SCREENED_AT)


@then("no prompt of the attempt says where the change is measured")
def prompts_unmeasured(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    assert ctx.reflection.prompts
    assert not any(MEASURED in p for p in ctx.reflection.prompts)
    assert ctx.request is not None
    assert "screened_at" not in ctx.request.model_dump(mode="json")


# --- B156.21 ---------------------------------------------------------------------------------


@given(
    "a prompt attempt with no failed episode and two passed train episodes, for an agent at the "
    "retail department"
)
def prompt_attempt_passed_at_retail(ctx: Ctx) -> None:
    # B156.21: an agent on the efficiency route (B144.33) has no failed episode to name its
    # department; the request names it.
    _attempt(
        ctx, "prompt", (), passes=(job("p1", "train", "pass"), job("p2", "train", "pass")),
        departments=("retail",),
    )  # fmt: skip


@given("the curator adds an item to the retail department citing a passed episode")
def curator_adds_passed(ctx: Ctx) -> None:
    operation = {
        "op": "add",
        "type": "strategy",
        "scope": {"department": "retail"},
        "text": "Look the order up by its id before changing it.",
        "episodes": ["e-p1"],
    }
    ctx.change = lambda _, __: (fenced(json.dumps([operation]), "json"), False)


@then("the curator's prompt names the retail department as the agent's")
def curator_names_retail(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    curator = [p for p in ctx.reflection.prompts if "### The agent's departments" in p]
    assert curator, "no curator prompt"
    assert "### The agent's departments\n\n- retail\n" in curator[-1]


# --- Design note 156, D7: one hypothesis per writing step ---------------------------------------


@when("the loop's plan is asked for its context, harness and environment steps")
def ask_steps(ctx: Ctx) -> None:
    _plan(ctx, attempts=4, steps=("context", "harness", "environment"))


@then("the planner's prompt names the model phase and no writing step")
def names_phase(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    prompt = ctx.reflection.prompts[0]
    assert "the model phase" in prompt
    assert "the context step" not in prompt


@then(
    "the planner's prompt names the context, harness and environment steps in that order, one "
    "hypothesis each, and no phase"
)
def names_steps(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    prompt = ctx.reflection.prompts[0]
    assert "phase" not in prompt
    places = [prompt.index(f"the {s} step") for s in ("context", "harness", "environment")]
    assert places == sorted(places)
    assert "one hypothesis per step" in prompt


@then(parsers.parse("the plan holds {n:d} hypotheses"))
def holds(ctx: Ctx, n: int) -> None:
    assert ctx.plan is not None
    assert len(ctx.plan.hypotheses) == n


# --- Design note 158 (B158.16): the planner names a failure class ------------------------------


@given(
    parsers.parse(
        'the planner answers a plan naming the class "{statement}" over tasks {tasks} at the '
        "{layer}"
    )
)
def plan_class(ctx: Ctx, statement: str, tasks: str, layer: str) -> None:
    named = [t.strip() for t in tasks.replace(" and ", ", ").split(",")]
    data = {
        "summary": "Learn the class.", "focus": statement, "hypotheses": ["a", "b", "c"],
        "avoid": [], "class": {"statement": statement, "tasks": named, "layer": layer,
                               "reason": "a capability is missing"},
    }  # fmt: skip
    ctx.reflection = ScriptedLM(lambda _, __: (fenced(json.dumps(data), "json"), False))


@when(
    parsers.parse("the loop's plan is asked for its steps and a class of at least {least:d} tasks")
)
def ask_class(ctx: Ctx, least: int) -> None:
    request = PlanRequest(
        round="lab-s0-1-plan", loop=1, phase="prompt", attempts=3,
        steps=("context", "harness", "environment"),
        dossier=("The survey: Dev played 22 tasks alone.",), reflection=REFLECT,
        jobs_url="http://jobs", classes=least,
    )  # fmt: skip
    ctx.plan = run_plan(request, ctx.models(), log=lambda _: None)


@then(
    parsers.parse(
        "the planner's prompt asks for one failure class of at least {least:d} tasks, without "
        "any task's specifics"
    )
)
def prompt_asks_class(ctx: Ctx, least: int) -> None:
    assert ctx.reflection is not None
    prompt = ctx.reflection.prompts[0]
    assert "one failure class" in prompt
    assert f"at least {least} of the tasks" in prompt
    assert "no task's identifiers, names, places, dates or amounts" in prompt


@then(parsers.parse('the plan names the class "{statement}" over tasks {tasks} at the {layer}'))
def plan_names_class(ctx: Ctx, statement: str, tasks: str, layer: str) -> None:
    assert ctx.plan is not None, ctx.plan
    assert ctx.plan.failure_class is not None, ctx.plan
    named = tuple(t.strip() for t in tasks.replace(" and ", ", ").split(","))
    found = ctx.plan.failure_class
    assert (found.statement, found.tasks, found.layer) == (statement, named, layer)
    assert found.reason == "a capability is missing"


@then("the planner's prompt does not ask for a failure class and the plan names none")
def no_class(ctx: Ctx) -> None:
    assert ctx.reflection is not None
    assert "one failure class" not in ctx.reflection.prompts[0]
    assert ctx.plan is not None
    assert ctx.plan.failure_class is None
