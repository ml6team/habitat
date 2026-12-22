"""The performance agent's workshop: its tools, and the benches that are open (design note 159
§4, B159.66; design note 160 §4 and "How stage B is built", B160.31, B160.32, B160.36).

A bench is the workshop's state for one run of the performance agent: what control sent with
the ask, the run's `Models`, and the layers' learner. `Benches` keeps the open ones in memory
by id, 128 random bits, from when the ask starts its agent until that run ends. Nothing of a
bench is written to disk, and an id that is closed names nothing.

The tools are functions of one bench:

- `workshop_configuration()` reads the bench.
- `workshop_optimise_instructions(aim)` and `workshop_tune_harness(aim)` run the layer's
  learner (`run_attempt`, note 138) on the bench's attempt request with the agent's aim, and
  answer its change in the change set's shape. They build their model through the run's own
  `Models`, so the learner's tokens count under the agent's cap (B159.42) and every model call
  is made on an endpoint the ask holds (B159.58): this module constructs none.
- `workshop_check(change_set)` answers the problems of a change set.
- `workshop_write_plugin`, `workshop_search_environment` and `workshop_screen` answer that
  they are not offered in this run.

They are reached in two ways, which call the same functions: by the bench's id, as the MCP
server does (`Benches.call`, `shell.workshop_server`), and as the functions themselves for an
ask with no `workshop` server (`Benches.functions`).
"""

import inspect
import secrets
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Final

from habitat_core.harness_asks import Bench
from habitat_core.learning import AttemptRequest, AttemptResult

from habitat_learn.core.performance import (
    NOT_OFFERED,
    Layer,
    checked,
    configuration,
    learner_request,
    proposal,
)
from habitat_learn.shell.attempt_round import run_attempt
from habitat_learn.shell.jobs import RoundStopped
from habitat_learn.shell.models import Models

Tool = Callable[..., Any]
Attempt = Callable[[AttemptRequest, Models], AttemptResult]

# The server's name in an ask, and what its tools' names start with for the agent.
WORKSHOP: Final = "workshop"
PREFIX: Final = "workshop_"
# The tools by their names at the server, in the order the workshop lists them.
TOOLS: Final[tuple[str, ...]] = (
    "configuration",
    "optimise_instructions",
    "tune_harness",
    "write_plugin",
    "search_environment",
    "screen",
    "check",
)
# What a plan's bench offers (B160.32): the plan's agent reads and changes nothing.
PLAN_TOOLS: Final[tuple[str, ...]] = ("configuration",)
# Each tool's arguments beside `bench`, as the properties of its input schema.
ARGUMENTS: Final[Mapping[str, Mapping[str, Mapping[str, Any]]]] = {
    "configuration": {},
    "optimise_instructions": {"aim": {"type": "string"}},
    "tune_harness": {"aim": {"type": "string"}},
    "write_plugin": {"aim": {"type": "string"}},
    "search_environment": {"aim": {"type": "string"}},
    "screen": {"change": {"type": "object"}},
    "check": {"change_set": {"type": "array", "items": {"type": "object"}}},
}
ID_BYTES: Final = 16


class BenchRefusedError(Exception):
    """A call the workshop refuses: its bench is not open, or does not offer the tool."""


def configuration_tool(bench: Bench) -> Tool:
    def workshop_configuration() -> dict[str, Any]:
        """The agent as it is now: its instructions by module, its playbook items (id, type,
        scope, text), its harness settings with the envelope's bounds, its plugins, its model,
        and its department's policy and its tools' names and descriptions."""
        return configuration(bench)

    return workshop_configuration


def workshop_tools(
    bench: Bench, department: str, models: Models, attempt: Attempt = run_attempt
) -> list[Tool]:
    """B159.66: the workshop's tools for one ask, closed over its bench. `models` is the
    run's own, which the learners build their model through."""

    def learner(layer: Layer, aim: str) -> dict[str, Any]:
        request = learner_request(bench, layer, aim)
        if isinstance(request, str):
            return {"refused": request}
        try:
            return proposal(attempt(request, models), request)
        except RoundStopped as stopped:
            # A gateway's refusal for its key's budget (note 103): no change, and the reason.
            return {"refused": str(stopped)}

    def workshop_optimise_instructions(aim: str) -> dict[str, Any]:
        """The context learner on the class's learning visits: one proposed change to a
        module's instructions or to the playbook for `aim`, as {"change": ..., "lines":
        [...]} in the change set's shape, or {"refused": why}. Takes minutes."""
        return learner("prompt", aim)

    def workshop_tune_harness(aim: str) -> dict[str, Any]:
        """The harness learner on the class's learning visits: proposed harness settings for
        `aim`, as {"change": ..., "lines": [...]} in the change set's shape, or {"refused":
        why}. Takes minutes."""
        return learner("harness", aim)

    def workshop_write_plugin(aim: str) -> dict[str, Any]:  # noqa: ARG001
        """A plugin from the coding agent. Not offered in this run."""
        return {"refused": f"a plugin is {NOT_OFFERED}"}

    def workshop_search_environment(aim: str) -> dict[str, Any]:  # noqa: ARG001
        """A curriculum from the environment search. Not offered in this run."""
        return {"refused": f"the environment search is {NOT_OFFERED}"}

    def workshop_screen(change: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
        """The next action at named decisions with and without a change. Not offered in this
        run: the trial plays whole cases."""
        return {"refused": f"the screen is {NOT_OFFERED}: the trial plays whole cases"}

    def workshop_check(change_set: list[dict[str, Any]]) -> dict[str, Any]:
        """The problems of a change set, before you SUBMIT it: its shape, a surface, a module
        or a setting that does not exist, a change that changes nothing, a setting outside
        its bounds, a playbook item that is too long, and a specific of a case you read.
        Answers {"problems": [...], "surfaces": [...]}; no problem: it can be submitted."""
        found = checked(change_set, bench, department)
        return {
            "problems": list(found.problems),
            "surfaces": [change.surface for change in found.changes],
        }

    return [
        configuration_tool(bench),
        workshop_optimise_instructions,
        workshop_tune_harness,
        workshop_write_plugin,
        workshop_search_environment,
        workshop_screen,
        workshop_check,
    ]


def _named(tools: list[Tool]) -> dict[str, Tool]:
    """The tools by their names at the server: a function's name less the prefix."""
    return {tool.__name__.removeprefix(PREFIX): tool for tool in tools}


def descriptions() -> dict[str, str]:
    """Each tool's description, which is its function's own text: what the agent is shown is
    the same whether the tool reaches it from the server or as the function."""
    specimen = _named(workshop_tools(Bench(attempts={}), "", Models()))
    return {name: inspect.getdoc(specimen[name]) or "" for name in TOOLS}


@dataclass(frozen=True)
class OpenBench:
    """One open bench: its tools by name, and those it offers."""

    tools: Mapping[str, Tool]
    offers: tuple[str, ...]


class Benches:
    """The benches that are open, by id, in this process's memory."""

    def __init__(self) -> None:
        self._open: dict[str, OpenBench] = {}
        self._lock = threading.Lock()

    def open(
        self,
        bench: Bench,
        department: str,
        models: Models,
        attempt: Attempt = run_attempt,
        offers: tuple[str, ...] = TOOLS,
    ) -> str:
        """Opens a bench for one run and answers its id (B160.36)."""
        found = OpenBench(
            tools=_named(workshop_tools(bench, department, models, attempt)), offers=offers
        )
        bench_id = secrets.token_hex(ID_BYTES)
        with self._lock:
            self._open[bench_id] = found
        return bench_id

    def close(self, bench_id: str) -> None:
        with self._lock:
            self._open.pop(bench_id, None)

    @contextmanager
    def opened(
        self,
        bench: Bench,
        department: str,
        models: Models,
        attempt: Attempt = run_attempt,
        offers: tuple[str, ...] = TOOLS,
    ) -> Generator[str]:
        """A bench that is open while the block runs and closed however it ends."""
        bench_id = self.open(bench, department, models, attempt, offers)
        try:
            yield bench_id
        finally:
            self.close(bench_id)

    def open_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._open)

    def offers(self, bench_id: str) -> tuple[str, ...]:
        """What an open bench offers; nothing for one that is not open."""
        with self._lock:
            found = self._open.get(bench_id)
        return found.offers if found is not None else ()

    def functions(self, bench_id: str) -> list[Tool]:
        """B160.39: the offered tools of an open bench as the functions themselves, for an ask
        with no `workshop` server."""
        with self._lock:
            found = self._open[bench_id]
        return [found.tools[name] for name in TOOLS if name in found.offers]

    def call(self, bench_id: object, tool: str, arguments: Mapping[str, Any]) -> Any:
        """One tool of the bench `bench_id` names, as the server calls it. B160.31: a bench
        that is not open is refused, and so is a call that names none; B160.32: so is a tool
        the bench does not offer. The refusal never repeats the id it was given."""
        if not isinstance(bench_id, str) or not bench_id:
            raise BenchRefusedError(f"the call of {tool} names no bench")
        with self._lock:
            found = self._open.get(bench_id)
        if found is None:
            raise BenchRefusedError(
                f"the bench this call of {tool} names is not open: a bench is closed when its "
                "agent's run ends"
            )
        if tool not in TOOLS:
            raise BenchRefusedError(
                f"the workshop has no tool {tool!r}: its tools are {', '.join(TOOLS)}"
            )
        if tool not in found.offers:
            raise BenchRefusedError(
                f"this bench offers {', '.join(found.offers)} alone, not {tool}"
            )
        wanted = set(ARGUMENTS[tool])
        if set(arguments) != wanted:
            takes = ", ".join(sorted(wanted)) or "no argument"
            raise BenchRefusedError(f"{tool} takes {takes} beside its bench")
        return found.tools[tool](**arguments)


# The service's own: the agents' runs open their benches here and its server reads them.
BENCHES: Final = Benches()
