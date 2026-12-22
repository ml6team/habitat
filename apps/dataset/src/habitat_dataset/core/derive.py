"""The derivation (design note 163 §5): a load's items and its settings as the contract's rows
(note 159 §2). Pure, Habitat's, and the same for every adapter: an adapter says what the
source says; the settings say what it means.

- **A case** is chosen by the setting `case`: its trace (the default), its conversation
  (`gen_ai.conversation.id`) or an attribute's value, read from any span of a trace. A trace
  without the chosen key is a case of its own, keyed by its trace, and counted.
- **Its process** is `habitat.process`; else the outermost `invoke_workflow` span's agent name;
  else the settings'.
- **A step** is an `invoke_agent` span and what is nested under it, up to the next agent
  below. A case without one is one step. Its department is the settings' for the agent, else
  `habitat.department`, else the agent's name.
- **A hand-over** is stated by `habitat.handover.to`; else it is inferred from nesting (an agent
  under another) or timing (the agent before), and marked so.
- **A root span** is the case's own, which no source records: always added, marked inferred.
- **An outcome** is every evaluation of something in the load, on the span it names, or on the
  case's root span for a trace or a case; an evaluation of nothing in the load is counted and
  not written. The case's verdict is the evaluation the settings name: a case without it has no
  verdict, never a pass.
- **The stored ids** are minted from the load's key and the source's keys (§8); a try mints
  none and keeps the source's keys, which reads more easily.

`call` is note 150 §4's rule with note 163's: `execute_tool` is a tool call, and an agent's or
a workflow's operation is no model call. Token counts and the provider are read from the
conventions' current names, then their older ones; nothing is renamed.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, cast

from habitat_dataset.core.index import Interaction, call_content
from habitat_dataset.core.interchange import EvaluationItem, Item, SpanItem

Attributes = tuple[Mapping[str, Any], ...]
Call = Literal["model", "tool", "other"]
EVALUATION = "gen_ai.evaluation.result"
OPERATION = "gen_ai.operation.name"
AGENT_OPERATION = "invoke_agent"
WORKFLOW_OPERATION = "invoke_workflow"
OTHER_OPERATIONS = frozenset({"invoke_agent", "invoke_workflow", "create_agent", "plan"})
CONVERSATION = "gen_ai.conversation.id"
RESPONSE_ID = "gen_ai.response.id"
REASONING_NAMES = ("gen_ai.usage.reasoning.output_tokens", "gen_ai.usage.reasoning_tokens")
PROVIDER_NAMES = ("gen_ai.provider.name", "gen_ai.system")
DEPRECATED_NAMES = (
    "gen_ai.system",
    "gen_ai.usage.reasoning_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
    "gen_ai.usage.prompt_tokens",
    "gen_ai.usage.completion_tokens",
)
MESSAGES = ("gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.system_instructions")
RIGHT = ("true", "pass", "passed", "right", "yes", "1", "resolved")


@dataclass(frozen=True)
class Verdict:
    """Which evaluation is a case's verdict, and how it reads: a score at or above `at_least`,
    or a label among `right`, is right; anything else it holds is wrong."""

    evaluation: str
    right: tuple[str, ...] = RIGHT
    at_least: float = 0.5


@dataclass(frozen=True)
class Settings:
    """What a load's items mean (§8): which key is a case, which evaluation is the verdict,
    which agent is in which department, and the process when the source states none."""

    case: str = "trace"  # trace | conversation | attribute:<name>
    verdict: Verdict | None = None
    departments: Mapping[str, str] = field(default_factory=dict[str, str])
    process: str | None = None


@dataclass(frozen=True)
class Ids:
    """The stored ids: minted from the load's key (§8), or the source's keys when there is
    none (a try)."""

    key: str | None = None

    def trace(self, trace: str) -> str:
        return trace if self.key is None else _hex(f"{self.key}/trace/{trace}", 32)

    def span(self, trace: str, span: str) -> str:
        return span if self.key is None else _hex(f"{self.key}/span/{trace}/{span}", 16)

    def own(self, *parts: str) -> str:
        """An id for a span the derivation adds (a case's root, a hand-over)."""
        return _hex("/".join((self.key or "", *parts)), 16)


@dataclass(frozen=True)
class CaseRow:
    run: str
    case_id: str
    process: str | None
    title: str | None
    opened_at: datetime
    closed_at: datetime
    outcome: str | None


@dataclass(frozen=True)
class StepRow:
    run: str
    episode: str
    case_id: str
    step: int
    agent: str
    department: str
    task: str
    started_at: datetime
    ended_at: datetime
    outcome: str | None


@dataclass(frozen=True)
class SpanRow:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_ns: int
    end_ns: int
    started_at: datetime
    run: str
    case_id: str
    episode: str | None
    role: str | None
    call: Call
    model: str | None
    tool: str | None
    failed: bool
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    attributes: Attributes
    events: Attributes = ()
    handover: bool = False
    inferred: bool = False
    reasoning_tokens: int | None = None
    status_message: str = ""
    provider: str | None = None


@dataclass(frozen=True)
class OutcomeRow:
    case_id: str
    episode: str | None
    span_id: str
    name: str
    label: str | None
    value: float | None
    given_by: str
    comment: str | None
    at: datetime


@dataclass(frozen=True)
class Counts:
    """What the derivation found that the report shows (§6, the shape)."""

    unmatched: int = 0
    keyed_by_trace: int = 0
    handovers_stated: int = 0
    handovers_inferred: int = 0
    orphans: int = 0
    processes_inferred: int = 0


@dataclass(frozen=True)
class Loaded:
    run: str
    cases: tuple[CaseRow, ...]
    steps: tuple[StepRow, ...]
    spans: tuple[SpanRow, ...]
    outcomes: tuple[OutcomeRow, ...]
    interactions: tuple[Interaction, ...]
    counts: Counts = Counts()


def _hex(text: str, length: int) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:length]


def moment(ns: int) -> datetime:
    return datetime.fromtimestamp(ns // 1_000_000_000, UTC).replace(
        microsecond=(ns % 1_000_000_000) // 1_000
    )


def otlp_value(value: object) -> dict[str, Any]:
    """A plain value as an OTLP JSON `AnyValue`: mappings and lists as structured values."""
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, Mapping):
        held = cast(Mapping[str, object], value)
        return {
            "kvlistValue": {
                "values": [{"key": str(k), "value": otlp_value(v)} for k, v in held.items()]
            }
        }
    if isinstance(value, list | tuple):
        return {"arrayValue": {"values": [otlp_value(v) for v in cast(Sequence[object], value)]}}
    return {"stringValue": "" if value is None else str(value)}


def attribute(key: str, value: object) -> Mapping[str, Any]:
    """One OTLP JSON key-value."""
    return {"key": key, "value": otlp_value(value)}


def _otlp(pairs: Mapping[str, object]) -> Attributes:
    return tuple(attribute(k, v) for k, v in pairs.items() if v is not None)


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _first(attributes: Mapping[str, Any], names: Sequence[str]) -> object:
    return next((attributes[n] for n in names if attributes.get(n) is not None), None)


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def call_of(attributes: Mapping[str, Any]) -> Call:
    """Note 150 §4's rule, with note 163 §2's ahead of the model rule."""
    operation = attributes.get(OPERATION)
    if operation == "execute_tool":
        return "tool"
    if operation in OTHER_OPERATIONS:
        return "other"
    if OPERATION in attributes or "gen_ai.usage.input_tokens" in attributes:
        return "model"
    if attributes.get("mcp.method.name") == "tools/call":
        return "tool"
    return "other"


def _content(value: object) -> str | None:
    """Messages or a tool's payload as text: text as it is, structured values as JSON."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _arguments(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def older_forms(items: Sequence[Item]) -> dict[str, int]:
    """Deprecated names, and messages given as JSON text rather than structured values (§6)."""
    found: dict[str, int] = {}
    for item in items:
        if not isinstance(item, SpanItem):
            continue
        for name in DEPRECATED_NAMES:
            if name in item.attributes:
                found[name] = found.get(name, 0) + 1
        if any(isinstance(item.attributes.get(m), str) for m in MESSAGES):
            found["messages as JSON strings"] = found.get("messages as JSON strings", 0) + 1
    return dict(sorted(found.items()))


def _case_key(settings: Settings, spans: Sequence[SpanItem]) -> str | None:
    if settings.case == "trace":
        return spans[0].trace
    name = (
        CONVERSATION if settings.case == "conversation" else settings.case.split(":", 1)[1].strip()
    )
    return next(
        (str(s.attributes[name]) for s in spans if s.attributes.get(name) not in (None, "")), None
    )


def _verdict(
    found: Sequence[EvaluationItem], verdict: Verdict | None, right: str, wrong: str
) -> str | None:
    named = [e for e in found if verdict is not None and e.name == verdict.evaluation]
    if not named or verdict is None:
        return None
    latest = max(named, key=lambda e: e.at)
    if latest.score is not None:
        return right if latest.score >= verdict.at_least else wrong
    if latest.label is not None:
        return right if latest.label.strip().lower() in verdict.right else wrong
    return None


def _event(evaluation: EvaluationItem) -> Mapping[str, Any]:
    pairs: dict[str, object] = {
        "gen_ai.evaluation.name": evaluation.name,
        "gen_ai.evaluation.score.value": evaluation.score,
        "gen_ai.evaluation.score.label": evaluation.label,
        "gen_ai.evaluation.explanation": evaluation.explanation,
        "habitat.outcome.given_by": evaluation.given_by,
        **{
            k: v for k, v in evaluation.attributes.items() if not k.startswith("gen_ai.evaluation.")
        },
    }
    return {
        "timeUnixNano": str(evaluation.at),
        "name": EVALUATION,
        "attributes": list(_otlp(pairs)),
    }


@dataclass
class _Case:
    key: str
    spans: list[SpanItem]
    keyed_by_trace: bool


def _cases(spans: Sequence[SpanItem], settings: Settings) -> list[_Case]:
    traces: dict[str, list[SpanItem]] = {}
    for item in spans:
        traces.setdefault(item.trace, []).append(item)
    cases: dict[str, _Case] = {}
    for trace in sorted(traces, key=lambda t: (min(s.start for s in traces[t]), t)):
        held = sorted(traces[trace], key=lambda s: (s.start, s.span))
        key = _case_key(settings, held)
        fallback = key is None
        found = cases.setdefault(key or trace, _Case(key or trace, [], fallback))
        found.spans.extend(held)
    return sorted(cases.values(), key=lambda c: (min(s.start for s in c.spans), c.key))


def derive(
    items: Sequence[Item],
    settings: Settings,
    run: str,
    ids: Ids | None = None,
    provenance: Mapping[str, str] | None = None,
) -> Loaded:
    """The contract's rows of a load's items. `provenance` names what made the load (the
    attributes `habitat.load` and, per adapter, `habitat.adapter`), set on every stored span."""
    minted = ids or Ids()
    spans_in = [i for i in items if isinstance(i, SpanItem)]
    evaluations = sorted(
        (i for i in items if isinstance(i, EvaluationItem)), key=lambda e: (e.at, e.name)
    )
    cases = _cases(spans_in, settings)
    case_of_trace = {s.trace: c.key for c in cases for s in c.spans}
    place = {(s.trace, s.span): s for s in spans_in}
    by_response = {
        str(s.attributes[RESPONSE_ID]): s for s in spans_in if s.attributes.get(RESPONSE_ID)
    }
    on_span: dict[tuple[str, str], list[EvaluationItem]] = {}
    on_case: dict[str, list[EvaluationItem]] = {}
    unmatched = 0
    case_keys = {c.key for c in cases}
    for evaluation in evaluations:
        subject = evaluation.subject
        if "span" in subject and (subject["trace"], subject["span"]) in place:
            on_span.setdefault((subject["trace"], subject["span"]), []).append(evaluation)
        elif "response_id" in subject and subject["response_id"] in by_response:
            target = by_response[subject["response_id"]]
            on_span.setdefault((target.trace, target.span), []).append(evaluation)
        elif set(subject) == {"trace"} and subject["trace"] in case_of_trace:
            on_case.setdefault(case_of_trace[subject["trace"]], []).append(evaluation)
        elif "case" in subject and subject["case"] in case_keys:
            on_case.setdefault(subject["case"], []).append(evaluation)
        else:
            unmatched += 1
    parts = [
        _derive_case(
            case, settings, run, minted, provenance or {}, on_span, on_case.get(case.key, [])
        )
        for case in cases
    ]
    counts = Counts(
        unmatched=unmatched,
        keyed_by_trace=sum(1 for c in cases if c.keyed_by_trace and settings.case != "trace"),
        handovers_stated=sum(p.counts.handovers_stated for p in parts),
        handovers_inferred=sum(p.counts.handovers_inferred for p in parts),
        orphans=sum(p.counts.orphans for p in parts),
        processes_inferred=sum(p.counts.processes_inferred for p in parts),
    )
    return Loaded(
        run,
        tuple(r for p in parts for r in p.cases),
        tuple(r for p in parts for r in p.steps),
        tuple(r for p in parts for r in p.spans),
        tuple(r for p in parts for r in p.outcomes),
        tuple(r for p in parts for r in p.interactions),
        counts,
    )


def _derive_case(
    case: _Case,
    settings: Settings,
    run: str,
    ids: Ids,
    provenance: Mapping[str, str],
    on_span: Mapping[tuple[str, str], Sequence[EvaluationItem]],
    on_case: Sequence[EvaluationItem],
) -> Loaded:
    """One case with its steps, spans, outcomes and interactions."""
    held = case.spans
    by_place = {(s.trace, s.span): s for s in held}
    opened_ns = min(s.start for s in held)
    closed_ns = max(s.end for s in held)
    first_trace = held[0].trace
    root_trace = ids.trace(first_trace)
    root_id = ids.own("root", case.key)
    tops = [s for s in held if s.parent is None or (s.trace, s.parent) not in by_place]
    title = tops[0].name if tops else held[0].name
    orphans = sum(1 for s in held if s.parent is not None and (s.trace, s.parent) not in by_place)

    stated_process = next(
        (
            _str(s.attributes.get("habitat.process"))
            for s in held
            if _str(s.attributes.get("habitat.process"))
        ),
        None,
    )
    workflow = next(
        (
            _str(s.attributes.get("gen_ai.agent.name")) or s.name
            for s in held
            if s.attributes.get(OPERATION) == WORKFLOW_OPERATION
        ),
        None,
    )
    process = stated_process or workflow or settings.process
    process_inferred = stated_process is None and workflow is not None

    def agent_name(span: SpanItem) -> str:
        return _str(span.attributes.get("gen_ai.agent.name")) or span.name

    def agent_above(span: SpanItem | None) -> SpanItem | None:
        seen: set[tuple[str, str]] = set()
        found = span
        while found is not None and (found.trace, found.span) not in seen:
            if found.attributes.get(OPERATION) == AGENT_OPERATION:
                return found
            seen.add((found.trace, found.span))
            found = by_place.get((found.trace, found.parent)) if found.parent else None
        return None

    agents = [s for s in held if s.attributes.get(OPERATION) == AGENT_OPERATION]
    lone = not agents
    episode_ids = {(a.trace, a.span): ids.span(a.trace, a.span) for a in agents}

    def episode_of(span: SpanItem) -> str | None:
        if lone:
            return root_id
        above = agent_above(span)
        return episode_ids[(above.trace, above.span)] if above is not None else None

    def department_of(agent: str, span: SpanItem | None) -> str:
        stated = _str(span.attributes.get("habitat.department")) if span is not None else None
        return settings.departments.get(agent) or stated or agent

    heads: list[tuple[str, str, int, int, SpanItem | None]] = (
        [(root_id, title or "unknown", opened_ns, closed_ns, None)]
        if lone
        else [(episode_ids[(a.trace, a.span)], agent_name(a), a.start, a.end, a) for a in agents]
    )
    steps: list[StepRow] = []
    for number, (episode, agent, started, ended, head) in enumerate(heads):
        scored = list(on_span.get((head.trace, head.span), ())) if head is not None else []
        steps.append(
            StepRow(
                run,
                episode,
                case.key,
                number,
                agent,
                department_of(agent, head),
                process or "",
                moment(started),
                moment(ended),
                _verdict(scored, settings.verdict, "pass", "fail"),
            )
        )
    agent_of = {episode: agent for episode, agent, _, _, _ in heads}
    head_of = {episode: head for episode, _, _, _, head in heads}

    common = {"habitat.run": run, "habitat.case": case.key, **provenance}
    outcomes: list[OutcomeRow] = []
    events_of: dict[str, list[Mapping[str, Any]]] = {}

    def score(target: str, episode: str | None, evaluation: EvaluationItem) -> None:
        events_of.setdefault(target, []).append(_event(evaluation))
        outcomes.append(
            OutcomeRow(
                case.key,
                episode,
                target,
                evaluation.name,
                evaluation.label,
                evaluation.score,
                evaluation.given_by,
                evaluation.explanation,
                moment(evaluation.at),
            )
        )

    for evaluation in on_case:
        score(root_id, None, evaluation)
    for span in held:
        for evaluation in on_span.get((span.trace, span.span), ()):
            score(ids.span(span.trace, span.span), episode_of(span), evaluation)

    spans: list[SpanRow] = [
        SpanRow(
            root_trace,
            root_id,
            None,
            title or "case",
            opened_ns,
            closed_ns,
            moment(opened_ns),
            run,
            case.key,
            None,
            None,
            "other",
            None,
            None,
            False,
            None,
            None,
            None,
            _otlp({**common, "habitat.inferred": True}),
            tuple(events_of.get(root_id, ())),
            inferred=True,
        )
    ]
    interactions: list[Interaction] = []
    ordinals: dict[str, int] = {}
    step_number = {s.episode: s.step for s in steps}
    for span in held:
        attributes = span.attributes
        call = call_of(attributes)
        episode = episode_of(span)
        agent = agent_of.get(episode) if episode is not None else None
        stored_id = ids.span(span.trace, span.span)
        parent = (
            ids.span(span.trace, span.parent)
            if span.parent is not None and (span.trace, span.parent) in by_place
            else root_id
        )
        model = (
            (
                _str(attributes.get("gen_ai.request.model"))
                or _str(attributes.get("gen_ai.response.model"))
            )
            if call == "model"
            else None
        )
        tool = (_str(attributes.get("gen_ai.tool.name")) or span.name) if call == "tool" else None
        failed = span.status == "error"
        own: dict[str, object] = {
            "habitat.episode": episode,
            "habitat.agent": agent,
            "habitat.department": None
            if agent is None or "habitat.department" in attributes
            else department_of(agent, head_of.get(episode or "")),
            "habitat.source.trace": span.trace,
            "habitat.source.span": span.span,
            "habitat.source.record": list(span.sources),
        }
        if span.adapter:
            own["habitat.adapter"] = span.adapter
        stored = (*_otlp(attributes), *_otlp({**common, **own}))
        stored_events = tuple(
            {
                "timeUnixNano": str(e.get("at")),
                "name": str(e.get("name")),
                "attributes": list(_otlp(cast(Mapping[str, Any], e.get("attributes") or {}))),
            }
            for e in span.events
        )
        spans.append(
            SpanRow(
                ids.trace(span.trace),
                stored_id,
                parent,
                span.name,
                span.start,
                span.end,
                moment(span.start),
                run,
                case.key,
                episode,
                f"agent.{agent}" if agent else None,
                call,
                model,
                tool,
                failed,
                _whole(attributes.get("gen_ai.usage.input_tokens")),
                _whole(attributes.get("gen_ai.usage.cache_read.input_tokens")),
                _whole(attributes.get("gen_ai.usage.output_tokens")),
                stored,
                (*stored_events, *events_of.get(stored_id, ())),
                reasoning_tokens=_whole(_first(attributes, REASONING_NAMES)),
                status_message=span.status_message or "",
                provider=_str(_first(attributes, PROVIDER_NAMES)),
            )
        )
        if call == "other" or episode is None:
            continue
        ordinal = ordinals.get(episode, 0)
        ordinals[episode] = ordinal + 1
        returned = _content(
            attributes.get(
                "gen_ai.output.messages" if call == "model" else "gen_ai.tool.call.result"
            )
        )
        interactions.append(
            Interaction(
                trace_id=ids.trace(span.trace),
                span_id=stored_id,
                run=run,
                case_id=case.key,
                episode=episode,
                step=step_number.get(episode),
                turn=None,
                ordinal=ordinal,
                experiment=None,
                experiment_run=None,
                loop=None,
                department=department_of(agent, head_of.get(episode)) if agent else None,
                process=process,
                agent=agent,
                kind="tool_call" if call == "tool" else "message",
                speaker="tool" if call == "tool" else "agent",
                tool=tool,
                failed=failed,
                at=moment(span.start),
                content=(
                    call_content(
                        tool or span.name,
                        _arguments(attributes.get("gen_ai.tool.call.arguments")),
                        returned,
                    )
                    if call == "tool"
                    else (returned or "")
                ),
            )
        )

    # Hand-overs: stated where a span says so, else inferred from nesting, then timing.
    stated_to: dict[str, tuple[str, str, int]] = {}
    for span in held:
        target = _str(span.attributes.get("habitat.handover.to"))
        if target is None:
            continue
        source_episode = episode_of(span)
        for episode, agent, started, _, _ in heads:
            if agent == target and started >= span.start and episode not in stated_to:
                stated_to[episode] = (
                    source_episode or root_id,
                    agent_of.get(source_episode or "", "unknown"),
                    span.start,
                )
                break
    stated_count = inferred_count = 0
    for number, (episode, agent, started, _, head) in enumerate(heads):
        if head is None or (number == 0 and episode not in stated_to):
            continue
        if episode in stated_to:
            from_step, from_agent, at = stated_to[episode]
            by, inferred = "stated", False
            stated_count += 1
        else:
            above = (
                agent_above(by_place.get((head.trace, head.parent or ""))) if head.parent else None
            )
            before = heads[number - 1]
            if above is not None:
                key = episode_ids[(above.trace, above.span)]
                from_step, from_agent, at, by = key, agent_of[key], started, "nesting"
            else:
                from_step, from_agent, at, by = (
                    before[0],
                    before[1],
                    min(before[3], started),
                    "timing",
                )
            inferred = True
            inferred_count += 1
        pairs: dict[str, object] = {
            **common,
            "habitat.handover": "agent",
            "habitat.handover.from": from_agent,
            "habitat.handover.to": agent,
            "habitat.handover.from_step": from_step,
            "habitat.handover.to_step": episode,
            "habitat.handover.by": by,
        }
        if inferred:
            pairs["habitat.inferred"] = True
        spans.append(
            SpanRow(
                root_trace,
                ids.own("handover", case.key, from_step, episode),
                root_id,
                "handover",
                min(at, started),
                started,
                moment(min(at, started)),
                run,
                case.key,
                None,
                None,
                "other",
                None,
                None,
                False,
                None,
                None,
                None,
                _otlp(pairs),
                handover=True,
                inferred=inferred,
            )
        )

    case_row = CaseRow(
        run,
        case.key,
        process,
        title,
        moment(opened_ns),
        moment(closed_ns),
        _verdict(on_case, settings.verdict, "right", "wrong"),
    )
    return Loaded(
        run,
        (case_row,),
        tuple(steps),
        tuple(spans),
        tuple(outcomes),
        tuple(interactions),
        Counts(
            handovers_stated=stated_count,
            handovers_inferred=inferred_count,
            orphans=orphans,
            processes_inferred=1 if process_inferred else 0,
        ),
    )


def shape(loaded: Loaded) -> dict[str, Any]:
    """The derived shape (§6): cases, steps per department, spans by kind, how much of the
    model and tool spans has content, evaluations by name and giver, verdicts, hand-overs."""
    steps: dict[str, int] = {}
    for step in loaded.steps:
        steps[step.department] = steps.get(step.department, 0) + 1
    kinds: dict[str, int] = {}
    for span in loaded.spans:
        kind = "handover" if span.handover else span.call
        kinds[kind] = kinds.get(kind, 0) + 1
    models = [s for s in loaded.spans if s.call == "model"]
    tools = [s for s in loaded.spans if s.call == "tool"]

    def has(span: SpanRow, *names: str) -> bool:
        keys = {a["key"] for a in span.attributes}
        return any(n in keys for n in names)

    evaluations: dict[str, int] = {}
    for outcome in loaded.outcomes:
        name = f"{outcome.name} ({outcome.given_by})"
        evaluations[name] = evaluations.get(name, 0) + 1

    def share(found: int, of: int) -> float | None:
        return None if of == 0 else round(found / of, 3)

    return {
        "cases": len(loaded.cases),
        "steps_per_department": dict(sorted(steps.items())),
        "spans_by_kind": dict(sorted(kinds.items())),
        "model_spans_with_tokens": share(
            sum(1 for s in models if s.input_tokens is not None or s.output_tokens is not None),
            len(models),
        ),
        "model_spans_with_messages": share(
            sum(1 for s in models if has(s, *MESSAGES[:2])), len(models)
        ),
        "tool_spans_with_arguments": share(
            sum(1 for s in tools if has(s, "gen_ai.tool.call.arguments")), len(tools)
        ),
        "evaluations": dict(sorted(evaluations.items())),
        "cases_with_verdict": sum(1 for c in loaded.cases if c.outcome is not None),
        "handovers_stated": loaded.counts.handovers_stated,
        "handovers_inferred": loaded.counts.handovers_inferred,
        "orphan_spans": loaded.counts.orphans,
        "unmatched_evaluations": loaded.counts.unmatched,
        "cases_keyed_by_trace": loaded.counts.keyed_by_trace,
    }


def assigned(case_ids: Sequence[str], seed: int, held_out: float = 0.5) -> dict[str, str]:
    """Cases drawn into learning and held out (note 159 §2: in an export the subject is the
    case). The draw ranks the cases by a hash of the seed and the case's id, so the same cases
    and seed give the same partitions, in whatever order they come. A loader passes only the
    cases with no partition yet (note 163 §8): a partition once written is never moved."""
    ranked = sorted(set(case_ids), key=lambda c: _hex(f"{seed}/{c}", 16))
    cut = round(len(ranked) * held_out)
    return {c: ("held_out" if n < cut else "learning") for n, c in enumerate(ranked)}
