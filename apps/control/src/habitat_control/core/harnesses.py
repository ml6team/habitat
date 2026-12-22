"""A local agent harness as a lab runner model (design note 142 §3). Pure: the command one
chat completion runs, the prompt it reads, and the answer read back from its output.

Each harness runs once per completion, headless, with its tools off where it can turn them
off, in an empty directory the bridge removes afterwards, and keeps no session. The chat's
system messages become the harness's system prompt where it takes one; the other turns become
one prompt, the last turn last.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from habitat_core.workspace import Harness
from pydantic import JsonValue

BINARIES: Final[Mapping[Harness, str]] = {
    "claude_code": "claude",
    "codex": "codex",
    "cursor": "cursor-agent",
}
# Design note 142, on his behalf: a harness that runs without a system message still gets
# one, so it never falls back to its own coding-agent instructions.
DEFAULT_SYSTEM: Final = "Answer the request in the message. Use no tools."
# Design note 169, part 8 (B169.30): the only variables the lab runner's process is given:
# its home (where its login lives) and its path, and Claude Code's switches that keep the
# user's and the project's instructions and auto memory out. Never a provider's key, token,
# base URL, cloud switch or another config directory (the login is keyed to the default one).
RUNNER_ENV: Final = (
    "HOME", "USER", "PATH", "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
)  # fmt: skip
# Taken from the host: the home and the user name the harness's own login is found by (with
# no user name a Claude Code login reads "not logged in"), and the path it runs from.
HOST_ENV: Final = ("HOME", "USER", "PATH")


def isolated_env(environ: Mapping[str, str]) -> dict[str, str]:
    """B169.30: the lab runner's environment from the host's: its home, user name and path,
    and the switches that keep the user's instructions and memory out; nothing else."""
    return {
        **{name: environ[name] for name in HOST_ENV if name in environ},
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }


# Design note 169, part 6 (B169.12): the words a refusal of the lab runner's provider is
# carried in, from the bridge through the agent's error to control, apart from a failure of
# the harness.
PROVIDER_REFUSED: Final = "the lab runner's provider refused"


@dataclass(frozen=True, slots=True)
class Call:
    argv: tuple[str, ...]
    stdin: str


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    # Every input token, cached ones included, and those read from the harness's cache.
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    cost_usd: float | None = None


def _text(content: JsonValue) -> str:
    """A message's text: a string, or the text parts of a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def prompt_of(messages: Sequence[Mapping[str, JsonValue]]) -> tuple[str, str]:
    """The system prompt and the prompt: the system messages joined, and the other turns, a
    lone user turn as it is and several as a transcript ending on the last turn's text."""
    system = "\n\n".join(_text(m.get("content")) for m in messages if m.get("role") == "system")
    turns = [m for m in messages if m.get("role") != "system"]
    if len(turns) == 1:
        return system, _text(turns[0].get("content"))
    return system, "\n\n".join(
        f"[{m.get('role', 'user')}]\n{_text(m.get('content'))}" for m in turns
    )


def forced_tool_ask(tools: Sequence[JsonValue], tool_choice: JsonValue) -> str:
    """Design note 156, D6: a harness reads no `tools`, so a completion that forces one tool
    asks for that tool's arguments in its prompt, as one JSON object in a ```json block with
    the tool's parameters' schema; nothing for a completion that forces none."""
    if not isinstance(tool_choice, dict):
        return ""
    function = tool_choice.get("function")
    name = function.get("name") if isinstance(function, dict) else None
    if not isinstance(name, str) or not name:
        return ""
    schema: JsonValue = {}
    for tool in tools:
        found = tool.get("function") if isinstance(tool, dict) else None
        if isinstance(found, dict) and found.get("name") == name:
            schema = found.get("parameters") or {}
    return (
        f"\n\nAnswer by calling `{name}`: give its arguments as one JSON object in one "
        "```json block, and put nothing outside that block. Write every field as a JSON "
        "string or value; code goes inside a JSON string. The arguments' schema:\n"
        + json.dumps(schema, indent=1)
    )


def harness_call(
    harness: Harness, model: str, system: str, prompt: str, effort: str | None = None
) -> Call:
    """The command one completion runs on `harness` with `model`, the prompt on its input;
    Claude Code at `effort` when one is named (design note 144 §3), the others at their own."""
    system = system or DEFAULT_SYSTEM
    match harness:
        case "claude_code":
            return Call(
                argv=(
                    "claude", "-p", "--output-format", "json", "--tools", "", "--restricted",
                    "--strict-mcp-config", "--no-session-persistence", "--model", model,
                    *(("--effort", effort) if effort else ()), "--system-prompt", system,
                ),
                stdin=prompt,
            )  # fmt: skip
        case "codex":
            # Codex takes no system prompt of its own on the command line: it leads the prompt.
            return Call(
                argv=(
                    "codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--json",
                    "--model", model, "-",
                ),
                stdin=f"{system}\n\n{prompt}",
            )  # fmt: skip
        case "cursor":
            return Call(
                argv=("cursor-agent", "-p", "--output-format", "json", "--model", model),
                stdin=f"{system}\n\n{prompt}",
            )


def _int(value: JsonValue) -> int:
    return value if isinstance(value, int) else 0


def refusal_of(harness: Harness, stdout: str) -> str | None:
    """B169.12: why the harness's provider refused the call, when its output says it did
    (Claude Code's result with `stop_reason` "refusal"); none for an answer, a failure of
    the harness, or output that is no JSON. The other harnesses report no refusal of their
    own, so none is read from them."""
    if harness != "claude_code":
        return None
    try:
        found: JsonValue = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(found, dict) or found.get("stop_reason") != "refusal":
        return None
    said = found.get("result")
    return f"{PROVIDER_REFUSED}: {str(said)[:300] if said else 'no reason given'}"


def parse_answer(harness: Harness, stdout: str) -> Answer | str:
    """The harness's answer and usage from its output, or why there is none."""
    try:
        if harness == "codex":
            return _codex_answer(stdout)
        found: JsonValue = json.loads(stdout)
    except json.JSONDecodeError as error:
        return f"the {harness} harness printed no JSON answer ({error.msg})"
    if not isinstance(found, dict):
        return f"the {harness} harness printed no JSON answer"
    text = found.get("result")
    if found.get("is_error") or not isinstance(text, str):
        return f"the {harness} harness failed: {str(text or found.get('subtype', ''))[:500]}"
    usage = found.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    read = _int(usage.get("cache_read_input_tokens"))
    cost = found.get("total_cost_usd")
    return Answer(
        text=text,
        input_tokens=_int(usage.get("input_tokens"))
        + _int(usage.get("cache_creation_input_tokens"))
        + read,
        cached_tokens=read,
        output_tokens=_int(usage.get("output_tokens")),
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
    )


def _codex_answer(stdout: str) -> Answer | str:
    """Codex's `--json` events: the last agent message is the answer, the turn's usage its
    usage."""
    text: str | None = None
    usage: dict[str, JsonValue] = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event: JsonValue = json.loads(line)
        if not isinstance(event, dict):
            continue
        item = event.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            found = item.get("text")
            text = found if isinstance(found, str) else text
        reported = event.get("usage")
        if event.get("type") == "turn.completed" and isinstance(reported, dict):
            usage = reported
        if event.get("type") in ("turn.failed", "error"):
            return f"the codex harness failed: {json.dumps(event)[:500]}"
    if text is None:
        return "the codex harness printed no answer"
    return Answer(
        text=text,
        input_tokens=_int(usage.get("input_tokens")),
        cached_tokens=_int(usage.get("cached_input_tokens")),
        output_tokens=_int(usage.get("output_tokens")),
    )


def completion(model: str, answer: Answer, created: int, ident: str) -> dict[str, JsonValue]:
    """The answer as an OpenAI chat completion, its usage as the harness reported it."""
    return {
        "id": ident,
        "object": "chat.completion",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": answer.text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": answer.input_tokens,
            "completion_tokens": answer.output_tokens,
            "total_tokens": answer.input_tokens + answer.output_tokens,
            "prompt_tokens_details": {"cached_tokens": answer.cached_tokens},
        },
    }
