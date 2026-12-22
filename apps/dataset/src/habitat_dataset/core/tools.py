"""The tools of the three reading servers (design note 159 §4), as values: a name, what it
returns and the arguments it takes. No tool takes a workspace or an environment (B159.25):
both are fixed by the address its server was started with.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from habitat_dataset.core.filters import FILTERS, NUMBERS, OUTCOMES
from habitat_dataset.core.measure import GROUPINGS, NAMES

Schema = Mapping[str, Any]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: Schema


WHERE: Schema = {
    "type": "object",
    "description": (
        "Filters, all optional: experiment, experiment_run, loop, department, process, agent, "
        "case, outcome (pass, fail or none: a step's verdict, else its case's) and run."
    ),
    "properties": {
        name: (
            {"type": "integer"}
            if name in NUMBERS
            else {"type": "string", "enum": list(OUTCOMES)}
            if name == "outcome"
            else {"type": "string"}
        )
        for name in FILTERS
    },
    "additionalProperties": False,
}


def _arguments(properties: Mapping[str, Schema], *required: str) -> Schema:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


INTERACTIONS = (
    Tool(
        "search",
        "Interactions from the index: messages between a customer, an agent and a person, and "
        "tool calls with their arguments and results. Each match comes with its trace id and "
        "span id, its case, its place (experiment run, loop, agent, turn), its kind and the "
        "passage found. Follow a match with traces.get(trace=<trace id>).",
        _arguments(
            {
                "text": {"type": "string", "description": "Words to find, as a web search."},
                "where": WHERE,
                "by": {"type": "string", "enum": ["words", "meaning"], "default": "words"},
            },
            "text",
        ),
    ),
    Tool(
        "get",
        "One case's interactions in order, each with its trace id and span id.",
        _arguments({"case": {"type": "string"}, "run": {"type": "string"}}, "case"),
    ),
)
TRACES = (
    Tool(
        "list",
        "The traces that match, one row per step of a case, each with its size (spans, model "
        "calls, tool calls, tokens) and its outcome.",
        _arguments({"where": WHERE}),
    ),
    Tool(
        "get",
        "Full traces: every model call, tool call and hand-over in order with its content, by "
        "trace id, or narrowed by the filters, a turn, a kind of call or a tool's name.",
        _arguments(
            {
                "trace": {"type": "string", "description": "A trace id."},
                "where": WHERE,
                "kind": {"type": "string", "enum": ["model", "tool", "handover", "other", "all"]},
                "tool": {"type": "string", "description": "The tool called."},
                "turn": {"type": "integer", "description": "A turn of the indexed interactions."},
            }
        ),
    ),
    Tool("schema", "The contract's tables and their columns.", _arguments({})),
    Tool(
        "query",
        "Rows for an analysis the other tools do not answer: one SELECT over the contract's "
        "tables (cases, steps, spans, outcomes, organisation, changes, interactions), named "
        "without a schema. Read-only, with a time limit and a row limit.",
        _arguments({"sql": {"type": "string"}}, "sql"),
    ),
)
METRICS = (
    Tool(
        "measure",
        f"A measure ({', '.join(NAMES)}) per group with its count of cases. Grouped by "
        "department or agent it counts steps, otherwise cases. A group of fewer than five "
        "cases is left out and counted. On the held-out partition it returns figures and "
        "never a case.",
        _arguments(
            {
                "name": {"type": "string", "enum": list(NAMES)},
                "by": {"type": "array", "items": {"type": "string", "enum": list(GROUPINGS)}},
                "where": WHERE,
                "partition": {
                    "type": "string", "enum": ["learning", "held_out"], "default": "learning",
                },
            },
            "name",
        ),
    ),
    Tool(
        "budget",
        "What is left, as far as the record knows: the record's time and tokens so far, the "
        "latest experiment run's loops, and how often held-out cases were used. It says what "
        "is not set.",
        _arguments({}),
    ),
)  # fmt: skip
SERVERS: Mapping[str, tuple[Tool, ...]] = {
    "interactions": INTERACTIONS,
    "traces": TRACES,
    "metrics": METRICS,
}

# What `traces.schema` says of each table (note 159 §2).
TABLES: Mapping[str, str] = {
    "cases": "One piece of work from its source to its outcome, with its process and its "
    "path through departments. No outcome means no verdict, never a pass.",
    "steps": "A case at one department or agent; `trace_id` leads to its spans.",
    "spans": "One model call, tool call or hand-over, with its parent, agent, times, tokens "
    "and content (`input`, `output`, `attributes`); `inferred` marks what a loader worked out.",
    "outcomes": "A verdict on a case or a step, and who gave it: a verifier, a judge, a "
    "person or a signal.",
    "organisation": "Agents, departments and processes, as the steps show them.",
    "changes": "What was tried before, with its diagnosis and its verdict.",
    "interactions": "The index: one row per message or tool call, each with its trace id.",
}
