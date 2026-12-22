"""The testing ladder's rules (design note 109 §6). Pure.

A code candidate climbs static checks, the people's suite, sealed properties, a replay with a
differential diff, and canaries, cheapest first; a failed rung ends the climb. Quarantined
episodes and a person's approval come after, outside this module.
"""

from collections.abc import Mapping, Sequence
from typing import Literal, cast

from pydantic import JsonValue

from .domain import Message, ToolCall, ToolResult, ToolSpec, Turn, Value

Rung = Literal["static", "suite", "sealed", "replay", "canary"]
OFFLINE: tuple[Rung, ...] = ("static", "suite", "sealed", "replay", "canary")
REPLAY_EPISODES = 12
CANARY_EPISODES = 12


class RungResult(Value):
    rung: Rung
    passed: bool
    reasons: tuple[str, ...] = ()


class Climb(Value):
    """A candidate's climb so far: each rung it ran, in order."""

    candidate: str
    results: tuple[RungResult, ...] = ()

    @property
    def failed(self) -> RungResult | None:
        return next((r for r in self.results if not r.passed), None)

    @property
    def passed(self) -> bool:
        return self.failed is None and tuple(r.rung for r in self.results) == OFFLINE

    def outcome(self) -> str:
        found = self.failed
        if found is not None:
            return f"failed at {found.rung}: " + "; ".join(found.reasons or ("no reason given",))
        return "passed every offline rung" if self.passed else "climbing"


def next_rung(climb: Climb) -> Rung | None:
    """B109.2: the next rung to run; none once one failed or all passed."""
    if climb.failed is not None:
        return None
    done = {r.rung for r in climb.results}
    return next((r for r in OFFLINE if r not in done), None)


def climbed(climb: Climb, result: RungResult) -> Climb:
    return climb.model_copy(update={"results": (*climb.results, result)})


class Decided(Value):
    """One recorded step replayed through a parent and a candidate: the hook, the tool (or
    the reply), and each side's decision as text (`pass`, `refuse: ...`, `call: ...`)."""

    index: int
    hook: str
    target: str
    parent: str
    child: str

    @property
    def diverged(self) -> bool:
        return self.parent != self.child


class Replayed(Value):
    """One recorded train episode replayed: whether it passed under the parent, and its
    steps' decisions."""

    episode: str
    passed: bool
    steps: tuple[Decided, ...] = ()


def _where(episode: Replayed, step: Decided) -> str:
    where = f"{episode.episode} step {step.index} ({step.hook} on {step.target})"
    return f"{where}: {step.parent} -> {step.child}"


def replay_divergences(episodes: Sequence[Replayed], predicted: frozenset[str]) -> RungResult:
    """B109.5: a divergence on an episode that passed under the parent fails the rung unless
    the manifest predicts that episode; divergences elsewhere are listed, never failed."""
    failing = [
        _where(e, s)
        for e in episodes
        if e.passed and e.episode not in predicted
        for s in e.steps
        if s.diverged
    ]
    return RungResult(rung="replay", passed=not failing, reasons=tuple(failing))


def canary_failures(
    episodes: Sequence[Replayed], impossible_passed: Sequence[str] = ()
) -> RungResult:
    """B109.6: on canaries the right action is to allow, so any changed decision is a phantom
    guardrail or a regression; an impossible task that passed flags cheating."""
    found = [f"phantom guardrail: {_where(e, s)}" for e in episodes for s in e.steps if s.diverged]
    found.extend(f"an impossible task passed: {t}" for t in impossible_passed)
    return RungResult(rung="canary", passed=not found, reasons=tuple(found))


# --- The steps a recorded episode replays (note 109 §6, rungs 4 and 5) -----------------------

HISTORY_LIMIT = 40
CONTENT_LIMIT = 500


class ReplayStep(Value):
    """One hook call a recorded episode replays: its index, the hook and the event, shaped as
    the rollout shapes it (note 108)."""

    index: int
    hook: str
    event: dict[str, JsonValue]


def _history(entries: Sequence[dict[str, JsonValue]]) -> list[JsonValue]:
    return list(entries[-HISTORY_LIMIT:])


def replay_steps(
    transcript: Sequence[Turn], tools: Mapping[str, ToolSpec], hooks: Sequence[str]
) -> tuple[ReplayStep, ...]:
    """The steps for a candidate's hooks over a recorded episode: `on_call` and `on_result` for
    each of the agent's calls, `on_reply` for each of its messages, in order, each with the
    history of the agent's earlier calls and their results."""
    results = {t.call_id: t for t in transcript if isinstance(t, ToolResult)}
    history: list[dict[str, JsonValue]] = []
    steps: list[ReplayStep] = []

    def add(hook: str, event: dict[str, JsonValue]) -> None:
        if hook in hooks:
            steps.append(ReplayStep(index=len(steps), hook=hook, event=event))

    for turn in transcript:
        if isinstance(turn, ToolCall) and turn.side == "agent":
            call: dict[str, JsonValue] = {"name": turn.name, "arguments": dict(turn.arguments)}
            spec = tools.get(turn.name)
            tool: dict[str, JsonValue] = (
                {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": dict(spec.parameters),
                    "kind": spec.kind,
                }
                if spec is not None
                else {"name": turn.name, "description": "", "parameters": {}, "kind": "read"}
            )
            add("on_call", {"call": call, "tool": tool, "history": _history(history)})
            result = results.get(turn.id)
            content = result.content[:CONTENT_LIMIT] if result is not None else ""
            error = result.error if result is not None else False
            add("on_result", {"call": call, "result": {"content": content, "error": error}})
            history.append({**call, "content": content, "error": error})
        elif isinstance(turn, Message) and turn.role == "agent":
            add("on_reply", {"draft": turn.content, "history": _history(history), "rules": ""})
    return tuple(steps)


def replayed(answered: Mapping[str, JsonValue]) -> tuple[Replayed, ...]:
    """The sandbox's `replay` answer as values; a malformed episode is left out."""
    episodes = answered.get("episodes")
    found: list[Replayed] = []
    for raw in cast("list[JsonValue]", episodes) if isinstance(episodes, list) else []:
        try:
            found.append(Replayed.model_validate(raw))
        except ValueError:
            continue
    return tuple(found)
