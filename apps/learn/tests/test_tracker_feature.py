"""Step definitions for features/tracker.feature (design note 159, "How step 3 is built":
B159.56, B159.57, B159.70).

Offline. The module is the real `dspy.RLM` on the package's local interpreter, named
explicitly; the models are scripted and the `memory` server is an in-process MCP server that
answers as the stack's does: JSON text for a write it made, a tool error for one it refuses.
"""

import inspect
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_asks import TrackAnswer, TrackAsk
from habitat_core.harness_records import AgentCaps, MemoryEntry
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.tracker import CONTRACT, ENTRIES_LIMIT, INSTRUCTIONS, track_inputs
from habitat_learn.shell.rounds import Rounds
from habitat_learn.shell.tracker import run_track

from .harness_agents import (
    CLASS,
    READER,
    RECORD,
    RUNNER,
    Agents,
    Memory,
    action,
    address,
    track_ask,
)

scenarios("tracker.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

TRIED = "ava: refunds without a lookup, loop 2"
TRIED_CONTENT = "Tried a lookup procedure for exchanges; refused at its trial, 2 of 6 against 3."
TRIED_ABOUT: dict[str, JsonValue] = {"agent": "ava", "class": CLASS, "verdict": "refused_at_trial"}
PRECEDENT_CONTENT = "Lever context; a lookup procedure; refused at its trial."
PRECEDENT_ABOUT: dict[str, JsonValue] = {
    "class": CLASS,
    "lever": "context",
    "verdict": "refused_at_trial",
}
EARLIER = "ava: earlier"
EARLIER_CONTENT = "Superseded by learning loop 2: the rule for one decision was not tried again."
SUMMARY = "The lookup procedure did not pass its trial; the class stays open."
REMEMBER_TRIED = (
    f'memory_remember(bank="agent", entry={TRIED!r}, content={TRIED_CONTENT!r}, '
    f"about={TRIED_ABOUT!r})"
)


class Ctx(Agents):
    memory: Memory | None = None
    answer: TrackAnswer | None = None

    def ask(self) -> TrackAsk:
        return track_ask(servers=(address("memory"),) if self.memory is not None else ())


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def memory(ctx: Ctx) -> Memory:
    assert ctx.memory is not None
    return ctx.memory


def answer(ctx: Ctx) -> TrackAnswer:
    assert ctx.answer is not None
    return ctx.answer


@given("a track ask for a loop that was refused at its trial")
def an_ask(ctx: Ctx) -> None:
    assert ctx.ask().result.verdict == "refused_at_trial"


@given("a tracker whose model cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = ()


def _serve(ctx: Ctx, held: Memory) -> None:
    ctx.memory = held
    ctx.served["memory"] = held.server()


@given("a memory server")
def a_memory(ctx: Ctx) -> None:
    _serve(ctx, Memory())


@given(parsers.parse('a memory server that refuses the bank "{bank}"'))
def refusing_memory(ctx: Ctx, bank: str) -> None:
    _serve(ctx, Memory(refuses=(bank,)))


@given(parsers.parse('a memory server that holds the entry "{entry}" in the bank "{bank}"'))
def holding_memory(ctx: Ctx, entry: str, bank: str) -> None:
    _serve(ctx, Memory(entries={(bank, entry): 1}))


def _submit(entries: list[dict[str, str]]) -> str:
    return action("Answer.", f"SUBMIT(summary={SUMMARY!r}, entries={entries!r})")


@given(
    parsers.parse(
        'a tracker scripted to write to the bank "{refused}", then to "{bank}", and submit'
    )
)
def writes_refused(ctx: Ctx, refused: str, bank: str) -> None:
    assert bank == "agent"
    ctx.scripts[RUNNER.role] = (
        action(
            "Write.",
            "try:\n"
            f'    memory_remember(bank={refused!r}, entry="a strategy", content="Not mine.")\n'
            "except Exception as error:\n"
            '    print("refused:", error)\n'
            f"print({REMEMBER_TRIED})",
        ),
        _submit([{"bank": "agent", "entry": TRIED}]),
    )


@given("a tracker scripted to write five entries and submit")
def writes_five(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Write.",
            "for n in range(5):\n"
            "    try:\n"
            '        memory_remember(bank="agent", entry=f"entry {n}", content="What was tried.")\n'
            "    except Exception as error:\n"
            '        print("refused:", error)',
        ),
        _submit([]),
    )


@given(
    "a tracker scripted to read the banks, remember two entries, edit the earlier one and submit"
)
def reads_and_writes(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action(
            "Read the banks.",
            'print(memory_read(bank="agent", search="ava"))\n'
            f'print(memory_read(bank="precedents", about={{"class": {CLASS!r}}}))',
        ),
        action(
            "Remember.",
            f"print({REMEMBER_TRIED})\n"
            f'print(memory_remember(bank="precedents", entry={CLASS!r}, '
            f"content={PRECEDENT_CONTENT!r}, about={PRECEDENT_ABOUT!r}, from_record={RECORD!r}))\n"
            f'print(memory_edit(bank="agent", entry={EARLIER!r}, content={EARLIER_CONTENT!r}))',
        ),
        _submit([{"bank": "agent", "entry": TRIED}]),
    )


@given("a tracker scripted to submit an entry it never wrote")
def claims(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (_submit([{"bank": "agent", "entry": "never written"}]),)


@when("the tracker agent is asked")
def asked(ctx: Ctx) -> None:
    ctx.answer = run_track(ctx.ask(), **ctx.options())


@then("the track answer's error names the failure")
def error_named(ctx: Ctx) -> None:
    assert "cannot be reached" in (answer(ctx).error or "")
    assert answer(ctx).summary == ""


@then("the track answer holds no entry")
def no_entry(ctx: Ctx) -> None:
    assert answer(ctx).entries == ()


@then("the track answer has no error")
def no_error(ctx: Ctx) -> None:
    assert answer(ctx).error is None


@then("the agent's code was given the server's refusal")
def code_refused(ctx: Ctx) -> None:
    assert "refused:" in ctx.main().prompts[1]
    assert "the tracker may not write the bank lab_agent" in ctx.main().prompts[1]
    assert [call[1]["bank"] for call in memory(ctx).written()] == ["lab_agent", "agent"]


@then(parsers.parse('the track answer\'s entries are "{entry}" at version {version:d}'))
def one_entry(ctx: Ctx, entry: str, version: int) -> None:
    assert answer(ctx).error is None
    assert [(f"{e.bank}/{e.entry}", e.version) for e in answer(ctx).entries] == [(entry, version)]


@then(parsers.parse("the memory server was asked to write {n:d} entries"))
def asked_to_write(ctx: Ctx, n: int) -> None:
    assert len(memory(ctx).written()) == n == ENTRIES_LIMIT


@then(parsers.parse("the track answer holds {n:d} entries"))
def holds_entries(ctx: Ctx, n: int) -> None:
    assert [e.entry for e in answer(ctx).entries] == [f"entry {i}" for i in range(n)]


@then(parsers.parse('the agent\'s code was told "{text}"'))
def code_told(ctx: Ctx, text: str) -> None:
    assert "refused: " in ctx.main().prompts[1]
    assert text in ctx.main().prompts[1]


@then("the memory server was read before it was written")
def read_first(ctx: Ctx) -> None:
    tools = [call[0] for call in memory(ctx).calls]
    assert tools == ["read", "read", "remember", "remember", "edit"]


@then(
    parsers.parse(
        'the track answer\'s entries are, in order, "{first}" at version {a:d}, "{second}" at '
        'version {b:d} and "{third}" at version {c:d}'
    )
)
def three_entries(ctx: Ctx, first: str, a: int, second: str, b: int, third: str, c: int) -> None:
    found = [(f"{e.bank}/{e.entry}", e.version) for e in answer(ctx).entries]
    assert found == [(first, a), (second, b), (third, c)]


@then("each entry holds the content and what it is about as the server was given them")
def entries_hold(ctx: Ctx) -> None:
    assert answer(ctx).entries == (
        MemoryEntry(bank="agent", entry=TRIED, about=TRIED_ABOUT, content=TRIED_CONTENT),
        MemoryEntry(
            bank="precedents",
            entry=CLASS,
            about=PRECEDENT_ABOUT,
            content=PRECEDENT_CONTENT,
            from_record=RECORD,
        ),
        MemoryEntry(bank="agent", entry=EARLIER, version=2, content=EARLIER_CONTENT),
    )
    given = [call[1] for call in memory(ctx).written()]
    assert [(g["content"], g["about"]) for g in given] == [
        (TRIED_CONTENT, TRIED_ABOUT),
        (PRECEDENT_CONTENT, PRECEDENT_ABOUT),
        (EARLIER_CONTENT, None),
    ]


@then("the track answer's summary is the agent's own")
def summary_own(ctx: Ctx) -> None:
    assert answer(ctx).summary == SUMMARY
    assert (answer(ctx).iterations, answer(ctx).usage[0].calls) == (3, 3)


@then(
    "the agent was given the diagnosis, the plan, the change's lines, the result and "
    "control's figures"
)
def given_loop(ctx: Ctx) -> None:
    ask = ctx.ask()
    assert ctx.inputs == track_inputs(ask), "the module is sent the ask's inputs"
    assert CLASS in ctx.inputs["diagnosis"]
    assert "A lookup procedure for every exchange." in ctx.inputs["plan"]
    assert ctx.inputs["change"] == list(ask.change_lines)
    assert "Verdict: refused_at_trial" in ctx.inputs["result"]
    assert ask.result.text in ctx.inputs["result"]
    assert json.loads(ctx.inputs["figures"]) == ask.figures
    assert "learning loop 2" in ctx.inputs["loop"]
    assert RECORD in ctx.inputs["loop"]


@then(
    parsers.parse(
        "its instructions say to read the banks first, to write at most {n:d} entries and to "
        "compute no figure of its own"
    )
)
def instructions_say(n: int) -> None:
    assert n == ENTRIES_LIMIT
    assert "Read the banks first." in INSTRUCTIONS
    assert f"Write at most {n} entries." in INSTRUCTIONS
    assert "Compute no figure of your own" in INSTRUCTIONS
    assert f"At most {n} entries in all" in CONTRACT
    assert "edit it" in CONTRACT


@then(parsers.parse('the agent\'s tools include the five tools of "{server}"'))
def five_tools(ctx: Ctx, server: str) -> None:
    assert [tool for tool in ctx.tools() if tool.startswith(f"{server}_")] == [
        f"{server}_{tool}" for tool in ("edit", "index", "read", "remember", "report")
    ]


@then("the tracker's inputs are built from the ask alone")
def from_ask(ctx: Ctx) -> None:
    assert list(inspect.signature(track_inputs).parameters) == ["ask"]
    ask = ctx.ask()
    inputs = track_inputs(ask)
    assert set(inputs) == {"loop", "diagnosis", "plan", "change", "result", "figures", "contract"}
    assert inputs["contract"] == CONTRACT
    # A loop with no diagnosis and no plan says so, and holds nothing else.
    bare = track_inputs(ask.model_copy(update={"diagnosis": None, "plan": None, "record": None}))
    assert bare["diagnosis"] == "No diagnosis was made in this loop."
    assert bare["plan"] == "No plan was made in this loop."
    for text in (INSTRUCTIONS, CONTRACT):
        assert "held" not in text.lower()


@when(
    parsers.parse('control\'s body with the two models and the caps is posted to "{path}"'),
    target_fixture="posted",
)
def post_ask(ctx: Ctx, path: str, tmp_path: Any) -> tuple[Any, Any, Any, Any]:
    caps = {"tokens": 500_000, "iterations": 12, "second_model_calls": 30}
    ask = ctx.ask()
    said = TrackAnswer(
        entries=(MemoryEntry(bank="agent", entry=TRIED, about=TRIED_ABOUT, content=TRIED_CONTENT),),
        summary=SUMMARY,
        iterations=3,
    )
    received: list[TrackAsk] = []

    def run(given: TrackAsk) -> TrackAnswer:
        received.append(given)
        return said

    with TestClient(create_app(Rounds(root=tmp_path), track=run)) as client:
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


@then("the answer is 200 and is what the tracker's run returned")
def answered(posted: tuple[Any, Any, Any, Any]) -> None:
    response, received, expected, said = posted
    assert response.status_code == 200, response.text
    assert received == [expected], "the ask reached the agent as control sent it"
    assert response.json() == said.model_dump(mode="json")
