# /// script
# requires-python = ">=3.13"
# ///
"""Design note 155: replay the not-measurable gate on the record's learning loops before the
new rule is trusted. Reads the record's `LabStepped` and `AgentsRanked` events, one JSON
object a line as `{"run": ..., "seq": ..., "type": ..., "p": <payload>}` (the query in the
note), and for every learning loop of an experiment over the processes says:

- what the gate did under note 144's rule as note 154 left it: whether the loop's writing
  steps were skipped as "not measurable at its decisions", and on which screen's marks;
- what it does under note 155: the models step alone never closes a loop (rule 1), a point
  is judged blind only where the start was asked at least ten times (rule 2), and only such
  a judgement is remembered or sets an agent aside (rule 3). The loop reaches the context
  step when a failure point is left that no earlier writing step judged blind.

    uv run --project packages/habitat-core python scripts/gate_replay.py events.jsonl

Nothing is written; the loops and the counts are printed. A replay reads what the record
holds: a loop the new rule would have changed changes the loops after it too, which no
replay can play.
"""

import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field

LEAST_START_ASKS = 10
NOT_MEASURABLE = "not measurable at its decisions"


@dataclass
class Loop:
    run: str
    agent: str = ""
    # Every failure point a screen of the loop asked at: (point key, failure key).
    failures: dict[str, str] = field(default_factory=dict)
    # Per step layer, the failure points its screens asked at.
    asked: dict[str, set[str]] = field(default_factory=dict)
    # Per step layer, the failure points no arm answered right at, with the start's asks.
    blind: dict[str, dict[str, int]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    set_aside: list[tuple[str, str]] = field(default_factory=list)


def experiment_of(run: str) -> str:
    return run.removeprefix("exp-").rsplit("-layers-s", 1)[0]


def failure_key(point: dict[str, object]) -> str:
    turn = point.get("turn") or {}
    journey = str(point.get("journey") or "")
    kind = turn.get("kind", "unlocated") if isinstance(turn, dict) else "unlocated"
    return f"{journey.split('~', 1)[0]}/{point.get('department')}/{kind}"


def point_key(point: dict[str, object]) -> str:
    turn = point.get("turn") or {}
    action = turn.get("action") if isinstance(turn, dict) else None
    return f"{point.get('episode')}#{action}"


def read(path: str) -> dict[str, Loop]:
    loops: dict[str, Loop] = {}
    with open(path, encoding="utf-8") as lines:
        for line in lines:
            text = line.split("\t", 1)[-1].strip()
            if not text.startswith("{"):
                continue
            event = json.loads(text)
            run, kind, payload = event["run"], event["type"], event["p"]
            loop = loops.setdefault(run, Loop(run=run))
            if kind == "AgentsRanked":
                loop.agent = payload.get("chosen") or loop.agent
                loop.set_aside = [
                    (r["agent"], r["why"])
                    for r in payload.get("ranks", [])
                    if r.get("set_aside") and r["why"].startswith("not measurable")
                ]
                continue
            if kind != "LabStepped" or payload.get("phase") != "planned":
                continue
            loop.agent = payload.get("agent") or loop.agent
            layer = payload["layer"]
            if payload.get("label") == NOT_MEASURABLE and payload.get("screen") is None:
                loop.skipped.append(layer)
                continue
            screen = payload.get("screen")
            if not screen:
                continue
            points = screen.get("points", [])
            asked: dict[int, list[dict[str, object]]] = defaultdict(list)
            for answer in screen.get("answers", []):
                asked[int(answer["point"])].append(answer)
            for index, found in asked.items():
                point = points[index]
                if not point.get("failure"):
                    continue
                loop.failures[point_key(point)] = failure_key(point)
                loop.asked.setdefault(layer, set()).add(point_key(point))
                if any(int(a["start_right"]) or int(a["candidate_right"]) for a in found):
                    continue
                starts = max(int(a["asks"]) for a in found)
                mine = loop.blind.setdefault(layer, {})
                mine[point_key(point)] = max(mine.get(point_key(point), 0), starts)
    return loops


def main(path: str) -> None:
    loops = read(path)
    by_experiment: dict[str, list[Loop]] = defaultdict(list)
    for run in sorted(loops, key=lambda r: (experiment_of(r), int(r.rsplit("-s", 1)[1]))):
        if loops[run].agent:
            by_experiment[experiment_of(run)].append(loops[run])
    closed_old = reached_new = models_blind = judged = short = aside_old = aside_new = 0
    # Rule 1's evidence: points the models step found blind that a writing step asked at, and
    # those where an arm of the writing step answered right.
    followed = reached = 0
    for experiment, found in by_experiment.items():
        print(f"\n{experiment}")
        # Rule 3: the failure keys an earlier writing step judged blind (start asked ten times
        # or more), minus those an arm later answered right at.
        judged_keys: set[str] = set()
        measured_keys: set[str] = set()
        for number, loop in enumerate(found, start=1):
            writing = {
                k: n for layer, marks in loop.blind.items() if layer != "model"
                for k, n in marks.items()
            }  # fmt: skip
            models = loop.blind.get("model", {})
            later = set().union(*(a for layer, a in loop.asked.items() if layer != "model"))
            followed += sum(1 for k in models if k in later)
            reached += sum(1 for k in models if k in later and k not in writing)
            old_closed = "prompt" in loop.skipped and "prompt" not in loop.blind
            left = [k for k, key in loop.failures.items() if key not in judged_keys - measured_keys]
            reaches = bool(loop.failures) and bool(left)
            closed_old += old_closed
            models_blind += bool(models)
            reached_new += old_closed and reaches
            judged += sum(1 for n in writing.values() if n >= LEAST_START_ASKS)
            short += sum(1 for n in writing.values() if n < LEAST_START_ASKS)
            aside_old += len(loop.set_aside)
            # Under 155 only a writing step's judgement sets an agent aside.
            aside_here = [a for a, _ in loop.set_aside if a in _judged_agents(found[: number - 1])]
            aside_new += len(aside_here)
            starts = sorted(set(models.values()))
            print(
                f"  loop {number} ({loop.agent}): {len(loop.failures)} failure points; "
                f"models step blind at {len(models)}"
                + (f" (start asked {', '.join(map(str, starts))} times)" if starts else "")
                + f"; writing steps blind at {len(writing)}"
                + (f"; skipped as not measurable: {', '.join(loop.skipped)}" if loop.skipped else "")
                + (f"; set aside before it: {', '.join(a for a, _ in loop.set_aside)}"
                   if loop.set_aside else "")
                + (f"; under 155 set aside: {', '.join(aside_here) or 'none'}"
                   if loop.set_aside else "")
                + ("; under 155 the context step asks" if old_closed and reaches else "")
            )  # fmt: skip
            for k, key in loop.failures.items():
                if k in writing and writing[k] >= LEAST_START_ASKS:
                    judged_keys.add(key)
                elif k not in models and k not in writing:
                    measured_keys.add(key)
    print(
        f"\nloops closed by the models step alone (old rule): {closed_old}; under 155 these reach "
        f"the context step: {reached_new}\nloops whose models step found a point blind: "
        f"{models_blind}\nwriting-step blind points judged (start asked >= {LEAST_START_ASKS}): "
        f"{judged}; blind with fewer start asks (rule 2 tops them up): {short}\npoints the models "
        f"step found blind that a writing step asked at: {followed}; an arm of the writing step "
        f"right there: {reached}\nagents set aside "
        f"as not measurable (old rule): {aside_old}; under 155: {aside_new}"
    )


def _judged_agents(before: list[Loop]) -> set[str]:
    """The agents an earlier loop's writing step judged blind at some failure point."""
    return {
        loop.agent
        for loop in before
        for layer, marks in loop.blind.items()
        if layer != "model" and any(n >= LEAST_START_ASKS for n in marks.values())
    }


if __name__ == "__main__":
    main(sys.argv[1])
