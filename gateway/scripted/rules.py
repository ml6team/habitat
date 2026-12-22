"""Reply rules for the scripted model (design note 075). Pure; standard library only.

A rules document is JSON: a `default` reply and `rules`, each with `when` (substrings that must
all occur in the request's text), optional `capture` (regular expressions whose first group is
put into the reply as {1}, {2}, ...) and either `reply` (text) or `fields` (values for DSPy's
output fields). The first rule that matches answers; a request no rule matches gets the
default. DSPy fields a rule does not give get a neutral value for their type.
"""

import json
import re
from collections.abc import Mapping, Sequence

OUTPUT_FIELDS = "Your output fields are:"
FIELD_LINE = re.compile(r"^\d+\. `(\w+)` \(([^)]*\)?)\)", re.MULTILINE)

Document = Mapping[str, object]


def message_text(message: Mapping[str, object]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, Mapping) and part.get("type") == "text"
        ]
        return "\n".join(parts)
    return ""


def conversation(messages: Sequence[Mapping[str, object]]) -> str:
    return "\n\n".join(message_text(m) for m in messages)


def output_fields(text: str) -> list[tuple[str, str]]:
    """DSPy's declared output fields, in order: (name, type), from its system message."""
    start = text.find(OUTPUT_FIELDS)
    if start < 0:
        return []
    section = text[start + len(OUTPUT_FIELDS) :]
    end = section.find("All interactions will be structured")
    return FIELD_LINE.findall(section if end < 0 else section[:end])


def neutral(kind: str) -> str:
    """A value DSPy parses for a field of this type, saying nothing."""
    if kind == "bool":
        return "false"
    if kind in ("int", "float"):
        return "0"
    if kind == "ToolCalls":
        return json.dumps({"tool_calls": []})
    if kind.startswith(("list", "tuple")):
        return "[]"
    if kind.startswith("dict"):
        return "{}"
    found = re.match(r"Literal\[(['\"])(.*?)\1", kind)
    if found:
        return found.group(2)
    return ""


def fill(template: str, captures: Sequence[str]) -> str:
    """{1}, {2}, ... become the captured values; other braces stay as written."""

    def put(match: re.Match[str]) -> str:
        index = int(match.group(1)) - 1
        return captures[index] if 0 <= index < len(captures) else match.group(0)

    return re.sub(r"\{(\d+)\}", put, template)


def _rules(document: Document) -> list[Mapping[str, object]]:
    found = document.get("rules", [])
    return [r for r in found if isinstance(r, Mapping)] if isinstance(found, list) else []


def _strings(value: object) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def matching(document: Document, text: str) -> tuple[Mapping[str, object] | None, list[str]]:
    """The first rule whose substrings all occur and whose captures all match."""
    for rule in _rules(document):
        if not all(part in text for part in _strings(rule.get("when"))):
            continue
        captures: list[str] = []
        for pattern in _strings(rule.get("capture")):
            found = re.search(pattern, text)
            if found is None:
                break
            captures.append(found.group(1) if found.groups() else found.group(0))
        else:
            return rule, captures
    return None, []


def dspy_reply(fields: list[tuple[str, str]], values: Mapping[str, str]) -> str:
    sections = [f"[[ ## {name} ## ]]\n{values.get(name, neutral(kind))}" for name, kind in fields]
    return "\n\n".join([*sections, "[[ ## completed ## ]]"])


def reply_for(document: Document, messages: Sequence[Mapping[str, object]]) -> str:
    """The reply to a chat request: a rule's text, DSPy's fields, or the default (B075.2)."""
    text = conversation(messages)
    rule, captures = matching(document, text)
    fields = output_fields(text)
    if rule is not None and isinstance(rule.get("fields"), Mapping) and fields:
        given = rule["fields"]
        assert isinstance(given, Mapping)
        values = {str(k): fill(str(v), captures) for k, v in given.items()}
        return dspy_reply(fields, values)
    if rule is not None and "reply" in rule:
        return fill(str(rule["reply"]), captures)
    if fields:
        return dspy_reply(fields, {})
    return str(document.get("default", ""))


def usage(messages: Sequence[Mapping[str, object]], reply: str) -> dict[str, int]:
    """Tokens as characters over four: deterministic, and enough to record usage (B075.4)."""
    prompt = max(1, len(conversation(messages)) // 4)
    completion = max(1, len(reply) // 4)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }


def completion(document: Document, body: Mapping[str, object]) -> dict[str, object]:
    """An OpenAI-compatible chat completion for the request body."""
    raw = body.get("messages", [])
    messages = [m for m in raw if isinstance(m, Mapping)] if isinstance(raw, list) else []
    reply = reply_for(document, messages)
    return {
        "id": "scripted",
        "object": "chat.completion",
        "created": 0,
        "model": str(body.get("model", "scripted")),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }
        ],
        "usage": usage(messages, reply),
    }
