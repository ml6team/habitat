# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportMissingTypeStubs=false, reportUnknownArgumentType=false
"""The tracker agent's run (design note 159 §3, "How step 3 is built": B159.57, B159.70).

`run_track` runs the core's signature through the runner every agent shares, with the reading
servers' tools and the `memory` server's at the address the ask gives (its writing address:
`memory_read`, `memory_remember`, `memory_edit`, `memory_index`, `memory_report`).

The answer's entries are the writes the `memory` server acknowledged, in the order written:
`memory_remember` and `memory_edit` are wrapped so that each answer of the server is kept
with what it was given. A write the server refuses reaches the agent's code as an error and
is kept nowhere. Past the run's limit of entries a write is refused here, before the server
is asked. The run never raises for a failed agent: the answer then holds an error text and
the entries written before it.
"""

from collections.abc import Callable, Sequence
from typing import Any

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.harness_asks import TrackAnswer, TrackAsk
from habitat_core.harness_records import MemoryEntry

from habitat_learn.core.strategy import with_strategy
from habitat_learn.core.tracker import (
    INSTRUCTIONS,
    SIGNATURE,
    WRITES,
    entry_written,
    over_limit,
    track_inputs,
)
from habitat_learn.shell.agent import Connect, Served, Tool, connect_http, run_agent
from habitat_learn.shell.models import language_model


def collecting(written: list[MemoryEntry]) -> Served:
    """The servers' tools with the `memory` server's writing tools wrapped: each write the
    server acknowledges is added to `written`; a refused one raises as before and adds
    nothing; one past the limit is refused without asking the server."""

    def wrapped(tool: Any) -> Any:
        def call(**arguments: Any) -> Any:
            refused = over_limit(len(written))
            if refused is not None:
                raise RuntimeError(refused)
            acknowledged = tool(**arguments)
            entry = entry_written(arguments, acknowledged)
            if entry is not None:
                written.append(entry)
            return acknowledged

        return dspy.Tool(
            func=call,
            name=tool.name,
            desc=tool.desc,
            args=tool.args,
            arg_types=tool.arg_types,
            arg_desc=tool.arg_desc,
        )

    def served(tools: list[Any]) -> list[Any]:
        return [wrapped(tool) if tool.name in WRITES else tool for tool in tools]

    return served


def run_track(
    ask: TrackAsk,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
) -> TrackAnswer:
    """B159.70: what a loop showed, remembered. The entries are what the `memory` server
    acknowledged; the summary is the agent's own. The strategy's part for the tracker, when
    the ask holds one, is added to its instructions (B159.97)."""
    written: list[MemoryEntry] = []
    ran = run_agent(
        SIGNATURE,
        with_strategy(INSTRUCTIONS, ask.strategy),
        track_inputs(ask),
        ask,
        tools=tools,
        build=build,
        interpreter_factory=interpreter_factory,
        module=module,
        connect=connect,
        served=collecting(written),
    )
    summary = str(ran.answer.get("summary") or "") if ran.answer is not None else ""
    return TrackAnswer(
        entries=tuple(written),
        summary=summary,
        iterations=ran.use.iterations,
        second_model_calls=ran.use.second_model_calls,
        second_model_seconds=ran.use.second_model_seconds,
        second_model_cut_off=ran.use.second_model_cut_off,
        usage=ran.use.usage,
        error=ran.use.error,
    )
