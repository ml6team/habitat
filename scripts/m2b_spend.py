# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6.0.2,<7"]
# ///
"""The spend a cloud run (milestone M2b) should expect per step, from the workspace's price
table and the assumptions below. Replace the assumptions with the run's measurements
(`habitat spend`, the contract run's report) and run it again.

    uv run --script scripts/m2b_spend.py [--workspace examples/commerce-demo]
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]

# --- Assumptions (plan-v1 "Cost and compute" and "Candidate models"; design notes 087, 088) ---
AGENT_CALLS = 30  # resolve calls per tau episode (plan-v1: 20 to 40)
AGENT_INPUT = 5_000  # input tokens per agent call (plan-v1: 150,000 over 30 calls)
AGENT_OUTPUT = 300  # visible output tokens per agent call (plan-v1)
AGENT_THINKING = 500  # thinking tokens per call at medium: unmeasured, billed as output
CACHED_SHARES = (0.8, 0.5)  # plan-v1's 80%, and 50% if V19 (tools after the conversation) bites
CUSTOMER_CALLS = 30  # customer turns per episode (plan-v1: a comparable number of calls)
CUSTOMER_INPUT = 2_000
CUSTOMER_OUTPUT = 60  # gemini-3.1-flash-lite thinks at minimal by default
JUDGE_CALLS = 2  # completion and quality per episode (note 079)
JUDGE_INPUT = 10_000  # plan-v1: two calls over a trace of about 10,000 tokens
JUDGE_OUTPUT = 1_300  # 300 visible and 1,000 thinking: gemini-3.5-flash defaults to medium
PERSON_INPUT = 5_000  # one call per request (note 084)
PERSON_OUTPUT = 1_200  # adaptive thinking included
REFLECT_CALLS = 12  # GEPA reflection calls per context round
REFLECT_INPUT = 20_000
REFLECT_OUTPUT = 3_000
CONTRACT_RUN = (0.10, 0.31)  # expected and worst case, from the probe plan (note 087)
# A partner model's list price, which prices.yaml does not hold.
PARTNER = {"input": 2.20, "cached_input": 0.11, "output": 11.00}  # claude-sonnet-5-5, eu


@dataclass(frozen=True)
class Prices:
    agent: dict[str, float]
    customer: dict[str, float]
    judge: dict[str, float]
    person: dict[str, float]
    per_tokens: int


def load(workspace: Path) -> Prices:
    table = yaml.safe_load((workspace / "prices.yaml").read_text())
    models = table["models"]
    return Prices(
        agent=models["gemini-3.5-flash-lite"],
        customer=models["gemini-3.1-flash-lite"],
        judge=models["gemini-3.5-flash"],
        person=models.get("claude-sonnet-5-5", PARTNER),
        per_tokens=int(table["per_tokens"]),
    )


def cost(price: dict[str, float], per: int, inputs: float, outputs: float, cached: float) -> float:
    return (
        inputs * (1 - cached) * price["input"]
        + inputs * cached * price["cached_input"]
        + outputs * price["output"]
    ) / per


def episode(p: Prices, cached: float, judged: bool) -> float:
    agent = AGENT_CALLS * cost(
        p.agent, p.per_tokens, AGENT_INPUT, AGENT_OUTPUT + AGENT_THINKING, cached
    )
    customer = CUSTOMER_CALLS * cost(p.customer, p.per_tokens, CUSTOMER_INPUT, CUSTOMER_OUTPUT, 0)
    judges = (
        JUDGE_CALLS * cost(p.judge, p.per_tokens, JUDGE_INPUT, JUDGE_OUTPUT, 0) if judged else 0
    )
    return agent + customer + judges


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=REPO / "examples" / "commerce-demo")
    workspace = parser.parse_args().workspace
    p = load(workspace)
    person = cost(p.person, p.per_tokens, PERSON_INPUT, PERSON_OUTPUT, 0)
    reflect = REFLECT_CALLS * cost(p.judge, p.per_tokens, REFLECT_INPUT, REFLECT_OUTPUT, 0)
    high, low = CACHED_SHARES
    rows = [
        ("An episode, agent and customer", 1),
        ("Smoke: a governed episode per department (step 9)", 4),
        ("Ava's sealed set, 60 tasks x 3 repeats, one arm", 180),
        ("A full harness gate: validation 2 x 21, sealed 2 x 180 (step 11)", 402),
        ("A context round of 60 episodes, with reflection (step 12)", 60),
    ]
    print("| Step | Episodes | 80% cached | 50% cached | 80% cached, both judges on |")
    print("|---|---|---|---|---|")
    print(
        f"| The contract run (step 6) | 22 calls | ${CONTRACT_RUN[0]:.2f} expected | "
        f"${CONTRACT_RUN[1]:.2f} worst case | - |"
    )
    for name, n in rows:
        extra = reflect if "context round" in name else 0.0
        a = n * episode(p, high, False) + extra
        b = n * episode(p, low, False) + extra
        c = n * episode(p, high, True) + extra
        print(f"| {name} | {n} | ${a:.2f} | ${b:.2f} | ${c:.2f} |")
    print(f"| A simulated person's answer (claude-sonnet-5-5) | 1 call | ${person:.3f} | | |")


if __name__ == "__main__":
    main()
