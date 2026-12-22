"use client";

// Decisions (design note 147 §6): what waits for a person. The headline counts it; one amber
// card per open request, with its actions on a live control; what was decided before; where
// a person is needed. Answering is the map's (B146.17): the same endpoint, the same token
// asked for once per session.
import { useMemo, useState } from "react";
import type { RequestsView } from "../../domain/types";
import {
  ADAPTERS_PATH,
  type AdapterDecision,
  type AdaptersView,
  postAdapterDecision,
} from "../../replay/adapters";
import { TOKEN_KEY } from "../../replay/decisions";
import { postMapAnswer, REQUESTS_PATH } from "../../replay/requests";
import { type AdapterCard as AdapterCardData, adapterCardsOf } from "../adapters";
import { requestsPath, verificationPath } from "../address";
import {
  answerOf,
  type DecisionCard,
  decisionsOf,
  neededOf,
  type VerificationChange,
} from "../decisions";
import { isFinal } from "../loops";
import { type LoopDecision, loopDecisionsOf, rowOf, runOf } from "../per-loop";
import { Frame, Pending } from "./Frame";
import { Figure, LoopNav, MarksLine } from "./parts";
import { type FrameData, LIVE_MS, useJson, within } from "./use-frame";

function storedToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function Card({
  card,
  data,
  blocked,
  onAnswer,
}: {
  readonly card: DecisionCard;
  readonly data: FrameData;
  readonly blocked: boolean;
  readonly onAnswer: (approve: boolean) => void;
}) {
  return (
    <article data-testid="request" data-request={card.seq} data-kind={card.kind}>
      <div className="wb-qh">
        {card.agent ? (
          <Figure id={card.agent} environment={data.environment} atlas={data.atlas} scale={2} />
        ) : null}
        <div>
          <h2>{card.question}</h2>
          <p>{card.who}</p>
        </div>
      </div>
      <p>{card.reason}</p>
      {card.rows.length > 0 ? (
        <div className="wb-rows">
          {card.rows.map((row) => (
            <MarksLine key={row.label} row={row} experiment={data.query.experiment} />
          ))}
        </div>
      ) : null}
      {card.labels || card.link ? (
        <div className="wb-acts">
          {card.labels ? (
            <>
              <button
                type="button"
                className="wb-btn primary"
                disabled={blocked}
                onClick={() => onAnswer(true)}
              >
                {card.labels[0]}
              </button>
              <button
                type="button"
                className="wb-btn"
                disabled={blocked}
                onClick={() => onAnswer(false)}
              >
                {card.labels[1]}
              </button>
            </>
          ) : null}
          {card.link ? <a href={card.link.href}>{card.link.words}</a> : null}
        </div>
      ) : null}
    </article>
  );
}

/** An adapter version proposed for this environment (note 163 §8): its report's blocking
 * checks, the fields it leaves unread and the load's shape, then a reason and the decision. */
function AdapterCard({
  card,
  blocked,
  onDecide,
}: {
  readonly card: AdapterCardData;
  readonly blocked: boolean;
  readonly onDecide: (decision: AdapterDecision, reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <article data-testid="adapter" data-digest={card.digest} data-passed={card.passed}>
      <div className="wb-qh">
        <div>
          <h2>{card.title}</h2>
          <p>{card.who}</p>
        </div>
      </div>
      <ul className="wb-small">
        {card.checks.map((check) => (
          <li key={check.name} data-check={check.name} data-passed={check.passed}>
            {check.passed ? "Passed" : "Failed"}: {check.name}
            {check.problems.length > 0 ? ` (${check.problems.join("; ")})` : ""}
          </li>
        ))}
      </ul>
      <p className="wb-small">
        {card.unread.length === 0
          ? "Every field of the source is read."
          : `Left unread: ${card.unread.join(", ")}.`}
      </p>
      {card.shape.length > 0 ? <p className="wb-small">{card.shape.join(". ")}.</p> : null}
      <label className="wb-token">
        <span>Your reason</span>
        <input value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
      <div className="wb-acts">
        <button
          type="button"
          className="wb-btn primary"
          disabled={blocked || reason.trim() === ""}
          onClick={() => onDecide("approve", reason)}
        >
          Approve
        </button>
        <button
          type="button"
          className="wb-btn"
          disabled={blocked || reason.trim() === ""}
          onClick={() => onDecide("refuse", reason)}
        >
          Refuse
        </button>
      </div>
    </article>
  );
}

/** Adapter versions at the desk, where control lists them (a record on the environment's
 * database); nothing where it does not. */
function Adapters({
  live,
  token,
  setToken,
  asked,
}: {
  readonly live: boolean;
  readonly token: string;
  readonly setToken: (token: string) => void;
  readonly asked: boolean;
}) {
  const adapters = useJson<AdaptersView>(live ? ADAPTERS_PATH : null);
  const [state, setState] = useState<"idle" | "sending" | { readonly failed: string }>("idle");
  const read = adapters.read;
  const view = useMemo(() => (read.status === "ready" ? adapterCardsOf(read.value) : null), [read]);
  if (view === null || view.cards.length + view.decided.length === 0) return null;
  const used = token.trim() || storedToken();
  const decide = async (digest: string, decision: AdapterDecision, reason: string) => {
    if (!used) return;
    setState("sending");
    const posted = await postAdapterDecision(digest, decision, reason, used);
    if (!posted.ok) {
      setState({ failed: posted.message });
      return;
    }
    try {
      window.sessionStorage.setItem(TOKEN_KEY, used);
    } catch {
      // The decision went through; the token is asked for again next time.
    }
    setState("idle");
    adapters.reload();
  };
  return (
    <section className="wb-queue" data-testid="adapters">
      {!used && !asked ? (
        <label className="wb-token">
          <span>Your decisions token, asked once per session</span>
          <input
            type="password"
            autoComplete="off"
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </label>
      ) : null}
      {typeof state === "object" ? (
        <p className="wb-failed" role="alert">
          That did not go through: {state.failed}. Check the token and try again.
        </p>
      ) : null}
      {view.cards.map((card) => (
        <AdapterCard
          key={card.digest}
          card={card}
          blocked={state === "sending" || !used}
          onDecide={(decision, reason) => decide(card.digest, decision, reason)}
        />
      ))}
      {view.decided.length > 0 ? (
        <table className="wb-points" data-testid="adapters-decided">
          <tbody>
            {view.decided.map((row) => (
              <tr key={row.digest}>
                <td>{row.what}</td>
                <td>{row.state}</td>
                <td>{row.who}</td>
                <td>{row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </section>
  );
}

/** One learning loop's decision (note 153 §5): its verdict and who decided, what it adopted,
 * the reason; with `gates`, each step's change and whether it was adopted. */
function LoopDecided({
  decision,
  gates,
}: {
  readonly decision: LoopDecision;
  readonly gates: boolean;
}) {
  return (
    <li data-loop={decision.loop} data-adopted={decision.adopted}>
      <h3>{decision.label}</h3>
      <p>
        <em className={`wb-chip${decision.adopted ? " adopted" : ""}`}>{decision.chip}</em>{" "}
        {decision.changes.join(" ")}
      </p>
      {decision.reason ? <p className="wb-small">{decision.reason}</p> : null}
      {decision.card ? (
        <div className="wb-cardlines" data-testid="card-lines">
          {decision.card.lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
          <a className="wb-more" {...within(decision.card.href)}>
            Open its card
          </a>
        </div>
      ) : null}
      {gates && decision.gates.length > 0 ? (
        <ol className="wb-gates" data-testid="gates">
          {decision.gates.map((gate, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: one gate per step, in order
            <li key={index} data-adopted={gate.adopted}>
              <span>{gate.sentence}</span>
              <em className={`wb-chip${gate.adopted ? " adopted" : ""}`}>
                {gate.adopted ? "Adopted" : "Not adopted"}
              </em>
            </li>
          ))}
        </ol>
      ) : null}
    </li>
  );
}

function optionLabel(data: FrameData): string {
  return data.loops.find((o) => o.pick === data.query.loop)?.label ?? "This run";
}

function Decisions({ data }: { readonly data: FrameData }) {
  const { names, live, experiment, experimentId, query } = data;
  // A loop selected reads its own run's requests (note 153 §5): history, answered nowhere.
  const loopRun = query.loop === null ? null : runOf(experiment, query.loop);
  const requests = useJson<RequestsView>(
    loopRun === null ? REQUESTS_PATH : requestsPath(loopRun),
    live && loopRun === null ? LIVE_MS : null,
  );
  const decisions = useMemo(
    () => (experiment ? loopDecisionsOf(experiment, names) : []),
    [experiment, names],
  );
  const picked = rowOf(experiment, query.loop);
  const shownDecisions =
    query.loop === null
      ? decisions
      : picked && !isFinal(picked)
        ? decisions.filter((d) => d.loop === picked.loop)
        : [];
  const verification = useJson<VerificationChange>(
    experimentId ? verificationPath(experimentId) : null,
  ).read;
  const [token, setToken] = useState("");
  const [state, setState] = useState<"idle" | "sending" | { readonly failed: string }>("idle");

  const read = requests.read;
  const view = useMemo(
    () =>
      read.status === "ready"
        ? decisionsOf(read.value, { live, experiment, experimentId: query.experiment }, names)
        : null,
    [read, live, experiment, query.experiment, names],
  );
  const needed = useMemo(
    () => neededOf(verification.status === "ready" ? verification.value : null, names),
    [verification, names],
  );
  if (read.status !== "ready" || view === null) return <Pending read={read} what="what waits" />;

  // A loop's home (note 153 §5): its decision and each step's gate first, then its run's
  // requests to a person, as history.
  if (query.loop !== null) {
    const decision = shownDecisions[0] ?? null;
    const refused = decision ? decision.gates.filter((g) => !g.adopted).length : 0;
    const taken = decision ? decision.gates.filter((g) => g.adopted).length : 0;
    const label = optionLabel(data);
    return (
      <div className="wb-stack" data-ready data-testid="decisions-loop">
        <header className="wb-lead">
          <div>
            <h1 data-testid="headline">
              {decision
                ? `${decision.label} adopted ${taken} ${taken === 1 ? "change" : "changes"} and refused ${refused}.`
                : `${label}: no learning loop decided here.`}
            </h1>
            {decision?.reason ? <p>{decision.reason}</p> : null}
          </div>
        </header>
        {decision ? (
          <section data-testid="loop-decisions" className="wb-loopdecisions">
            <h2>Each step's gate</h2>
            <ol>
              <LoopDecided decision={decision} gates={true} />
            </ol>
          </section>
        ) : null}
        <section data-testid="loop-requests" className="wb-loopdecisions">
          <h2>Requests to {names.person} in this run</h2>
          {view.cards.length + view.decided.length === 0 ? (
            <p className="wb-note">None.</p>
          ) : (
            <table className="wb-points">
              <tbody>
                {view.cards.map((card) => (
                  <tr key={card.seq} data-request={card.seq}>
                    <td>{card.question}</td>
                    <td>{card.who}</td>
                    <td>not answered</td>
                  </tr>
                ))}
                {view.decided.map((row) => (
                  <tr key={row.seq} data-request={row.seq}>
                    <td>{row.what}</td>
                    <td>{row.when}</td>
                    <td>{row.decision}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    );
  }

  const answerable = view.run !== null && view.cards.some((card) => card.labels !== null);
  const needsToken = answerable && storedToken() === null;
  const blocked = state === "sending" || (needsToken && token.trim() === "");
  const answer = async (card: DecisionCard, approve: boolean) => {
    const row = read.value.requests.find((r) => r.seq === card.seq);
    const sent = row ? answerOf(row, approve) : null;
    const used = needsToken ? token.trim() : storedToken();
    if (!sent || !used || view.run === null) return;
    setState("sending");
    const posted = await postMapAnswer(view.run, card.seq, sent, used);
    if (!posted.ok) {
      setState({ failed: posted.message });
      return;
    }
    try {
      window.sessionStorage.setItem(TOKEN_KEY, used);
    } catch {
      // The answer went through; the token is asked for again next time.
    }
    setState("idle");
    requests.reload();
  };

  return (
    <div className="wb-stack" data-ready>
      <header className="wb-lead">
        <div>
          <h1 data-testid="headline">{view.headline}</h1>
          {view.note ? <p data-testid="no-answers">{view.note}</p> : null}
        </div>
      </header>

      {needsToken ? (
        <label className="wb-token">
          <span>Your decisions token, asked once per session</span>
          <input
            type="password"
            autoComplete="off"
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </label>
      ) : null}
      {typeof state === "object" ? (
        <p className="wb-failed" role="alert">
          That did not go through: {state.failed}. Check the token and try again.
        </p>
      ) : null}

      <Adapters live={live} token={token} setToken={setToken} asked={needsToken} />

      {view.cards.length > 0 ? (
        <section className="wb-queue" data-testid="queue">
          {view.cards.map((card) => (
            <Card
              key={card.seq}
              card={card}
              data={data}
              blocked={blocked}
              onAnswer={(approve) => answer(card, approve)}
            />
          ))}
        </section>
      ) : null}

      {shownDecisions.length > 0 ? (
        <section data-testid="loop-decisions" className="wb-loopdecisions">
          <h2>
            {query.loop === null
              ? "Decided in the learning loops"
              : `Decided in ${shownDecisions[0]?.label.toLowerCase() ?? "this loop"}`}
          </h2>
          <ol>
            {shownDecisions.map((decision) => (
              <LoopDecided key={decision.loop} decision={decision} gates={query.loop !== null} />
            ))}
          </ol>
        </section>
      ) : null}

      <div className="wb-cols wide">
        <section data-testid="decided">
          <h2>Decided before</h2>
          {view.decided.length === 0 ? (
            <p className="wb-note">Nothing has been decided yet.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>What</th>
                  <th>Who</th>
                  <th>Decision</th>
                </tr>
              </thead>
              <tbody>
                {view.decided.map((row) => (
                  <tr key={row.seq} data-request={row.seq}>
                    <td className="when">{row.when}</td>
                    <td>{row.what}</td>
                    <td>{row.who}</td>
                    <td>{row.decision}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
        {needed.length > 0 ? (
          <section data-testid="needed">
            <h2>Where a person is needed</h2>
            <table>
              <thead>
                <tr>
                  <th>Kind of step</th>
                  <th>Checked at the baseline condition by</th>
                  <th>Checked now by</th>
                </tr>
              </thead>
              <tbody>
                {needed.map((row, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: the rows come in the map's order
                  <tr key={index} className={row.changed ? "chg" : ""} data-changed={row.changed}>
                    <td>
                      {row.kind}
                      <span className="wb-small"> · {row.department}</span>
                    </td>
                    <td>{row.baseline}</td>
                    <td>
                      {row.now}
                      {row.changed ? <em className="wb-chip new">Changed</em> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="wb-small">
              From the cases so far: the cheapest check that would have caught each kind's failures.
            </p>
          </section>
        ) : null}
      </div>
    </div>
  );
}

export function DecisionsPage() {
  return (
    <Frame current="decisions">
      {(data) => (
        <>
          {/* Outside the page's loading, so the keys work while a loop's requests load. */}
          <LoopNav options={data.loops} value={data.query.loop} />
          <Decisions data={data} />
        </>
      )}
    </Frame>
  );
}
