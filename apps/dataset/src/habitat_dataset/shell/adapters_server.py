"""The `adapters` server (design note 163 §7): what an authoring agent works with, for one
environment, under the `intake` role, behind the gateway's target `adapters` that only the
intake key reaches (B163.11). The environment is the server's: no tool takes one.

An adapter's files travel as a mapping of path to text: `adapter.yaml`, `adapter.py` and
`fixture/...`. A try or a proposal runs an agent's adapter in the sandbox at
`HABITAT_SANDBOX_URL`, and a shipped adapter's own files in process. `load` is not here: a
person submits a load with the CLI, once every adapter it names is approved.
"""

import inspect
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from habitat_core import adapter_kit, adapter_rules
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from habitat_dataset import __version__
from habitat_dataset.core.readers import FORMATS
from habitat_dataset.core.report import BLOCKING
from habitat_dataset.core.tools import Tool
from habitat_dataset.shell.adapters import Runner, shipped
from habitat_dataset.shell.authoring import (
    TRY_GROUPS,
    Intake,
    profile_of,
    propose,
    sample,
    save,
    try_adapter,
)
from habitat_dataset.shell.db import Refusal
from habitat_dataset.shell.server import locked, tool_server

NAME = "adapters"
CALLER = "intake"

_FILES = {
    "type": "object",
    "description": "The adapter's files, path to text: adapter.yaml, adapter.py, fixture/...",
    "additionalProperties": {"type": "string"},
}
_SOURCE = {"type": "string", "description": "A staged source's name"}
TOOLS: tuple[Tool, ...] = (
    Tool("contract", "The interchange, the kit's functions, the report's checks and an "
         "example adapter: read this first.", {"type": "object", "properties": {}}),
    Tool("sources", "The staged sources of this environment, with their files and sizes.",
         {"type": "object", "properties": {}}),
    Tool("profile", "Per file of a staged source: its record count and every field path with "
         "its types, fill rate, distinct count and three examples.",
         {"type": "object", "required": ["source"],
          "properties": {"source": _SOURCE, "file": {"type": "string"}}}),
    Tool("sample", "At most 50 records of one file with their pointers; `where` keeps those "
         "holding the text. Every call is logged.",
         {"type": "object", "required": ["source", "file"],
          "properties": {"source": _SOURCE, "file": {"type": "string"},
                         "n": {"type": "integer", "minimum": 1, "maximum": 50},
                         "where": {"type": "string"}}}),
    Tool("try", "Save the adapter and run it in the sandbox on n groups of a source (default "
         "200), or on its fixture when no source is given: the first items, the report and "
         "the derived shape. Writes no row but the version.",
         {"type": "object", "required": ["files"],
          "properties": {"files": _FILES, "source": _SOURCE,
                         "n": {"type": "integer", "minimum": 1}}}),
    Tool("save", "Save the adapter's files as its name and version. The same files are the "
         "same version; changed files need a new version.",
         {"type": "object", "required": ["files"], "properties": {"files": _FILES}}),
    Tool("propose", "Put a saved version to a person: screened for case data, its fixture "
         "checked, then played over the whole source. A passing report reaches the person's "
         "desk; a failing one comes back with its problems.",
         {"type": "object", "required": ["adapter", "source"],
          "properties": {"adapter": {"type": "string", "description": "name@version"},
                         "source": _SOURCE}}),
)  # fmt: skip


def _plain(doc: str) -> str:
    """A docstring without its references to design notes, which an agent cannot read."""
    text = re.sub(r"\s*\((?:design note \d+,? )?§[^)]*\)", "", doc)
    return re.sub(r"\s*§\s*\d+\w*", "", text)


KIT = (
    "span", "evaluation", "skip", "event", "message", "messages", "tool_call", "nanos", "typed",
    "json_object", "text", "key", "otlp_value", "otlp_attributes",
)  # fmt: skip
SHAPE = {
    "cases": "the cases the load would make, by the environment's case setting",
    "cases_keyed_by_trace": "cases whose key is a trace id (the default setting)",
    "cases_with_verdict": "cases with an outcome; a try sets no verdict, so it is 0 there",
    "steps_per_department": "steps per agent's department, by `gen_ai.agent.name`, else the span",
    "spans_by_kind": "the stored spans by kind, the derivation's own case roots and hand-overs "
    "included, so the kinds may sum to more than the adapter's spans",
    "handovers_stated": "hand-overs a span states with `gen_ai.transfer.target.name` between "
    "two agent spans of one case",
    "handovers_inferred": "hand-overs the derivation infers from one agent's span to the next",
    "model_spans_with_tokens": "the share of model calls (`chat`, `embeddings`, ...) with tokens",
    "model_spans_with_messages": "the share of model calls with input or output messages",
    "tool_spans_with_arguments": "the share of tool calls with `gen_ai.tool.call.arguments`",
    "evaluations": "evaluations by name and giver",
}


def contract() -> dict[str, Any]:
    """What an adapter is and how it is judged, in one answer."""
    kit = {
        name: {
            "signature": str(inspect.signature(getattr(adapter_kit, name))),
            "doc": _plain(inspect.getdoc(getattr(adapter_kit, name)) or ""),
        }
        for name in KIT
    }
    example = shipped("langfuse")
    return {
        "interchange": adapter_rules.INTERCHANGE,
        "entrypoint": f"def {adapter_rules.ENTRYPOINT}(group): group is "
        "{'key': str, 'records': {stream: [record, ...]}}; return a list of items made "
        "with the kit (`from adapter_kit import kit`). Every item names the records it came "
        "from as positional arguments: kit.span(record, ...), kit.span(*records, ...).",
        "manifest": "adapter.yaml: adapter (a name), version (from 1), interchange, describes, "
        "documentation (the URLs it was written against; [] when there are none), streams: "
        "{name: {files: [glob, ...], format, key, records}}. `key` is the field that groups "
        "records into one trace, or @ordinal; `records` is a dotted path to a list inside a "
        "json document.",
        "formats": list(FORMATS),
        "imports": sorted(adapter_rules.ALLOWED),
        "rules": {
            "names": [*sorted(adapter_rules.DENIED_NAMES), "any name like __x__"],
            "attributes": "every attribute starting with _ and: "
            + ", ".join(sorted(adapter_rules.DENIED_ATTRIBUTES)),
            "statements": "at the top level imports, functions, classes and assignments only; "
            "nothing asynchronous",
        },
        "kit": kit,
        "limits": {
            "cpu_seconds": adapter_rules.CPU_SECONDS,
            "memory_bytes": adapter_rules.MEMORY_BYTES,
            "records": adapter_rules.RECORDS,
            "items_bytes": adapter_rules.ITEMS_BYTES,
            "source_characters": adapter_rules.SOURCE_LIMIT,
        },
        "reserved_attributes": sorted(adapter_rules.RESERVED),
        "blocking_checks": list(BLOCKING),
        "shape": SHAPE,
        "case_data": "A fixture or a literal of adapter.py holding a string of 12 characters "
        "or more that the staged source holds in at most 1% of its records (and in at least "
        "one record) is refused: build the fixture from the documentation, never from samples.",
        "try": "A try saves the version, runs it on n groups of the source or on its fixture, "
        "and shows the first 20 items (items_shown of items_total). A try on the fixture also "
        "checks fixture/expected.jsonl.",
        "example": {
            "adapter.yaml": example.files["adapter.yaml"].decode(),
            "adapter.py": example.source,
        },
    }


def _files(arguments: Mapping[str, Any]) -> dict[str, bytes]:
    given = arguments.get("files")
    if not isinstance(given, dict) or not given:
        raise Refusal("files: the adapter's files, path to text")
    found: dict[str, bytes] = {}
    for path, text in given.items():  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(path, str) or not isinstance(text, str):
            raise Refusal("files: every path maps to its text")
        if path.startswith("/") or ".." in Path(path).parts:
            raise Refusal(f"files: {path!r} is not a path inside the adapter")
        found[path] = text.encode("utf-8")
    return found


def _text(arguments: Mapping[str, Any], name: str, required: bool = True) -> str | None:
    value = arguments.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value:
        raise Refusal(f"{name}: a text")
    return value


def answer(
    intake: Intake, runner: Runner, now: Callable[[], datetime]
) -> Callable[[str, dict[str, Any]], Any]:
    """The server's answer to one tool call."""

    def answered(tool: str, arguments: dict[str, Any]) -> Any:
        match tool:
            case "contract":
                return contract()
            case "sources":
                return intake.sources()
            case "profile":
                return profile_of(
                    intake, str(_text(arguments, "source")), _text(arguments, "file", False)
                )
            case "sample":
                return sample(
                    intake, str(_text(arguments, "source")), str(_text(arguments, "file")),
                    int(arguments.get("n") or 10), _text(arguments, "where", False), CALLER,
                )  # fmt: skip
            case "try":
                return try_adapter(
                    intake, _files(arguments), _text(arguments, "source", False),
                    int(arguments.get("n") or TRY_GROUPS), runner, CALLER, now(),
                )  # fmt: skip
            case "save":
                saved = save(intake, _files(arguments), CALLER, now())
                return {"adapter": saved.id, "digest": saved.digest, "added": saved.added}
            case "propose":
                return propose(
                    intake, str(_text(arguments, "adapter")), str(_text(arguments, "source")),
                    runner, CALLER, now(),
                )  # fmt: skip
            case _:
                names = ", ".join(t.name for t in TOOLS)
                raise Refusal(f"{NAME} has no tool {tool!r}: its tools are {names}")

    return answered


def create_adapters_app(
    intake: Intake,
    runner: Runner,
    gateway_token: str | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Starlette:
    """`/mcp` and `/healthz`, locked to the gateway's credential as the reading servers are."""

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"name": f"habitat-{NAME}", "version": __version__})

    server = tool_server(
        NAME,
        TOOLS,
        answer(intake, runner, now),
        "Write an adapter for a staged source of this environment: read `contract`, then "
        "profile and sample, write, try, read the report, fix, write the fixture, propose. "
        "A person approves every version before a load may name it.",
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        custom_starlette_routes=[Route("/healthz", healthz)],
    )
    return locked(app, NAME, gateway_token)
