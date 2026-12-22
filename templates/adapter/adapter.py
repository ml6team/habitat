"""An example source's conversation turns as the interchange (design note 163 §2 to §6).

Replace this with what your source holds. One turn is one model call; a rating is an
evaluation of its conversation; a turn of the system prompt is accounted for and skipped.
`adapt` is given one group, `{"key": ..., "records": {stream: [record, ...]}}`, and returns the
items made with the kit, each naming the records it came from.
"""

from adapter_kit import kit


def _turn(turn, conversation):
    return kit.span(
        turn,
        trace=conversation,
        span=turn["turn_id"],
        name="chat " + str(turn.get("model") or "model"),
        start=turn["started_at"],
        duration_ms=turn.get("latency_ms") or 0,
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": turn.get("model"),
            "gen_ai.agent.name": turn.get("agent"),
            "gen_ai.conversation.id": conversation,
            "gen_ai.input.messages": kit.messages(("user", turn.get("asked"))),
            "gen_ai.output.messages": kit.messages(("assistant", turn.get("answered"))),
            "gen_ai.usage.input_tokens": turn.get("input_tokens"),
            "gen_ai.usage.output_tokens": turn.get("output_tokens"),
        },
    )


def adapt(group):
    conversation = group["key"]
    items = []
    for turn in group["records"].get("turns", []):
        if turn.get("role") == "system":
            items.append(kit.skip(turn, reason="the system prompt is not a model call"))
            continue
        items.append(_turn(turn, conversation))
        if turn.get("rating") is not None:
            items.append(
                kit.evaluation(
                    turn,
                    trace=conversation,
                    name="rating",
                    label=str(turn["rating"]),
                    given_by="person",
                    at=turn["started_at"],
                )
            )
    return items
