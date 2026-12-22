"use client";

// The trace (design note 147 §4): one level into a case. Its sessions, one per step an agent
// did, and in each every turn, unabridged: each model call with what it was sent and what it
// answered, each tool call with its arguments and result. Habitat's own view of its trace
// record, read through control.
import { useEffect, useMemo, useState } from "react";
import { getJson } from "../../replay/http";
import { CANNOT_BE_UNDONE } from "../action";
import {
  type CaseKey,
  caseHref,
  casePath,
  casesHref,
  caseTracePath,
  sessionTracePath,
} from "../address";
import { type CaseDetail, caseNumber } from "../cases";
import {
  type CallView,
  type CaseTrace,
  mergeTrace,
  type Payload,
  type SessionTrace,
  sessionOf,
  shownSessions,
  type TraceSession,
  type TurnView,
  tabsOf,
  traceHeadline,
} from "../trace";
import { type Block, blocksOf, type HopView, TEXT_NOT_RECORDED } from "../voices";
import { grouped, marked, type Outcome, playedWords } from "../words";
import { Frame, Pending } from "./Frame";
import { Figure, OutcomeMark } from "./parts";
import { type FrameData, LIVE_MS, type Read, useJson, within } from "./use-frame";

/** How often a session still playing is asked for what arrived since (B147.27). */
const PLAYING_MS = 1000;

function PayloadBlock({
  title,
  payload,
}: {
  readonly title: string;
  readonly payload: Payload | null;
}) {
  return (
    <section className="wb-payload">
      <h5>{title}</h5>
      {payload === null ? (
        <p className="wb-small">Nothing was recorded.</p>
      ) : payload.kind === "messages" ? (
        <ol>
          {payload.messages.map((message, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the messages are a fixed sequence
            <li key={index}>
              <b>{message.role}</b>
              <pre>{message.text}</pre>
            </li>
          ))}
        </ol>
      ) : (
        <pre>{payload.text}</pre>
      )}
    </section>
  );
}

/** One call: its line, and what it opens to. What it was sent and what it answered are put on
 * the page only once it is opened. */
function CallRow({ call }: { readonly call: CallView }) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className={`wb-call ${call.kind}${call.failed ? " failed" : ""}${call.words?.cannotBeUndone ? " warn" : ""}`}
      id={`call-${call.span}`}
      data-call={call.span}
      data-kind={call.kind}
      data-started={call.startedAt}
      data-failed={call.failed}
      data-customer={call.customer}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        {call.kind === "model" ? (
          <>
            <b>Model call</b>
            <span data-part="role">{call.role}</span>
            {call.model ? <span data-part="model">{call.model}</span> : null}
            <span data-part="tokens">{call.tokens}</span>
          </>
        ) : (
          <>
            <b>{call.words?.what}</b>
            {call.words?.with ? <span data-part="arguments">{call.words.with}</span> : null}
            {call.words?.cannotBeUndone ? <em>{CANNOT_BE_UNDONE}</em> : null}
          </>
        )}
        {call.failed ? <em className="failed">failed</em> : null}
        {call.time ? <span data-part="time">{call.time}</span> : null}
      </summary>
      {open ? (
        <div className="wb-opened">
          <PayloadBlock
            title={call.kind === "model" ? "What it was sent" : "Arguments"}
            payload={call.sent}
          />
          <PayloadBlock
            title={call.kind === "model" ? "What it answered" : "Result"}
            payload={call.answered}
          />
          <p className="wb-small" data-part="ended">
            {call.ended}
          </p>
        </div>
      ) : null}
    </details>
  );
}

function Turn({ turn }: { readonly turn: TurnView }) {
  const body = (
    <>
      {turn.attempts.length > 0 ? (
        <details className="wb-attempts" data-testid="attempts">
          <summary>
            {turn.attempts.length} failed {turn.attempts.length === 1 ? "attempt" : "attempts"}{" "}
            before it
          </summary>
          {turn.attempts.map((call) => (
            <CallRow key={call.span} call={call} />
          ))}
        </details>
      ) : null}
      {turn.calls.map((call) => (
        <CallRow key={call.span} call={call} />
      ))}
    </>
  );
  // The simulated customer's model calls are in the session, marked as the customer's and
  // folded by default.
  if (turn.folded) {
    return (
      <li data-turn={turn.turn} data-speaker={turn.speaker}>
        <details className="wb-turn customer">
          <summary>
            <span className="n">{turn.turn}</span>
            {turn.who}
            <span className="wb-small">
              {turn.calls.length === 1 ? "1 model call" : `${turn.calls.length} model calls`},
              folded
            </span>
          </summary>
          {body}
        </details>
      </li>
    );
  }
  return (
    <li data-turn={turn.turn} data-speaker={turn.speaker}>
      <div className={`wb-turn${turn.failed ? " failed" : ""}`}>
        <h4>
          <span className="n">{turn.turn}</span>
          {turn.who}
          {turn.failed ? <em className="failed">not answered</em> : null}
        </h4>
        {body}
      </div>
    </li>
  );
}

/** Opens the folded list of recorded calls at a call, so a line shows the call it came from. */
function openCall(span: string): void {
  const row = document.getElementById(`call-${span}`);
  if (!(row instanceof HTMLDetailsElement)) return;
  for (let at: HTMLElement | null = row; at; at = at.parentElement)
    if (at instanceof HTMLDetailsElement) at.open = true;
  row.scrollIntoView({ block: "center" });
}

function Recorded({ spans }: { readonly spans: readonly string[] }) {
  const first = spans[0];
  if (first === undefined) return null;
  return (
    <button type="button" className="wb-recorded-link" onClick={() => openCall(first)}>
      {spans.length === 1 ? "The call as recorded" : `The ${spans.length} calls as recorded`}
    </button>
  );
}

function Hop({ hop }: { readonly hop: HopView }) {
  const opens = hop.voice === "tool";
  const line = (
    <>
      <span className="hn" aria-hidden={hop.n === null}>
        {hop.n ?? (hop.kind === "unread" ? "⋯" : "·")}
      </span>
      <span className="hl">
        <b>{hop.what}</b>
        {hop.detail ? <span className="hd"> {hop.detail}</span> : null}
        {hop.result ? (
          <span className={hop.failed ? "hf" : "hr"}>
            {" "}
            {hop.failed ? "✕ " : ""}
            {hop.result}
          </span>
        ) : null}
        {hop.meta ? <span className="wb-small"> · {hop.meta}</span> : null}
      </span>
    </>
  );
  return (
    <li
      className={`wb-hop ${hop.voice}${hop.kind ? ` ${hop.kind}` : ""}${hop.failed ? " failed" : ""}`}
      data-voice={hop.voice}
      data-kind={hop.kind ?? undefined}
      data-failed={hop.failed}
    >
      {opens ? (
        <details open={hop.failed}>
          <summary>{line}</summary>
          <div className="wb-hop-open">
            {hop.arguments.length > 0 ? (
              <dl>
                {hop.arguments.map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
            <pre>{hop.full ?? "Nothing was recorded."}</pre>
            <Recorded spans={hop.spans} />
          </div>
        </details>
      ) : (
        <div className="wb-hop-line">
          {line}
          {hop.kind === "unread" ? <Recorded spans={hop.spans} /> : null}
        </div>
      )}
    </li>
  );
}

function Said({ block, data }: { readonly block: Block; readonly data: FrameData }) {
  switch (block.block) {
    case "customer":
      return (
        <li className={`wb-v customer${block.note ? " note" : ""}`} data-voice="customer">
          <span className="vl">{block.label}</span>
          <p>{block.text}</p>
          <Recorded spans={block.spans} />
        </li>
      );
    case "agent":
      return (
        <li className="wb-v agent" data-voice="agent">
          <span className="vl">
            <Figure id={block.agent} environment={data.environment} atlas={data.atlas} scale={1} />
            {block.label}
          </span>
          <p>{block.text}</p>
          {block.reasoning ? (
            <p className="wb-v-reason" data-voice="reasoning">
              <b>Reasoning</b> {block.reasoning}
              <span className="wb-small"> · {TEXT_NOT_RECORDED}</span>
            </p>
          ) : null}
          <Recorded spans={block.spans} />
        </li>
      );
    case "sorted":
      return (
        <li className="wb-v sorted" data-voice="reasoning" data-kind="sorted">
          <b>{block.text}</b>
          {block.meta ? <span className="wb-small"> · {block.meta}</span> : null}
        </li>
      );
    case "chain":
      return (
        <li className="wb-v chain" data-voice="chain">
          <span className="vl">{block.head}</span>
          <ol>
            {block.hops.map((hop, index) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the hops are a fixed sequence
              <Hop key={index} hop={hop} />
            ))}
          </ol>
        </li>
      );
    case "handover":
      return (
        <li className="wb-v handover" data-voice="handover">
          <span>{block.text}</span>
          {block.note ? <p>{block.note}</p> : null}
        </li>
      );
    case "end":
      return (
        <li className="wb-v end" data-voice="end">
          <span>{block.text}</span>
        </li>
      );
  }
}

/** One session's trace: read once, and while it still plays asked again for what arrived. */
function useSessionTrace(run: string, episode: string): Read<SessionTrace> {
  const first = useJson<SessionTrace>(sessionTracePath(run, episode)).read;
  const [grown, setGrown] = useState<{
    readonly episode: string;
    readonly trace: SessionTrace;
  } | null>(null);
  const loaded = first.status === "ready" ? first.value : null;
  const trace = grown?.episode === episode ? grown.trace : loaded;
  const playing = trace?.playing === true;
  const after = trace?.next_after ?? null;
  useEffect(() => {
    if (!playing || trace === null) return;
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      const more = await getJson<SessionTrace>(sessionTracePath(run, episode, after), abort.signal);
      if (abort.signal.aborted || !more.ok) return;
      setGrown({ episode, trace: mergeTrace(trace, more.value) });
    }, PLAYING_MS);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [playing, trace, after, run, episode]);
  if (first.status !== "ready" || trace === null) return first;
  return { status: "ready", value: trace };
}

function Session({
  run,
  session,
  outcome,
  data,
}: {
  readonly run: string;
  readonly session: TraceSession;
  readonly outcome: Outcome | null;
  readonly data: FrameData;
}) {
  const episode = session.episode ?? "";
  const read = useSessionTrace(run, episode);
  const view = useMemo(
    () => (read.status === "ready" ? sessionOf(read.value, session, outcome, data.names) : null),
    [read, session, outcome, data.names],
  );
  const blocks = useMemo(
    () =>
      read.status === "ready"
        ? blocksOf(read.value.lines ?? [], data.names, session.agent ?? null)
        : [],
    [read, data.names, session.agent],
  );
  if (view === null) return <Pending read={read} what="the session" />;
  return (
    <section
      className="wb-session"
      data-testid="session"
      data-step={view.step}
      data-playing={view.playing}
      data-calls={view.calls}
    >
      <header>
        <Figure id={view.agent} environment={data.environment} atlas={data.atlas} scale={2} />
        <div>
          <h2>{view.heading}</h2>
          <p>
            {view.ended ? (
              <>
                <OutcomeMark outcome={view.ended} label /> ·{" "}
              </>
            ) : null}
            {view.playing ? "still playing · " : null}
            {view.time ? `${view.time} · ` : null}
            {view.calls === 1 ? "1 call" : `${view.calls} calls`}
          </p>
        </div>
      </header>

      {view.note ? (
        <p className="wb-note" data-testid="no-calls">
          {view.note}
        </p>
      ) : null}

      {view.totals.length > 0 ? (
        <table className="wb-totals" data-testid="totals">
          <thead>
            <tr>
              <th>Role</th>
              <th>Calls</th>
              <th>Tokens in</th>
              <th>Of them cached</th>
              <th>Tokens out</th>
              <th>Of them reasoning</th>
              <th>Time</th>
            </tr>
          </thead>
          <tbody>
            {view.totals.map((total) => (
              <tr
                key={total.role}
                data-role={total.role}
                data-calls={total.calls}
                data-input={total.input}
                data-cached={total.cached}
                data-output={total.output}
                data-reasoning={total.reasoning}
              >
                <td>{total.role}</td>
                <td>{total.calls}</td>
                <td>{grouped(total.input)}</td>
                <td>{grouped(total.cached)}</td>
                <td>{grouped(total.output)}</td>
                <td>{grouped(total.reasoning)}</td>
                <td>{total.time}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {blocks.length > 0 ? (
        <ol className="wb-voices" data-testid="lines">
          {blocks.map((block, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the blocks are a fixed sequence
            <Said key={index} block={block} data={data} />
          ))}
        </ol>
      ) : view.conversation.length > 0 ? (
        <ol className="wb-said" data-testid="conversation">
          {view.conversation.map((line, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the lines are a fixed sequence
            <li key={index} className="wb-msg in">
              <b>{line.speaker}</b>
              {line.text}
            </li>
          ))}
        </ol>
      ) : null}

      {view.turns.length > 0 ? (
        <details className="wb-recorded" data-testid="recorded">
          <summary>Every call as recorded, turn by turn ({view.calls})</summary>
          <ol className="wb-turns" data-testid="turns">
            {view.turns.map((turn) => (
              <Turn key={turn.turn} turn={turn} />
            ))}
          </ol>
        </details>
      ) : null}
    </section>
  );
}

function Trace({ data }: { readonly data: FrameData }) {
  const { query, names, live } = data;
  const key: CaseKey | null = useMemo(
    () => (query.case ? { run: query.run, case: query.case } : null),
    [query.run, query.case],
  );
  const trace = useJson<CaseTrace>(key ? caseTracePath(key) : null, live ? LIVE_MS : null).read;
  const detail = useJson<CaseDetail>(key ? casePath(key) : null).read;

  if (key === null)
    return (
      <header className="wb-lead" data-ready>
        <div>
          <h1 data-testid="headline">A trace is of one {names.vocabulary.case}.</h1>
          <p>
            Pick one in <a href={casesHref({}, query.experiment)}>Cases</a> and open its trace.
          </p>
        </div>
      </header>
    );
  // Control knows nothing of a case it does not hold, a sealed one among them: there is none.
  if (trace.status === "failed" && trace.missing)
    return (
      <header className="wb-lead" data-ready>
        <div>
          <h1 data-testid="headline">There is no trace of this {names.vocabulary.case}.</h1>
          <p>
            Control holds no such {names.vocabulary.case}. Back to{" "}
            <a href={casesHref({}, query.experiment)}>Cases</a>.
          </p>
        </div>
      </header>
    );
  if (trace.status !== "ready") return <Pending read={trace} what="the trace" />;

  const found = trace.value;
  const row = detail.status === "ready" ? detail.value.row : null;
  const number = row ? caseNumber(row, names) : `This ${names.vocabulary.case}`;
  const played = row ? playedWords(row.loop, row.played_as) : null;
  const outcomes = new Map(
    (detail.status === "ready" ? detail.value.steps : []).map((step) => [step.step, step.outcome]),
  );
  const tabs = tabsOf(found, query.step, names, query.experiment);
  const sessions = shownSessions(found, query.step);
  const caseKey = { run: found.run, case: found.case };
  return (
    <div className="wb-stack wb-trace" data-ready>
      <header className="wb-crumb">
        <p className="wb-small">
          <a href={casesHref({}, query.experiment)}>Cases</a> /{" "}
          <a href={caseHref(caseKey, query.experiment)}>{number}</a> / Trace
        </p>
        <div className="wb-th">
          <h1 data-testid="headline">{traceHeadline(found, number)}</h1>
          <p>
            {row ? <span>{row.title}</span> : null}
            {played ? <span> · {played}</span> : null}
            {row ? (
              <>
                {" "}
                · <OutcomeMark outcome={marked(row.outcome)} label />
              </>
            ) : null}
          </p>
        </div>
        <ol
          className="wb-tabs"
          data-testid="tabs"
          style={{ gridTemplateColumns: `repeat(${tabs.length}, minmax(0, 1fr))` }}
        >
          {tabs.map((tab) => {
            const inner = (
              <>
                {tab.step === null ? null : (
                  <Figure
                    id={tab.agent}
                    environment={data.environment}
                    atlas={tab.person ? null : data.atlas}
                    scale={2}
                  />
                )}
                <span>
                  <b>{tab.name}</b>
                  <span>{tab.sub}</span>
                </span>
              </>
            );
            return (
              <li
                key={tab.step ?? "whole"}
                className={`${tab.picked ? "on" : ""}${tab.pickable ? "" : " off"}`}
                data-tab={tab.step ?? "whole"}
                data-calls={tab.calls}
              >
                {tab.pickable ? (
                  <a {...within(tab.href)} aria-current={tab.picked ? "true" : undefined}>
                    {inner}
                  </a>
                ) : (
                  <span className="wb-tab-off">{inner}</span>
                )}
              </li>
            );
          })}
        </ol>
      </header>

      {sessions.length === 0 ? (
        <p className="wb-note">No agent's session is recorded for this step.</p>
      ) : null}
      {sessions.map((session) => (
        <Session
          key={session.episode}
          run={found.run}
          session={session}
          outcome={outcomes.get(session.step) ?? null}
          data={data}
        />
      ))}
    </div>
  );
}

export function TracePage() {
  return <Frame current="cases">{(data) => <Trace data={data} />}</Frame>;
}
