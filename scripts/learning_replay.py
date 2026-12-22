# /// script
# requires-python = ">=3.13"
# ///
"""Design note 156: replay the record's learning loops before the new rules are trusted.

Reads two files, one JSON object a line:

- `events.jsonl`: the record's `ScenariosRan`, `PlaysRecorded`, `AgentsRanked` and
  `AgentLoopFinished` events as `{"run", "seq", "type", "at", "p": <payload>}` (the query in
  the note);
- `episodes.jsonl`: each episode's ending as `{"ep": <episode id>, "term": <termination>}`
  (the query in the note), for the endings no failure was located at.

For every learning loop of an experiment over the processes it prints:

1. the agent the loop took and the agent note 156's ranking takes on the same start: each
   agent's visits that failed at it, counted by the plays of the start they failed in (a
   visit ended by the loop guard, the context window or the step limit is the seated agent's
   failure, kind `ending`), the visits named out of reach left out;
2. the check of the screen: each adopted change's won failure points against the visit in the
   run after it;
3. each loop's recorded minutes against the minutes from its ranking to its end;
4. each run of the processes' minutes.

    uv run --project packages/habitat-core python scripts/learning_replay.py \\
        events.jsonl episodes.jsonl cancelled_trip/banking_knowledge

Further arguments name visits out of reach (`scenario/store`). Nothing is written. A replay
reads what the record holds: a loop the new rule would have changed changes the loops after
it too, which no replay can play.
"""

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime

ENDINGS = frozenset({"loop_guard", "context_window", "max_steps"})


def experiment_of(run: str) -> str:
    return run.removeprefix("exp-").rsplit("-layers-s", 1)[0]


def loop_of(run: str) -> int:
    return int(run.rsplit("-layers-s", 1)[1]) + 1


def owner(visit: dict, endings: dict[str, str]) -> tuple[str | None, str]:
    """A failed visit's agent and kind: its located failure's, else an ending's seated agent."""
    failure = visit.get("failure")
    if failure:
        return failure["agent"], failure["turn"]["kind"]
    ended = endings.get(visit["episode"], "")
    if ended in ENDINGS:
        return visit["agent"], "ending"
    return None, f"unlocated ({ended or 'unknown'})"


def patterns(
    plays: list[list[dict]], endings: dict[str, str], out_of_reach: set[str]
) -> dict[str, dict[str, list[str]]]:
    """Per agent, per visit (`scenario/store`), the kinds it failed with, one per play."""
    found: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for play in plays:
        for journey in play:
            for visit in journey["visits"]:
                if visit["outcome"] != "fail":
                    continue
                key = f"{journey['scenario']}/{visit['store']}"
                if key in out_of_reach:
                    continue
                agent, kind = owner(visit, endings)
                if agent is not None:
                    found[agent][key].append(kind)
    return found


def first_play_failures(play: list[dict]) -> Counter[str]:
    return Counter(
        v["failure"]["agent"]
        for j in play
        for v in j["visits"]
        if v["outcome"] == "fail" and v.get("failure")
    )


def main(argv: list[str]) -> int:
    events = [json.loads(line) for line in open(argv[1])]
    endings = {
        e["ep"]: e.get("term") or "" for e in (json.loads(line) for line in open(argv[2]))
    }
    out_of_reach = set(argv[3:])
    by_run: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        by_run[event["run"]].append(event)
    runs = sorted(
        (r for r in by_run if "-layers-s" in r), key=lambda r: (experiment_of(r), loop_of(r))
    )
    print("1. The ranking (old rule: most located failures in the first play)")
    changed = 0
    loops = 0
    for run in runs:
        found = by_run[run]
        start = next(
            (e["p"] for e in found if e["type"] == "ScenariosRan" and e["p"]["purpose"] == "start"),
            None,
        )
        ranked = [e["p"] for e in found if e["type"] == "AgentsRanked"]
        if start is None or not ranked:
            continue
        plays = [start["journeys"]] + [
            p
            for e in found
            if e["type"] == "PlaysRecorded" and e["p"]["purpose"] == "start"
            for p in e["p"]["plays"]
        ]
        aside = {r["agent"] for r in ranked[-1]["ranks"] if r["set_aside"]}
        mine = patterns(plays, endings, out_of_reach)
        ranks = sorted(
            (
                (-max(len(k) for k in visits.values()), -sum(len(k) for k in visits.values()), a)
                for a, visits in mine.items()
                if a not in aside
            ),
        )
        new = ranks[0][2] if ranks else None
        old = ranked[-1]["chosen"]
        loops += 1
        changed += new != old
        print(
            f"  {experiment_of(run)} loop {loop_of(run)}, {len(plays)} plays: took {old}; "
            f"note 156 takes {new}"
        )
        for agent in sorted(mine, key=lambda a: -max(len(k) for k in mine[a].values())):
            shown = "; ".join(
                f"{visit} failed in {len(kinds)} of {len(plays)} ({', '.join(kinds)})"
                for visit, kinds in sorted(mine[agent].items(), key=lambda kv: -len(kv[1]))
            )
            first = first_play_failures(plays[0])[agent]
            print(f"      {agent}{' (set aside)' if agent in aside else ''}: {shown}; "
                  f"{first} located in the first play")
    print(f"  loops whose agent changes: {changed} of {loops}")
    print("2. The check of the screen (an adopted change's won failure points, the visit after)")
    held: Counter[str] = Counter()
    for run in runs:
        for e in by_run[run]:
            if e["type"] == "ScenariosRan" and e["p"]["purpose"] in ("after", "repeat"):
                for check in e["p"].get("checks", []):
                    held[check["held"]] += 1
                    print(f"  {experiment_of(run)} loop {loop_of(run)}: {check['store']} "
                          f"{check['kind']} in {check['journey'].split('~')[0]}: {check['held']}")
    print(f"  {dict(held)}")
    print("3. Loop minutes: recorded, and from the loop's ranking to its end")
    for run in runs:
        found = by_run[run]
        ended = [e for e in found if e["type"] == "AgentLoopFinished"]
        ranked_at = [e for e in found if e["type"] == "AgentsRanked"]
        if not ended or not ranked_at:
            continue
        span = datetime.fromisoformat(ended[-1]["at"]) - datetime.fromisoformat(ranked_at[-1]["at"])
        print(f"  {experiment_of(run)} loop {loop_of(run)}: recorded {ended[-1]['p']['minutes']:g}, "
              f"ranking to end {span.total_seconds() / 60:.0f}")
    print("4. Runs of the processes: minutes of the first play, the longest journey of the others")
    for run in runs:
        for e in by_run[run]:
            p = e["p"]
            if e["type"] == "ScenariosRan" and p.get("seconds"):
                print(f"  {experiment_of(run)} loop {loop_of(run)} {p['purpose']} "
                      f"({p['layout']}): {p['seconds'] / 60:.0f}")
            if e["type"] == "PlaysRecorded" and p["purpose"] != "start":
                longest = [max(j.get("seconds") or 0 for j in play) / 60 for play in p["plays"]]
                print(f"  {experiment_of(run)} loop {loop_of(run)} {p['purpose']} other plays: "
                      + ", ".join(f"{m:.0f}" for m in longest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
