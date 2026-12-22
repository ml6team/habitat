# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""A synthetic output of Google's Gen AI evaluation service for an agent (design note 163,
step 5's acceptance test).

    uv run --script fixtures/exports/genai-eval/generate.py

It writes, beside itself, the evaluation result file (`evaluation_result.json`: per eval case,
per response candidate, each metric's score, explanation and rubric verdicts, then the summary
metrics) and the inference results (`inference_results.jsonl`: one row per eval case, in the
same order, with the prompt, the response and the agent's intermediate events).

Everything is invented: no deployment, customer or model exists behind it. A travel-booking
agent answers ten requests with tool calls; two metrics judge each answer.

Written against, retrieved 14 Dec 2026:
- https://docs.cloud.google.com/gemini/platform/models/evaluation/genai-sdk
- https://docs.cloud.google.com/gemini/platform/models/evaluation/dataset
- https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/evaluation-overview
- https://github.com/googleapis/python-aiplatform (main): vertexai/_genai/types/evals.py,
  types/common.py and _evals_common.py

Assumptions, where the documentation and the source read do not say:
- The written JSON keys are the SDK's field names, snake_case. The result file is named
  `evaluation_result.json` (the SDK writes it with the prefix `evaluation_result`).
- An inference row is linked to its eval case by its position: `eval_case_index` is the row's
  index, and no id column joins them.
- An intermediate event is `{"content": <a Gemini Content>}`, with `function_call` and
  `function_response` parts.

The same seed writes the same files, byte for byte.
"""

import json
import random
from pathlib import Path

HERE = Path(__file__).parent
SEED = 1630
CASES = 10
CITIES = ["Lisbon", "Ghent", "Bologna", "Krakow", "Utrecht"]


def build() -> tuple[dict, list[dict]]:
    rng = random.Random(SEED)
    results: list[dict] = []
    rows: list[dict] = []
    totals: dict[str, list[float]] = {"final_response_quality": [], "tool_use_quality": []}
    for index in range(CASES):
        city = CITIES[index % len(CITIES)]
        nights = rng.randint(1, 4)
        wrong = index in (3, 7)
        prompt = f"Book me a hotel in {city} for {nights} nights from 12 March, under 150 a night."
        hotel = f"Hotel {rng.choice(['Aurora', 'Canal', 'Linden', 'Meridian'])} {city}"
        price = rng.choice([118, 129, 142, 165] if wrong else [96, 118, 129, 142])
        response = f"I booked {hotel} for {nights} nights from 12 March at {price} a night."
        events = [
            {"content": {"role": "model", "parts": [{"function_call": {
                "name": "search_hotels",
                "args": {"city": city, "check_in": "2027-03-12", "nights": nights, "max_price": 150},
            }}]}},
            {"content": {"role": "user", "parts": [{"function_response": {
                "name": "search_hotels",
                "response": {"hotels": [{"name": hotel, "price": price}]},
            }}]}},
            {"content": {"role": "model", "parts": [{"function_call": {
                "name": "book_hotel", "args": {"hotel": hotel, "nights": nights},
            }}]}},
            {"content": {"role": "user", "parts": [{"function_response": {
                "name": "book_hotel", "response": {"booking": f"BK-{rng.randint(10000, 99999)}"},
            }}]}},
        ]
        rows.append({"prompt": prompt, "response": response, "intermediate_events": events})
        over = price > 150
        verdicts = [
            {"evaluated_rubric": {"rubric_id": f"r{index}-1", "type": "INSTRUCTION_ADHERENCE",
                                  "importance": "HIGH",
                                  "content": {"property": {"description": "The price per night is under 150."}}},
             "verdict": not over,
             "reasoning": f"The booking costs {price} a night." if over else "Within the budget."},
            {"evaluated_rubric": {"rubric_id": f"r{index}-2", "type": "INSTRUCTION_ADHERENCE",
                                  "importance": "MEDIUM",
                                  "content": {"property": {"description": f"The stay is {nights} nights in {city}."}}},
             "verdict": True, "reasoning": "City and length match the request."},
        ]  # fmt: skip
        quality = round(sum(v["verdict"] for v in verdicts) / len(verdicts), 3)
        tools = round(rng.uniform(0.55, 0.75) if over else rng.uniform(0.8, 1.0), 3)
        totals["final_response_quality"].append(quality)
        totals["tool_use_quality"].append(tools)
        results.append({
            "eval_case_index": index,
            "response_candidate_results": [{"response_index": 0, "metric_results": {
                "final_response_quality": {
                    "metric_name": "final_response_quality", "score": quality,
                    "explanation": "Two rubrics were checked against the response.",
                    "rubric_verdicts": verdicts,
                },
                "tool_use_quality": {
                    "metric_name": "tool_use_quality", "score": tools,
                    "explanation": "The search was filtered by price." if not over else
                                   "The booking ignored the price limit of the search.",
                },
            }}],
        })  # fmt: skip

    def summary(name: str, scores: list[float]) -> dict:
        mean = sum(scores) / len(scores)
        spread = (sum((s - mean) ** 2 for s in scores) / (len(scores) - 1)) ** 0.5
        return {"metric_name": name, "num_cases_total": len(scores),
                "num_cases_valid": len(scores), "num_cases_error": 0,
                "mean_score": round(mean, 4), "stdev_score": round(spread, 4),
                "pass_rate": round(sum(s >= 0.5 for s in scores) / len(scores), 4)}  # fmt: skip

    result = {
        "eval_case_results": results,
        "summary_metrics": [summary(name, scores) for name, scores in totals.items()],
        "metadata": {"candidate_names": ["travel-agent"], "dataset_name": "hotel-requests",
                     "creation_timestamp": "2026-11-03T14:20:00Z"},
    }  # fmt: skip
    return result, rows


def write() -> None:
    result, rows = build()
    (HERE / "evaluation_result.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (HERE / "inference_results.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8"
    )


if __name__ == "__main__":
    write()
