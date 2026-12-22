"""Langfuse's observations and scores as the interchange (design note 163 §8, `langfuse`).

An observation is a span: its type says its kind (`generation` and `embedding` are model
calls, `tool` a tool call, `agent` an agent), its usage its tokens, its input and output its
content, kept as Langfuse's own JSON text since the export holds no GenAI-shaped messages. A
tag `process:<name>` states the process. A score is an evaluation of its observation, or of its
trace: an evaluator's is a judge's, an annotation a person's, the API's a signal.
"""

from adapter_kit import kit

GIVERS = {"EVAL": "judge", "ANNOTATION": "person", "API": "signal"}
OPERATIONS = {
    "generation": "chat",
    "embedding": "embeddings",
    "tool": "execute_tool",
    "agent": "invoke_agent",
}
INPUT_TOKENS = ("input", "promptTokens", "input_tokens")
OUTPUT_TOKENS = ("output", "completionTokens", "output_tokens")
CACHED_TOKENS = ("cache_read_input_tokens", "input_cached_tokens")


def _process(tags):
    for tag in tags or []:
        if isinstance(tag, str) and tag.startswith("process:"):
            return tag[len("process:"):]
    return None


def _count(usage, names):
    for name in names:
        value = usage.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def _span(observation):
    kind = str(observation.get("type") or "span").lower()
    name = observation.get("name") or kind
    attributes = {
        "langfuse.observation.type": kind,
        "langfuse.trace.name": observation.get("traceName"),
        "langfuse.user.id": observation.get("userId"),
        "langfuse.level": observation.get("level"),
        "langfuse.tags": list(observation.get("tags") or []),
        "gen_ai.conversation.id": observation.get("sessionId"),
        "habitat.process": _process(observation.get("tags")),
    }
    operation = OPERATIONS.get(kind)
    if operation is not None:
        attributes["gen_ai.operation.name"] = operation
    given = kit.text(observation.get("input"))
    returned = kit.text(observation.get("output"))
    if kind in ("generation", "embedding"):
        usage = observation.get("usageDetails") or observation.get("usage") or {}
        attributes.update(
            {
                "gen_ai.request.model": observation.get("model"),
                "gen_ai.input.messages": given,
                "gen_ai.output.messages": returned,
                "gen_ai.usage.input_tokens": _count(usage, INPUT_TOKENS),
                "gen_ai.usage.output_tokens": _count(usage, OUTPUT_TOKENS),
                "gen_ai.usage.cache_read.input_tokens": _count(usage, CACHED_TOKENS),
            }
        )
    elif kind == "tool":
        attributes.update(
            {
                "gen_ai.tool.name": name,
                "gen_ai.tool.call.arguments": given,
                "gen_ai.tool.call.result": returned,
            }
        )
    else:
        if kind == "agent":
            attributes["gen_ai.agent.name"] = name
        attributes.update({"langfuse.input": given, "langfuse.output": returned})
    failed = str(observation.get("level") or "").upper() == "ERROR"
    return kit.span(
        observation,
        trace=observation["traceId"],
        span=observation["id"],
        parent=observation.get("parentObservationId"),
        name=name,
        start=observation["startTime"],
        end=observation.get("endTime") or observation["startTime"],
        status="error" if failed else "unset",
        status_message=observation.get("statusMessage"),
        attributes=attributes,
    )


def _evaluation(score):
    value = score.get("value")
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    data_type = str(score.get("dataType") or "").upper()
    if data_type == "BOOLEAN" and numeric:
        label = "true" if value >= 0.5 else "false"
    else:
        label = kit.text(score.get("stringValue"))
    subject = {"trace": score["traceId"]}
    if score.get("observationId"):
        subject["span"] = score["observationId"]
    return kit.evaluation(
        score,
        name=score.get("name") or "score",
        score=value if numeric else None,
        label=label,
        explanation=score.get("comment"),
        given_by=GIVERS.get(str(score.get("source") or "").upper(), "signal"),
        at=score["timestamp"],
        attributes={"langfuse.score.id": score.get("id"), "langfuse.score.data_type": data_type},
        **subject,
    )


def adapt(group):
    records = group["records"]
    items = [_span(o) for o in records.get("observations", [])]
    items.extend(_evaluation(s) for s in records.get("scores", []))
    return items
