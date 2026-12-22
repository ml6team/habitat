"""Context v2 in the context round, below the feature's scenarios (design note 107 §4 to §7).
Offline: scripted job APIs and scripted reflection models.

- a module's proposal is GEPA's default reflection, byte for byte;
- the guides' answer keeps only the agent's tools, within the limit;
- the curator's prompt holds what §4 lists, and its evidence is the records' episode ids;
- a playbook absorbs each decision's counts once;
- every reflection call of a sections round is admitted on the meter (note 103);
- a stopped round's result has the same shape as a finished one's (note 102);
- the digest draft reads a model's answer and reports coverage (§6), from `python -m
  habitat_learn digest` without a job API token.
"""

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from gepa.proposer.reflective_mutation.reflection_lm import StatelessReflectionLM
from gepa.strategies.acceptance import StrictImprovementAcceptance
from habitat_core.context import AgentContext, PlaybookItem, Scope
from habitat_core.digest import PolicyDigest, PolicyRule, policy_digest_of
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.learning import (
    AdmitRequest,
    ContextRequest,
    DigestDraft,
    DigestRequest,
    JobRefused,
    LearnTask,
)
from habitat_core.playbook import ItemCount

from habitat_learn import __main__ as learner_main
from habitat_learn.core.curator import curator_prompt, digest_rules, evidence
from habitat_learn.core.guides import guides_template, read_guides
from habitat_learn.core.harness import background
from habitat_learn.core.ledger import paired_outcomes
from habitat_learn.core.reflective import records
from habitat_learn.shell.digest import draft_digest
from habitat_learn.shell.gepa_round import PairedLedger, run_round
from habitat_learn.shell.jobs import RoundStopped
from habitat_learn.shell.models import Models
from habitat_learn.shell.proposals import Proposals

from .archives import ACTIVE
from .context_jobs import CURATOR, GUIDED, GUIDES, ScriptedJobs, delta, guides, played, tool

ENDPOINT = ModelEndpoint(role="reflect.gepa", model="scripted", base_url="http://x", governed=False)
TASK = LearnTask(department="retail", task_id="1", split="train")


def request(tmp: Path | None, components: tuple[str, ...], **extra: Any) -> ContextRequest:
    return ContextRequest(
        agent="ava",
        round="r1",
        active=extra.pop("active", GUIDED),
        modules=("triage", "resolve"),
        train=tuple(
            LearnTask(department="retail", task_id=str(i), split="train") for i in range(4)
        ),
        validation=(LearnTask(department="retail", task_id="100", split="validation"),),
        budget=extra.pop("budget", 6),
        minibatch=2,
        reflection=ENDPOINT,
        jobs_url="http://jobs.invalid",
        run_dir=str(tmp / "round") if tmp is not None else None,
        components=components,
        tools=(tool("find_user"), tool("get_order")),
        departments=("retail",),
        **extra,
    )


class Absorbed:
    def pending(self, playbook: str) -> tuple[ItemCount, ...]:
        return ()

    def absorb(self, playbook: str) -> None:
        pass


# --- A module's proposal is GEPA's own -----------------------------------------------------


@pytest.mark.parametrize("preamble", [None, "Name the failed check first."])
def test_a_module_proposal_is_gepas_default_reflection(preamble: str | None) -> None:
    dataset = {"resolve": records([played(TASK, "e-1", 0.0, (), 100)], "resolve")}
    candidate = {"resolve": ACTIVE.instructions["resolve"]}
    answer = "Here it is:\n```\nFollow the policy, version 2.\n```"
    ours: list[object] = []
    theirs: list[object] = []

    def mine(prompt: object) -> str:
        ours.append(prompt)
        return answer

    def gepas(prompt: object) -> str:
        theirs.append(prompt)
        return answer

    proposals = Proposals(
        request(None, ("resolve",), reflection_preamble=preamble), mine, Absorbed(), print
    )
    found = proposals.propose(candidate, dataset, ["resolve"], ())
    template = proposals.template
    expected, _ = StatelessReflectionLM(gepas, template).reflect(candidate, dataset, ["resolve"])
    assert ours == theirs
    assert found == expected.new_texts == {"resolve": "Follow the policy, version 2."}


def test_a_module_without_records_is_not_proposed() -> None:
    calls: list[object] = []
    proposals = Proposals(request(None, ("resolve",)), calls.append, Absorbed(), print)  # type: ignore[arg-type]
    assert proposals.propose({"resolve": "x"}, {"resolve": []}, ["resolve"], ()) == {}
    assert calls == []


# --- The guides ------------------------------------------------------------------------------


def test_guides_keep_the_agents_tools_within_the_limit() -> None:
    answer = json.dumps(
        {"get_order": " Pass the user id. ", "drop_tables": "Never.", "find_user": "x" * 501}
    )
    found = read_guides(f"```json\n{answer}\n```", frozenset({"find_user", "get_order"}))
    assert found is not None
    assert found.guides == {"get_order": "Pass the user id."}
    assert [line.split(":")[0] for line in found.dropped] == ["drop_tables", "find_user"]


@pytest.mark.parametrize("answer", ["I cannot help with that.", "```\n[1, 2]\n```", "{not json}"])
def test_an_unreadable_guides_answer_gives_none(answer: str) -> None:
    assert read_guides(answer, frozenset({"get_order"})) is None


def test_the_guides_prompt_shows_the_tools_and_the_tool_errors() -> None:
    template = guides_template((tool("get_order"),), "Name the failed check first.")
    assert template.startswith("Name the failed check first.")
    assert "<curr_param>" in template
    assert "<side_info>" in template
    assert '- get_order: The get order tool.\n  Parameters: {"properties":{},"type":"object"}' in (
        template
    )
    found = records([played(TASK, "e-1", 0.0, (), 100)], "tool_guides")
    assert found[0]["Tool errors"] == (
        "get_order({'order_id': '#W2378156'}): Error: the order needs a user id"
    )


# --- The curator -----------------------------------------------------------------------------


def test_the_curator_reads_items_episodes_departments_and_rules() -> None:
    item = PlaybookItem(
        id="p3", type="recipe", scope=Scope(department="retail", tool="get_order"),
        text="Read the order with the user id.", source="person", episodes=("e-0",),
        rules=("R1",), helpful=2, harmful=1,
    )  # fmt: skip
    digest = PolicyDigest(
        policy=policy_digest_of("x"),
        rules=(PolicyRule(id="R1", kind="limit", text="Refund within 30 days.", clauses=("a.1",)),),
    )
    shown = records([played(TASK, "e-7", 0.0, (), 100)], "playbook")
    prompt = curator_prompt((item,), shown, ("retail",), {"retail": digest}, "Be brief.")
    assert prompt.startswith("Be brief.")
    assert CURATOR in prompt
    assert (
        "- p3 (recipe; retail, get_order; source person; helpful 2, harmful 1; episodes e-0; "
        "rules R1): Read the order with the user id." in prompt
    )
    assert "## Episode\ne-7" in prompt
    assert "Error: the order needs a user id" in prompt
    assert "- retail" in prompt
    assert "R1 [limit] Refund within 30 days." in prompt
    assert "Never answer with the whole playbook." in prompt
    assert '"op": "add"' in prompt
    assert '"op": "update"' in prompt
    assert '"op": "delete"' in prompt
    assert evidence(shown) == frozenset({"e-7"})
    assert digest_rules({"retail": digest}) == frozenset({"R1"})
    assert "cite no rules" in curator_prompt((), shown, ("retail",), {})


def test_validation_episodes_never_reach_the_curator() -> None:
    task = LearnTask(department="retail", task_id="9", split="validation")
    assert records([played(task, "e-9", 0.0, (), 100)], "playbook") == []


# --- The paired ledger -----------------------------------------------------------------------


def test_a_playbook_absorbs_each_decisions_counts_once() -> None:
    ledger = PairedLedger(StrictImprovementAcceptance(), (), ACTIVE)
    first, second, third = (ItemCount(item="p1", version="v", helpful=1) for _ in range(3))
    ledger.batches.extend([(first,), (second,)])
    assert ledger.pending("seed") == (first, second)
    ledger.absorb("child")
    ledger.batches.append((third,))
    assert ledger.pending("child") == (third,)
    assert ledger.pending("seed") == (first, second, third)
    assert ledger.counts() == (ItemCount(item="p1", version="v", helpful=3),)


def test_a_refused_episode_is_not_a_paired_replay() -> None:
    passed = played(TASK, "e-1", 1.0, ("p1",), 100)
    failed = played(TASK, "e-2", 0.0, (), 100)
    found = paired_outcomes(("a", "b"), [failed, None], [passed, passed])
    assert [(o.task, o.parent_passed, o.child_passed, o.child_delivered) for o in found] == [
        ("a", False, True, ("p1",))
    ]


# --- Admission, and the stop path ------------------------------------------------------------


class ScriptedLM:
    """A model whose calls answer `reply(prompt)` and report their usage, as DSPy records it."""

    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.history: list[dict[str, object]] = []

    def __call__(self, prompt: Any = None, messages: Any = None) -> list[str]:
        text = prompt if prompt is not None else messages[0]["content"]
        self.history.append({"usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        return [self.reply(text)]


class Admissions:
    def __init__(self) -> None:
        self.asked: list[AdmitRequest] = []

    def admit(self, request: AdmitRequest) -> None:
        self.asked.append(request)


def changed(start: AgentContext, context: AgentContext) -> float:
    marks = (
        context.playbook != start.playbook,
        context.exemplars != start.exemplars,
        context.tool_guides != start.tool_guides,
    )
    return sum(marks) / len(marks)


def test_every_reflection_call_of_a_sections_round_is_admitted(tmp_path: Path) -> None:
    jobs = ScriptedJobs(lambda task, context: changed(GUIDED, context))

    def reply(prompt: str) -> str:
        if CURATOR in prompt:
            return delta("strategy", jobs.train()[0].episode_id)
        if GUIDES in prompt:
            return guides("get_order")
        raise AssertionError("only the curator and the guides call the model")

    built = ScriptedLM(reply)
    admissions = Admissions()
    models = Models(build=lambda _: built, admission=admissions)
    result = run_round(
        request(
            tmp_path, ("playbook", "exemplars", "tool_guides"), budget=16, selection="current_best"
        ),
        jobs,  # type: ignore[arg-type]
        log=lambda _: None,
        models=models,
    )
    assert len(built.history) == 2, "the curator and the guides; the exemplars call nothing"
    assert len(admissions.asked) == 2
    assert all(a.role == "reflect.gepa" for a in admissions.asked)
    assert result.usage[0].calls == 2
    last = result.candidates[-1]
    assert last.playbook
    assert last.exemplars
    assert last.tool_guides == {"get_order": "Pass the user id as well when you call get_order."}


class RefusingJobs(ScriptedJobs):
    """Refuses with 409 from its `refuse_from`th episode on."""

    refuse_from: int = 1

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> Any:
        if len(self.ran) + 1 >= self.refuse_from:
            raise RoundStopped(JobRefused(cause="allowance_spent", text="spent"))
        return super().episode(task, context, seed)


def test_a_round_stopped_before_any_state_returns_the_seeds_sections() -> None:
    jobs = RefusingJobs(lambda task, context: 0.0)
    result = run_round(
        request(None, ("playbook", "resolve", "tool_guides")),
        jobs,  # type: ignore[arg-type]
        reflection=lambda _: "[]",
        log=lambda _: None,
    )
    assert result.stopped == "allowance"
    (seed,) = result.candidates
    assert seed.instructions == {"resolve": GUIDED.instructions["resolve"]}
    assert seed.playbook == ()
    assert seed.exemplars is None
    assert seed.tool_guides == GUIDED.tool_guides


def test_a_round_stopped_mid_iteration_keeps_its_finished_candidates_sections(
    tmp_path: Path,
) -> None:
    # Episode 1 is the seed's validation; iteration 1 plays 2 to 6 and its child is accepted;
    # iteration 2 is refused at its parent's minibatch.
    jobs = RefusingJobs(lambda task, context: 1.0 if context.playbook else 0.0)
    jobs.refuse_from = 7
    result = run_round(
        request(tmp_path, ("playbook",), budget=20),
        jobs,  # type: ignore[arg-type]
        reflection=lambda _: delta("pitfall", jobs.train()[0].episode_id),
        log=lambda _: None,
    )
    assert result.stopped == "allowance"
    assert [len(c.playbook or ()) for c in result.candidates] == [0, 1]
    assert all(c.instructions == {} for c in result.candidates)
    assert result.counts


# --- The harness learner no longer writes tool text (ADR-020) ----------------------------------


def test_the_harness_background_keeps_tool_notes() -> None:
    text = background(HarnessEnvelope())
    may_change = next(line for line in text.splitlines() if line.startswith("Settings you may"))
    must_keep = next(line for line in text.splitlines() if line.startswith("Settings you must"))
    assert "tool_notes" not in may_change
    assert "tool_notes" in must_keep
    assert "Tool text is context, not harness (ADR-020)" in text


# --- The digest draft -------------------------------------------------------------------------

POLICY = """# Refunds

- Refund within 30 days of delivery.
- Ask the customer to confirm before refunding.

# Handoff

Hand the customer to a person when they ask for one.
"""
RULES = [
    {"id": "R1", "kind": "limit", "text": "Refund within 30 days.", "clauses": ["refunds.1"]},
    {"id": "R2", "kind": "confirmation", "text": "Confirm first.", "clauses": ["refunds.2"]},
    {"id": "R3", "kind": "handoff", "text": "A person on request.", "clauses": ["handoff.1"]},
]


def digest_request() -> DigestRequest:
    return DigestRequest(department="retail", policy=POLICY, reflection=ENDPOINT)


def test_a_digest_draft_covers_the_policy() -> None:
    prompts: list[str] = []

    def reply(prompt: str) -> str:
        prompts.append(prompt)
        return f"```json\n{json.dumps({'rules': RULES})}\n```"

    draft = draft_digest(digest_request(), Models(build=lambda _: ScriptedLM(reply)))
    assert draft.digest is not None
    assert draft.digest.policy == policy_digest_of(POLICY)
    assert [r.id for r in draft.digest.rules] == ["R1", "R2", "R3"]
    assert draft.problems == ()
    assert draft.usage[0].calls == 1
    assert "- refunds.2: Ask the customer to confirm before refunding." in prompts[0]
    assert "- handoff: when the agent hands the customer to a person" in prompts[0]


def test_a_draft_that_misses_a_clause_reports_it() -> None:
    answer = json.dumps({"rules": RULES[:2]})
    draft = draft_digest(digest_request(), Models(build=lambda _: ScriptedLM(lambda _: answer)))
    assert draft.digest is not None
    assert draft.problems == ("uncovered clause: handoff.1",)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("I would rather not.", "the answer holds no JSON object"),
        (json.dumps({"rules": [{"id": "R1", "kind": "rule", "text": "x"}]}), "not a digest"),
    ],
)
def test_an_unreadable_draft_says_why(answer: str, problem: str) -> None:
    draft = draft_digest(digest_request(), Models(build=lambda _: ScriptedLM(lambda _: answer)))
    assert draft.digest is None
    assert draft.text == answer
    assert draft.problems
    assert all(p.startswith(problem) for p in draft.problems)


def test_the_digest_command_needs_no_job_api(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = json.dumps({"rules": RULES})
    monkeypatch.setattr(
        learner_main, "Models", lambda: Models(build=lambda _: ScriptedLM(lambda _: answer))
    )
    monkeypatch.delenv("HABITAT_JOBS_TOKEN", raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(digest_request().model_dump_json()))
    assert learner_main.main(["habitat_learn", "digest"]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    draft = DigestDraft.model_validate_json(last)
    assert draft.department == "retail"
    assert draft.digest is not None
    assert draft.problems == ()
