"""OTLP/JSON spans and log records under the GenAI conventions, as the interchange (design
note 163 §8, `otel-genai`).

A span is a span, its attributes and events as they come. An evaluation is the event
`gen_ai.evaluation.result`, on a span or as a log record: its subject is the span it names,
else the response id it carries, else its trace. The conventions name no giver, so an
evaluation is a judge's. Any other log record is skipped.
"""

from adapter_kit import kit

EVALUATION = "gen_ai.evaluation.result"
STATUSES = {0: "unset", 1: "ok", 2: "error"}


def _status(span):
    status = span.get("status") or {}
    code = status.get("code")
    if isinstance(code, str):
        code = {"STATUS_CODE_OK": 1, "STATUS_CODE_ERROR": 2}.get(code, 0)
    return STATUSES.get(code or 0, "unset"), status.get("message")


def _evaluation(record, attributes, at, trace, span):
    score = attributes.get("gen_ai.evaluation.score.value")
    subject = {}
    if trace and span:
        subject = {"trace": trace, "span": span}
    elif attributes.get("gen_ai.response.id"):
        subject = {"response_id": attributes["gen_ai.response.id"]}
    elif trace:
        subject = {"trace": trace}
    else:
        return kit.skip(record, reason="an evaluation that names no span, response or trace")
    kept = {
        k: v for k, v in attributes.items()
        if not k.startswith("gen_ai.evaluation.") and k != "gen_ai.response.id"
    }
    return kit.evaluation(
        record,
        name=attributes.get("gen_ai.evaluation.name") or "evaluation",
        score=score if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
        label=kit.text(attributes.get("gen_ai.evaluation.score.label")),
        explanation=kit.text(attributes.get("gen_ai.evaluation.explanation")),
        given_by="judge",  # the conventions name no giver: an evaluator's result
        at=at,
        attributes=kept,
        **subject,
    )


def _span(record):
    span = record["span"]
    status, message = _status(span)
    events = []
    evaluations = []
    for event in span.get("events") or []:
        attributes = kit.otlp_attributes(event.get("attributes"))
        at = event.get("timeUnixNano") or span["startTimeUnixNano"]
        if event.get("name") == EVALUATION:
            evaluations.append(_evaluation(record, attributes, at, span["traceId"], span["spanId"]))
        else:
            events.append(kit.event(name=event.get("name") or "event", at=at, attributes=attributes))
    attributes = kit.otlp_attributes(span.get("attributes"))
    resource = kit.otlp_attributes((record.get("resource") or {}).get("attributes"))
    if resource.get("service.name"):
        attributes.setdefault("service.name", resource["service.name"])
    scope = record.get("scope") or {}
    if scope.get("name"):
        attributes.setdefault("otel.scope.name", scope["name"])
    if scope.get("version"):
        attributes.setdefault("otel.scope.version", scope["version"])
    made = kit.span(
        record,
        trace=span["traceId"],
        span=span["spanId"],
        parent=span.get("parentSpanId") or None,
        name=span.get("name") or "span",
        start=span["startTimeUnixNano"],
        end=span.get("endTimeUnixNano") or span["startTimeUnixNano"],
        status=status,
        status_message=message,
        attributes=attributes,
        events=events,
    )
    return [made, *evaluations]


def _log(record):
    log = record["log"]
    attributes = kit.otlp_attributes(log.get("attributes"))
    name = log.get("eventName") or attributes.pop("event.name", None)
    if name != EVALUATION:
        return [kit.skip(record, reason="a log record that is no evaluation")]
    at = log.get("timeUnixNano") or log.get("observedTimeUnixNano")
    return [_evaluation(record, attributes, at, log.get("traceId"), log.get("spanId"))]


def adapt(group):
    items = []
    for record in group["records"].get("otlp", []):
        if record["kind"] == "span":
            items.extend(_span(record))
        else:
            items.extend(_log(record))
    return items
