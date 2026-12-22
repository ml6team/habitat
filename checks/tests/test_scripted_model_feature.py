"""Bindings for features/scripted_model.feature (design note 075): the scripted model's pure
reply rules, loaded from `gateway/scripted/rules.py` by path, as its server loads them."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("scripted_model.feature")

DSPY_SYSTEM = """Your input fields are:
1. `conversation` (str): the conversation so far
Your output fields are:
1. `reply` (str): your next message to the customer
2. `tool_calls` (ToolCalls): tools to call now
    Type description of ToolCalls: a list of calls
3. `approve` (bool): true to let the write run
All interactions will be structured in the following way, with the appropriate values filled in.
"""


def load_rules(repo: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "scripted_rules", repo / "gateway/scripted/rules.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Ctx:
    def __init__(self, rules: ModuleType) -> None:
        self.rules = rules
        self.document: dict[str, Any] = {"default": "", "rules": []}
        self.replies: list[dict[str, Any]] = []


@pytest.fixture
def ctx(repo: Path) -> Ctx:
    return Ctx(load_rules(repo))


def answer(ctx: Ctx, messages: list[dict[str, str]]) -> str:
    found = ctx.rules.completion(ctx.document, {"model": "fake-model", "messages": messages})
    ctx.replies.append(found)
    return str(found["choices"][0]["message"]["content"])


@given(parsers.parse('rules with a default reply "{text}"'))
def default_reply(ctx: Ctx, text: str) -> None:
    ctx.document["default"] = text


@given(parsers.parse('rules with a rule for "{when}" giving "{field}" the value "{value}"'))
def field_rule(ctx: Ctx, when: str, field: str, value: str) -> None:
    ctx.document["rules"].append({"when": [when], "fields": {field: value}})


@given(
    parsers.parse('rules with a rule for "{when}" capturing "{pattern}" into a reply "{template}"')
)
def capture_rule(ctx: Ctx, when: str, pattern: str, template: str) -> None:
    ctx.document["rules"].append({"when": [when], "capture": [pattern], "reply": template})


@when("a request matches no rule")
def no_match(ctx: Ctx) -> None:
    answer(ctx, [{"role": "user", "content": "Something nobody wrote a rule for."}])


@then(parsers.parse('the reply is "{text}"'))
def reply_is(ctx: Ctx, text: str) -> None:
    assert ctx.replies[-1]["choices"][0]["message"]["content"] == text


@when(
    parsers.parse(
        'a DSPy request declares the output fields "reply" (str), "tool_calls" (ToolCalls) and '
        '"approve" (bool)'
    )
)
def dspy_request(ctx: Ctx) -> None:
    answer(ctx, [{"role": "system", "content": DSPY_SYSTEM}, {"role": "user", "content": "Hi"}])


def sections(ctx: Ctx) -> dict[str, str]:
    text = ctx.replies[-1]["choices"][0]["message"]["content"]
    found = dict(re.findall(r"\[\[ ## (\w+) ## \]\]\n?(.*?)(?=\n\n\[\[|\Z)", text, re.DOTALL))
    return {k: v.strip() for k, v in found.items()}


@then(
    'the reply holds the fields "reply", "tool_calls" and "approve" in DSPy\'s format, ending '
    "with completed"
)
def all_fields(ctx: Ctx) -> None:
    text = ctx.replies[-1]["choices"][0]["message"]["content"]
    assert list(sections(ctx)) == ["reply", "tool_calls", "approve", "completed"]
    assert text.endswith("[[ ## completed ## ]]")


@then(parsers.parse('"{field}" is "{value}"'))
def field_is(ctx: Ctx, field: str, value: str) -> None:
    assert sections(ctx)[field] == value


@then('"approve" is a boolean and "tool_calls" holds no call')
def neutral_values(ctx: Ctx) -> None:
    found = sections(ctx)
    assert found["approve"] in ("true", "false")
    assert json.loads(found["tool_calls"]) == {"tool_calls": []}


@when("the same request is answered twice")
def twice(ctx: Ctx) -> None:
    for _ in range(2):
        answer(ctx, [{"role": "user", "content": "The same question."}])


@then("both replies are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.replies[0] == ctx.replies[1]


@then("each reports prompt and completion tokens")
def usage(ctx: Ctx) -> None:
    for found in ctx.replies:
        assert found["usage"]["prompt_tokens"] > 0
        assert found["usage"]["completion_tokens"] > 0


@when(parsers.parse('a request mentions "{text}"'))
def mentions(ctx: Ctx, text: str) -> None:
    answer(ctx, [{"role": "user", "content": f"Episode notes: {text} failed."}])


def test_the_library_desk_script_makes_its_one_difference(repo: Path, ctx: Ctx) -> None:
    """The desk's script (note 075): Robin looks the member up, reads the account, then hands
    over; only with the line GEPA's scripted reflection adds does it name the member it found
    and decline a renewal at its limit, at the same number of calls. The reflection keeps the
    instruction it was shown and adds that line."""
    ctx.document = json.loads((repo / "fixtures/library-desk/scripted/replies.json").read_text())
    system = DSPY_SYSTEM.replace("3. `approve` (bool): true to let the write run\n", "")
    opening = "Customer: Hi, Quentin Lefebvre, quentin.lefebvre@example.org. I was charged 12."
    found = (
        'Agent called find_member({"query":"quentin.lefebvre@example.org"})\n'
        'Tool result: {"members":[{"email":"q@example.org","member_id":"M1019"}]}'
    )
    account = 'Agent called get_loans({"member_id":"M1019"})\nTool result: {"loans":[]}'

    def calls(instructions: str, conversation: str) -> list[dict[str, Any]]:
        text = answer(ctx, [{"role": "system", "content": instructions + "\n" + system},
                            {"role": "user", "content": conversation}])  # fmt: skip
        section = text.split("[[ ## tool_calls ## ]]\n", 1)[1].split("\n\n", 1)[0]
        return list(json.loads(section)["tool_calls"])

    seed = "Follow the policy."
    assert calls(seed, opening) == [
        {"name": "find_member", "args": {"query": "quentin.lefebvre@example.org"}}
    ]
    assert calls(seed, f"{opening}\n{found}") == [
        {"name": "get_loans", "args": {"member_id": "M1019"}}
    ]
    handed = calls(seed, f"{opening}\n{found}\n{account}")
    assert handed[0]["name"] == "transfer_to_librarian"
    assert handed[0]["args"]["member_id"] == ""
    reflection = (
        "I provided an assistant with the following instructions to perform a task for me:\n"
        "```\nFollow the policy.\n```\n...\nProvide the new instructions within ``` blocks."
    )
    line = answer(ctx, [{"role": "user", "content": reflection}]).strip("`\n")
    assert line.startswith("Follow the policy. ")
    careful = calls(line, f"{opening}\n{found}\n{account}")
    assert careful[0]["args"]["member_id"] == "M1019"
    at_limit = "Customer: Hi. Could I keep Little Women a while?\n" + found + "\n" + account
    assert calls(line, at_limit.replace('"loans":[]', '"loans":[{"renewals":2}]')) == []
    assert calls(line, f"{opening}\n{found}\n{account}\n" + '{"status":"transferred"}') == []
