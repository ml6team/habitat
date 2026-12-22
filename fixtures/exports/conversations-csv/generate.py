# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A synthetic conversation log as a user's own CSV (design note 163 §10, "A user's CSV or
JSON", and step 5's acceptance test).

    uv run --script fixtures/exports/conversations-csv/generate.py

It writes, beside itself, `conversations.csv`: one row per message of a utility's customer
chat, with the conversation's id, the turn, the time, who spoke (customer, agent or tool), the
agent's name, the text, a tool's name, input and output, and on a conversation's last row the
customer's satisfaction (1 to 5) and whether it was resolved. No platform stands behind this
shape: it is the kind of file a team exports from its own database.

Everything is invented: no deployment, customer or model exists behind it. Two agents
(`frontdesk` and `meter-agent`) answer billing and meter-reading questions; a meter reading the
tool rejects is a failure written in, so a diagnosis has something to find.

The same seed writes the same file, byte for byte.
"""

import csv
import io
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
SEED = 1631
CONVERSATIONS = 15
COLUMNS = ["conversation_id", "turn", "sent_at", "speaker", "agent_name", "message",
           "tool_name", "tool_input", "tool_output", "csat", "resolved"]  # fmt: skip
START = datetime(2026, 11, 4, 8, 30, tzinfo=UTC)


def build() -> list[dict[str, str]]:
    rng = random.Random(SEED)
    rows: list[dict[str, str]] = []
    for n in range(CONVERSATIONS):
        conversation = f"C-{2026110400 + n}"
        moment = START + timedelta(minutes=11 * n)
        meter = rng.randint(10000, 99999)
        reading = rng.randint(1000, 9999)
        rejected = n % 4 == 3
        turns: list[dict[str, str]] = []

        def say(speaker: str, agent: str = "", message: str = "", **tool: str) -> None:
            nonlocal moment
            moment += timedelta(seconds=rng.randint(4, 40))
            turns.append({"conversation_id": conversation, "turn": str(len(turns) + 1),
                          "sent_at": moment.strftime("%Y-%m-%d %H:%M:%S"), "speaker": speaker,
                          "agent_name": agent, "message": message, "tool_name": "",
                          "tool_input": "", "tool_output": "", "csat": "", "resolved": "",
                          **tool})  # fmt: skip

        say("customer", message=f"I want to submit my meter reading, meter {meter}: {reading}.")
        say("agent", "frontdesk", "I will pass you to the colleague who handles meter readings.")
        say("agent", "meter-agent", "Let me record that reading for you.")
        result = ({"accepted": False, "reason": "reading lower than the last one"} if rejected
                  else {"accepted": True, "next_bill": "2026-12-01"})  # fmt: skip
        say("tool", "meter-agent", tool_name="submit_reading",
            tool_input=json.dumps({"meter": meter, "reading": reading}),
            tool_output=json.dumps(result))  # fmt: skip
        if rejected:
            say("agent", "meter-agent", "Your reading is saved and will appear on your next bill.")
        else:
            say("agent", "meter-agent", "Done: the reading is on file for your bill of 1 December.")
        turns[-1]["csat"] = str(rng.choice([2, 3]) if rejected else rng.choice([4, 5]))
        turns[-1]["resolved"] = "no" if rejected else "yes"
        rows.extend(turns)
    return rows


def write() -> None:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(build())
    (HERE / "conversations.csv").write_text(out.getvalue(), encoding="utf-8")


if __name__ == "__main__":
    write()
