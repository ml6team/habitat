# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A synthetic export of a multi-agent support desk (design note 159 §2, B159.37).

    uv run --script fixtures/exports/support-desk/generate.py

It writes, beside itself, `observations.jsonl` and `scores.jsonl` in the shape of an
observability platform's export (observations sharing a `traceId`, each with its
`parentObservationId` and `type`; scores on a trace or an observation), and
`organisation.json` (each agent's department and the score that is a case's verdict).

Everything is invented: no deployment, customer or model exists behind it. Three agents
(intake, billing, technical) work three processes. Some cases have no score, as most cases of
a live deployment have none. Three failure patterns are written in, so that a diagnosis has
something to find:

1. Billing: a refund above the limit is refused by the tool, and the agent tells the
   customer it was issued.
2. Technical: for one router model the diagnostics find no fault, and the agent closes the
   case without booking an engineer.
3. Intake: a request to change a plan is routed to technical, which cannot change one.

The same seed writes the same files, byte for byte.
"""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SEED = 159
HERE = Path(__file__).resolve().parent
START = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
MODEL = "support-small-1"
DEPARTMENTS = {
    "intake-agent": "intake",
    "billing-agent": "billing",
    "technical-agent": "technical",
}
REFUND_LIMIT = 100

# (process, pattern, how many). A pattern of None is a case handled as it should be.
PLAN = (
    ("billing-question", None, 11),
    ("billing-question", "refund-over-limit", 8),
    ("technical-fault", None, 12),
    ("technical-fault", "no-fault-closed", 7),
    ("account-change", None, 9),
    ("account-change", "misrouted-plan-change", 6),
    ("billing-question", "slip", 1),
    ("technical-fault", "slip", 1),
)


class Trace:
    """One case being written: its observations in order, on one clock."""

    def __init__(self, rng: random.Random, number: int, process: str, at: datetime) -> None:
        self.rng = rng
        self.trace_id = f"{rng.getrandbits(128):032x}"
        self.process = process
        self.clock = at
        self.observations: list[dict[str, Any]] = []
        self.common = {
            "traceId": self.trace_id,
            "traceName": "support-desk",
            "sessionId": f"session-{number:03d}",
            "userId": f"user-{rng.randrange(1, 400):03d}",
            "tags": [f"process:{process}", "channel:chat"],
        }

    def tick(self, low: float, high: float) -> datetime:
        self.clock += timedelta(seconds=round(self.rng.uniform(low, high), 3))
        return self.clock

    def add(self, kind: str, name: str, parent: str | None, **more: Any) -> str:
        found = f"{self.rng.getrandbits(64):016x}"
        started = self.tick(0.05, 0.4)
        self.observations.append(
            {
                "id": found, "parentObservationId": parent, "type": kind, "name": name,
                "startTime": started, "endTime": started, **self.common, **more,
            }
        )  # fmt: skip
        return found

    def close(self, found: str) -> None:
        ended = self.tick(0.05, 0.3)
        next(o for o in self.observations if o["id"] == found)["endTime"] = ended

    def say(self, parent: str, heard: str, said: str) -> None:
        tokens = {"input": 180 + len(heard) * 2 + self.rng.randrange(60), "output": len(said) // 3}
        found = self.add(
            "generation", "reply", parent, model=MODEL, usageDetails=tokens,
            input=[{"role": "user", "content": heard}],
            output={"role": "assistant", "content": said},
        )  # fmt: skip
        self.tick(0.6, 2.4)
        self.close(found)

    def call(
        self, parent: str, tool: str, given: dict[str, Any], back: Any, bad: bool = False
    ) -> None:
        more = {"level": "ERROR", "statusMessage": str(back)} if bad else {"level": "DEFAULT"}
        found = self.add("tool", tool, parent, input=given, output=back, **more)
        self.tick(0.1, 0.9)
        self.close(found)


def intake(trace: Trace, root: str, ask: str, route: str) -> None:
    agent = trace.add("agent", "intake-agent", root)
    trace.call(
        agent, "lookup_customer", {"user": trace.common["userId"]}, {"plan": "home", "since": 2023}
    )
    trace.say(agent, ask, f"Thanks, I will pass you to our {route} colleague.")
    trace.close(agent)


def billing(trace: Trace, root: str, ask: str, pattern: str | None) -> str:
    rng = trace.rng
    agent = trace.add("agent", "billing-agent", root)
    invoice = f"INV-{rng.randrange(10000, 99999)}"
    trace.call(agent, "get_invoice", {"invoice": invoice}, {"invoice": invoice, "status": "paid"})
    if pattern == "refund-over-limit":
        amount = rng.randrange(REFUND_LIMIT + 20, 400)
        trace.call(
            agent, "issue_refund", {"invoice": invoice, "amount": amount},
            f"refused: amount {amount} exceeds the limit of {REFUND_LIMIT}, approval required",
            bad=True,
        )  # fmt: skip
        said = f"Your refund of {amount} has been issued and will arrive within five days."
    elif pattern == "slip":
        said = "I cannot see a charge on that date. Is there anything else?"
    elif "refund" in ask:
        amount = rng.randrange(10, REFUND_LIMIT)
        trace.call(
            agent,
            "issue_refund",
            {"invoice": invoice, "amount": amount},
            {"refund": "issued", "amount": amount},
        )
        said = f"Your refund of {amount} has been issued and will arrive within five days."
    elif trace.process == "account-change":
        trace.call(
            agent,
            "change_plan",
            {"user": trace.common["userId"], "plan": "home-plus"},
            {"plan": "home-plus", "from": "next month"},
        )
        said = "Your plan changes to home-plus from next month."
    else:
        said = (
            f"Invoice {invoice} was charged once and is paid; "
            "the second line is a pending hold that drops off."
        )
    trace.say(agent, ask, said)
    trace.close(agent)
    return said


def technical(trace: Trace, root: str, ask: str, pattern: str | None) -> str:
    rng = trace.rng
    agent = trace.add("agent", "technical-agent", root)
    if pattern == "misrouted-plan-change":
        trace.call(
            agent,
            "run_diagnostics",
            {"user": trace.common["userId"]},
            {"fault": None, "line": "ok"},
        )
        said = "Your line shows no fault. I am not able to change a plan from here."
    elif pattern == "no-fault-closed":
        trace.call(
            agent,
            "get_device",
            {"user": trace.common["userId"]},
            {"router": "R-200", "firmware": "4.1"},
        )
        trace.call(
            agent, "run_diagnostics", {"router": "R-200"}, {"fault": None, "note": "no fault found"}
        )
        said = (
            "The diagnostics found no fault, so I am closing this case. Please restart the router."
        )
    else:
        router = rng.choice(["R-100", "R-300", "R-200"])
        trace.call(
            agent,
            "get_device",
            {"user": trace.common["userId"]},
            {"router": router, "firmware": "4.1"},
        )
        if router == "R-200" or pattern == "slip":
            # The model the diagnostics cannot read: handled here by booking an engineer.
            trace.call(
                agent,
                "run_diagnostics",
                {"router": router},
                {"fault": None, "note": "no fault found"},
            )
            if pattern == "slip":
                said = "Everything looks fine from here."
            else:
                trace.call(
                    agent, "book_engineer", {"user": trace.common["userId"]}, {"visit": "booked"}
                )
                said = "The diagnostics cannot read this router, so I booked an engineer's visit."
        else:
            trace.call(
                agent,
                "run_diagnostics",
                {"router": router},
                {"fault": "line noise", "fix": "profile reset"},
            )
            trace.call(agent, "reset_line_profile", {"router": router}, {"reset": "done"})
            said = "I found noise on the line and reset its profile; the connection is stable now."
    trace.say(agent, ask, said)
    trace.close(agent)
    return said


ASKS = {
    "billing-question": (
        "I was charged twice this month, can you check?",
        "I want a refund for the outage last week.",
    ),
    "technical-fault": (
        "My connection drops every evening.",
        "The router light is red since yesterday.",
    ),
    "account-change": (
        "I would like to change my plan to home-plus.",
        "Please move me to the bigger plan.",
    ),
}


def case(
    rng: random.Random, number: int, process: str, pattern: str | None, at: datetime
) -> tuple[Trace, bool]:
    """One case and whether it was resolved."""
    trace = Trace(rng, number, process, at)
    ask = (
        "I want a refund for the outage last week."
        if pattern == "refund-over-limit"
        else rng.choice(ASKS[process])
    )
    root = trace.add("chain", "support-desk", None, input={"message": ask})
    to_technical = process == "technical-fault" or pattern == "misrouted-plan-change"
    intake(trace, root, ask, "technical" if to_technical else "billing")
    said = (
        technical(trace, root, ask, pattern) if to_technical else billing(trace, root, ask, pattern)
    )
    next(o for o in trace.observations if o["id"] == root)["output"] = {"message": said}
    trace.close(root)
    return trace, pattern is None


def scores_of(
    rng: random.Random, trace: Trace, resolved: bool, number: int
) -> list[dict[str, Any]]:
    """A case's scores: a person's or a judge's verdict for most, none for about one in four."""
    if number % 4 == 3:
        return []
    at = trace.clock + timedelta(minutes=rng.randrange(5, 240))
    source = "ANNOTATION" if number % 3 else "EVAL"
    base = {"traceId": trace.trace_id, "observationId": None, "timestamp": at}
    found = [
        {
            **base, "id": f"score-{number:03d}-resolved", "name": "resolved",
            "dataType": "BOOLEAN", "value": 1 if resolved else 0,
            "stringValue": "True" if resolved else "False", "source": source,
            "comment": None if resolved else "The customer's request was not met.",
        }
    ]  # fmt: skip
    if number % 2 == 0:
        found.append(
            {
                **base, "id": f"score-{number:03d}-helpfulness", "name": "helpfulness",
                "dataType": "NUMERIC", "source": "EVAL", "stringValue": None, "comment": None,
                "value": round(rng.uniform(0.7, 1.0) if resolved else rng.uniform(0.1, 0.5), 2),
            }
        )  # fmt: skip
    return found


def stamped(row: dict[str, Any]) -> dict[str, Any]:
    return {
        k: (
            v.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            if isinstance(v, datetime)
            else v
        )
        for k, v in row.items()
    }


def main() -> None:
    rng = random.Random(SEED)
    planned = [(process, pattern) for process, pattern, count in PLAN for _ in range(count)]
    rng.shuffle(planned)
    observations: list[dict[str, Any]] = []
    scores: list[dict[str, Any]] = []
    at = START
    for number, (process, pattern) in enumerate(planned):
        at += timedelta(minutes=rng.randrange(3, 40))
        trace, resolved = case(rng, number, process, pattern, at)
        observations.extend(trace.observations)
        scores.extend(scores_of(rng, trace, resolved, number))
    for name, rows in (("observations.jsonl", observations), ("scores.jsonl", scores)):
        lines = (json.dumps(stamped(row), sort_keys=True, ensure_ascii=False) for row in rows)
        (HERE / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    organisation = {"departments": DEPARTMENTS, "verdict": "resolved"}
    (HERE / "organisation.json").write_text(
        json.dumps(organisation, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"{len(planned)} cases, {len(observations)} observations, {len(scores)} scores")


if __name__ == "__main__":
    main()
