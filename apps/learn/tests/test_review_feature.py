"""Step definitions for features/review.feature (design note 159, "How steps 4 and 5 are
built": B159.92).

Offline. The module is the real `dspy.RLM` on the package's local interpreter, named
explicitly; the models are scripted and the tool is a plain function.
"""

import inspect
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_asks import ReviewAnswer, ReviewAsk
from habitat_core.harness_records import AgentCaps
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.review import CONTRACT, INSTRUCTIONS, review_inputs, review_of
from habitat_learn.shell.review import run_review
from habitat_learn.shell.rounds import Rounds

from .harness_agents import (
    CLASS,
    OTHER,
    READER,
    RECORD,
    RUNNER,
    Agents,
    action,
    review_ask,
    the_diagnosis,
)

scenarios("review.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

REASONS = "The query selects 12 cases, 9 failed; in 8 of them the refund came before the lookup."
REVIEWS: dict[str, object] = {
    "that is a text": "supported",
    'with the verdict "maybe"': {"verdict": "maybe", "reasons": REASONS},
    "with no verdict": {"reasons": REASONS},
    "with no reasons": {"verdict": "supported", "reasons": " "},
    "that is a duplicate of no record": {"verdict": "duplicate", "reasons": REASONS},
    "that is a duplicate of an unknown record": {
        "verdict": "duplicate",
        "duplicate_of": "sha256:unknown",
        "reasons": REASONS,
    },
    "that is a duplicate of itself": {
        "verdict": "duplicate",
        "duplicate_of": RECORD,
        "reasons": REASONS,
    },
    "that is a duplicate by the class's words": {
        "verdict": "duplicate",
        "duplicate_of": "late refunds",
        "reasons": REASONS,
    },
    "that is supported and names a duplicate": {
        "verdict": "supported",
        "duplicate_of": OTHER,
        "reasons": REASONS,
    },
    # Design note 174 (B174.3): reasons given as a list.
    "with an empty list of reasons": {"verdict": "supported", "reasons": []},
    "with a list of blank reasons": {"verdict": "supported", "reasons": [" ", ""]},
    "with a list of reasons holding a number": {
        "verdict": "supported",
        "reasons": ["The query selects 12 cases.", 12],
    },
    "with a list of reasons": {
        "verdict": "supported",
        "reasons": [" The query selects 12 cases, 9 failed. ", "", "In 8 the refund came first."],
    },
}


class Ctx(Agents):
    queries: list[str] | None = None
    functions: tuple[Any, ...] = ()
    answer: ReviewAnswer | None = None
    read: Any = None

    def ask(self) -> ReviewAsk:
        return review_ask()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def answer(ctx: Ctx) -> ReviewAnswer:
    assert ctx.answer is not None
    return ctx.answer


def _submit(review: dict[str, Any]) -> str:
    return action("Answer.", f"SUBMIT(review={review!r})")


@given("a review ask for a diagnosis, with one other diagnosis")
def an_ask(ctx: Ctx) -> None:
    ask = ctx.ask()
    assert (ask.kind, ask.record, ask.others) == ("diagnosis", RECORD, (f"{OTHER}: late refunds",))
    # Were the record itself listed among the others, it would still be no duplicate of itself.
    listed = ask.model_copy(update={"others": (*ask.others, f"{RECORD}: {CLASS}")})
    assert review_of(REVIEWS["that is a duplicate of itself"], listed) == review_of(
        REVIEWS["that is a duplicate of itself"], ask
    )


@when(parsers.parse("the submitted review {review} is read"))
def read_review(ctx: Ctx, review: str) -> None:
    ctx.read = review_of(REVIEWS[review], ctx.ask())


@then(parsers.parse('the review is refused because "{reason}"'))
def refused_because(ctx: Ctx, reason: str) -> None:
    assert isinstance(ctx.read, str)
    assert reason in ctx.read


@then(parsers.parse('the review is read as "{verdict}" with its reasons one to a line'))
def read_as(ctx: Ctx, verdict: str) -> None:
    assert ctx.read == (
        verdict,
        None,
        "The query selects 12 cases, 9 failed.\nIn 8 the refund came first.",
    )


@given("a reviewer whose model cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = ()


@given(parsers.parse('a reviewer scripted to submit a duplicate of "{record}"'))
def duplicate_of_unknown(ctx: Ctx, record: str) -> None:
    ctx.scripts[RUNNER.role] = (
        _submit({"verdict": "duplicate", "duplicate_of": record, "reasons": REASONS}),
    )


@given("a reviewer scripted to submit a duplicate of the other diagnosis")
def duplicate_of_other(ctx: Ctx) -> None:
    duplicate_of_unknown(ctx, OTHER)


@given(parsers.parse('a reviewer scripted to submit "{verdict}"'))
def submits(ctx: Ctx, verdict: str) -> None:
    ctx.scripts[RUNNER.role] = (_submit({"verdict": verdict, "reasons": REASONS}),)


@given(parsers.parse('a tool "{name}" that counts the class'))
def counting_tool(ctx: Ctx, name: str) -> None:
    queries: list[str] = []
    ctx.queries = queries

    def traces_query(sql: str) -> dict[str, Any]:
        """Rows of the record's views for one SELECT."""
        queries.append(sql)
        return {"rows": [[12]]}

    assert traces_query.__name__ == name
    ctx.functions = (traces_query,)


@given(parsers.parse('a reviewer scripted to count the class and submit "{verdict}"'))
def counts_and_submits(ctx: Ctx, verdict: str) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Count the class myself.",
            "import json\n"
            'query = json.loads(content)["class_query"]\n'
            'print(traces_query(sql=f"SELECT count(*) FROM ({query}) AS found"))',
        ),
        _submit({"verdict": verdict, "duplicate_of": None, "reasons": REASONS}),
    )


@when("the review is asked for")
def asked(ctx: Ctx) -> None:
    ctx.answer = run_review(ctx.ask(), tools=ctx.functions, **ctx.options())


@then("the review answer's error names the failure")
def error_named(ctx: Ctx) -> None:
    assert "cannot be reached" in (answer(ctx).error or "")


@then(parsers.parse('the review answer\'s error says "{text}"'))
def error_says(ctx: Ctx, text: str) -> None:
    assert (answer(ctx).error or "").startswith(text)


@then("the review answer holds no verdict")
def no_verdict(ctx: Ctx) -> None:
    assert (answer(ctx).verdict, answer(ctx).duplicate_of, answer(ctx).reasons) == (None, None, "")


@then("the review answer has no error")
def no_error(ctx: Ctx) -> None:
    assert answer(ctx).error is None


@then(parsers.parse('the verdict is "{verdict}" with the agent\'s reasons and no duplicate'))
def verdict_is(ctx: Ctx, verdict: str) -> None:
    assert (answer(ctx).verdict, answer(ctx).duplicate_of, answer(ctx).reasons) == (
        verdict,
        None,
        REASONS,
    )


@then(parsers.parse('the verdict is "{verdict}" of the other diagnosis'))
def duplicate_is(ctx: Ctx, verdict: str) -> None:
    assert (answer(ctx).verdict, answer(ctx).duplicate_of) == (verdict, OTHER)
    assert answer(ctx).reasons == REASONS


@then("the class's query was run from the interpreter")
def query_run(ctx: Ctx) -> None:
    assert ctx.queries == [f"SELECT count(*) FROM ({the_diagnosis().class_query}) AS found"]
    assert "[[12]]" in ctx.main().prompts[1]


@then(parsers.parse("the review answer reports {n:d} iterations and its usage"))
def reports(ctx: Ctx, n: int) -> None:
    assert answer(ctx).iterations == n
    by_role = {found.role: found for found in answer(ctx).usage}
    assert by_role[RUNNER.role].calls == n


@then(
    "the reviewer was given the record's id, its kind, its content as recorded and the other "
    "diagnoses"
)
def given_record(ctx: Ctx) -> None:
    ask = ctx.ask()
    assert ctx.inputs == review_inputs(ask)
    assert (ctx.inputs["record"], ctx.inputs["kind"]) == (RECORD, "diagnosis")
    assert json.loads(ctx.inputs["content"]) == ask.content
    assert ctx.inputs["others"] == [f"{OTHER}: late refunds"]
    assert ctx.inputs["contract"] == CONTRACT


@then("nothing else of the ask reaches it, and no ask has a field for a trajectory")
def nothing_else(ctx: Ctx) -> None:
    assert list(inspect.signature(review_inputs).parameters) == ["ask"]
    assert set(ctx.inputs) == {"record", "kind", "content", "others", "contract"}
    assert ctx.tools() == [], "the review holds the reading tools its ask lists, and no other"
    for name in ReviewAsk.model_fields:
        assert not any(word in name for word in ("trajectory", "reasoning", "author", "held"))


@then(
    "its instructions say to count the class itself, to look for cases the cause does not "
    "explain and to check for a duplicate"
)
def instructions_say(ctx: Ctx) -> None:
    assert ctx.signature.instructions == INSTRUCTIONS
    assert "count the class yourself" in INSTRUCTIONS
    assert "look for cases its cause does not explain" in INSTRUCTIONS
    assert "check `others` for a diagnosis it repeats" in INSTRUCTIONS
    assert "you are not given how its author reached it" in INSTRUCTIONS
    assert "count the cases yourself" in CONTRACT
    assert "A duplicate." in CONTRACT


@when(
    parsers.parse('control\'s review ask with the two models and the caps is posted to "{path}"'),
    target_fixture="posted",
)
def post_ask(ctx: Ctx, path: str, tmp_path: Any) -> tuple[Any, Any, Any, Any]:
    caps = {"tokens": 500_000, "iterations": 12, "second_model_calls": 30}
    ask = ctx.ask()
    said = ReviewAnswer(verdict="duplicate", duplicate_of=OTHER, reasons=REASONS, iterations=3)
    received: list[ReviewAsk] = []

    def run(given: ReviewAsk) -> ReviewAnswer:
        received.append(given)
        return said

    with TestClient(create_app(Rounds(root=tmp_path), review=run)) as client:
        body = ask.model_dump(mode="json", exclude={"model", "second_model", "caps"})
        response = client.post(
            path,
            json={
                **body,
                "model": RUNNER.model_dump(mode="json"),
                "second_model": READER.model_dump(mode="json"),
                "caps": caps,
            },
        )
    return response, received, ask.model_copy(update={"caps": AgentCaps(**caps)}), said


@then("the answer is 200 and is what the review's run returned")
def answered(posted: tuple[Any, Any, Any, Any]) -> None:
    response, received, expected, said = posted
    assert response.status_code == 200, response.text
    assert received == [expected], "the ask reached the agent as control sent it"
    assert response.json() == said.model_dump(mode="json")
