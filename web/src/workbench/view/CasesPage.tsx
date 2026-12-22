"use client";

// Cases (design note 147 §3): left, every finished case and every case handed to a person,
// newest first, with four filters; right, the picked case: one sentence, its path through the
// process, what the agent did at the step that decided the outcome, why, and the other way.
import { useEffect, useMemo, useState } from "react";
import { FileIcon } from "../../map/view/Parts";
import { getJson } from "../../replay/http";
import { CANNOT_BE_UNDONE } from "../action";
import { type CaseKey, casePath, casesPath, type ListScope } from "../address";
import {
  type CaseDetail,
  type CaseListRow,
  type CasesPage as CasesPageData,
  type CaseView,
  caseDetailOf,
  caseListOf,
  type SaidLine,
} from "../cases";
import { pathLayoutOf } from "../loop-card";
import { casesHomeOf, pointsOf, rowOf, runOf } from "../per-loop";
import { loopName } from "../words";
import { Frame, Pending } from "./Frame";
import { LoopCard } from "./LoopCard";
import { Figure, LoopNav, MarksLine, OutcomeMark } from "./parts";
import { type FrameData, LIVE_MS, useJson, within } from "./use-frame";

/** The lines of what an agent did, in order: a message as it was said, an action in plain
 * words. Used by a case and by the other way of the same case. */
export function SaidLines({ lines }: { readonly lines: readonly SaidLine[] }) {
  return (
    <ol className="wb-said">
      {lines.map((line, index) =>
        line.kind === "action" ? (
          <li
            // biome-ignore lint/suspicious/noArrayIndexKey: the lines are a fixed sequence
            key={index}
            className={`wb-act${line.words.cannotBeUndone ? " warn" : ""}`}
            data-line="action"
            data-named={line.words.named}
          >
            <b>{line.words.what}</b>
            {line.words.with ? <span>: {line.words.with}</span> : null}
            {line.words.cannotBeUndone ? <em>{CANNOT_BE_UNDONE}</em> : null}
            {line.words.failed ? <em className="failed">failed</em> : null}
          </li>
        ) : (
          <li
            // biome-ignore lint/suspicious/noArrayIndexKey: the lines are a fixed sequence
            key={index}
            className={`wb-msg ${line.kind === "received" ? "in" : "out"}`}
            data-line={line.kind}
          >
            <b>{line.label}</b>
            {line.text}
          </li>
        ),
      )}
    </ol>
  );
}

function Picked({ view, data }: { readonly view: CaseView; readonly data: FrameData }) {
  const path = useMemo(() => pathLayoutOf(view.path), [view.path]);
  return (
    <section className="wb-case" data-testid="case" data-case={view.key.case}>
      <header className="wb-case-head">
        <span className="wb-file big">
          <FileIcon />
        </span>
        <div>
          <h1 data-testid="headline">{view.headline}</h1>
          <p>
            <span data-testid="case-title">{view.title}</span>
            {view.played ? <span data-testid="played"> · {view.played}</span> : null} ·{" "}
            <OutcomeMark outcome={view.outcome} label /> ·{" "}
            <a href={view.traceHref}>Open the trace</a> · <a href={view.mapHref}>Show on the map</a>
          </p>
        </div>
      </header>

      {/* B168.20: the path says what a tile is; tiles wrap at a readable width, and a long
          path is a list, one row a step. */}
      <h3 className="wb-pathhead" data-testid="path-heading">
        {path.heading}
      </h3>
      <ol className={`wb-path${path.list ? " list" : ""}`} data-testid="path">
        {path.steps.map((step) => (
          <li
            key={step.step}
            className={step.decided ? "bad" : ""}
            data-step={step.step}
            data-decided={step.decided}
          >
            <span className="wb-stepno">{step.label}</span>
            <Figure
              id={step.agent}
              environment={data.environment}
              atlas={step.person ? null : data.atlas}
              scale={2}
            />
            <div>
              <b>{step.who}</b>
              <span>{step.department}</span>
              <p>{step.did}</p>
            </div>
            {step.outcome ? <OutcomeMark outcome={step.outcome} /> : null}
          </li>
        ))}
      </ol>

      {view.did || view.why || view.otherWay ? (
        <div className="wb-cols">
          <div>
            {view.did ? (
              <>
                <h3>
                  {view.did.heading}{" "}
                  <a className="wb-more" href={view.did.traceHref}>
                    {view.did.traceWords}
                  </a>
                </h3>
                <SaidLines lines={view.did.lines} />
              </>
            ) : null}
          </div>
          <div>
            {view.why ? (
              <section className="wb-why" data-testid="why">
                <h3>{view.why.heading}</h3>
                <p>{view.why.text}</p>
              </section>
            ) : null}
            {view.otherWay ? (
              <section data-testid="other-way">
                <h3>
                  {view.otherWay.heading}{" "}
                  <a className="wb-more" href={view.otherWay.href}>
                    Open it
                  </a>
                </h3>
                <p className="wb-other-out">
                  <OutcomeMark outcome={view.otherWay.outcome} label />
                </p>
                <SaidLines lines={view.otherWay.lines} />
              </section>
            ) : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}

/** Which cases the list holds, in words; none for every case of the experiment. */
function scopeWords(data: FrameData): string | null {
  const { query, experiment, names } = data;
  const scope = query.scope ?? runOf(experiment, query.loop);
  const loop = experiment?.loops.find((row) => row.run === scope);
  const of = scope
    ? loop
      ? loopName(loop.loop)
      : experiment?.baseline?.run === scope
        ? "The baseline condition"
        : "One run"
    : null;
  const whose = query.agent ? `${names.agent(query.agent)}'s steps` : null;
  return [of, whose].filter((part) => part !== null).join(", ") || null;
}

/** Cases for the loop selected (note 153 §2): with none, each run of the processes as a row
 * of marks with its counts; with one, its headline, the screen's evidence, before and after,
 * and what it fixed and broke. */
function LoopCases({ data }: { readonly data: FrameData }) {
  const { experiment, query, names } = data;
  const home = useMemo(
    () => (experiment ? casesHomeOf(experiment, query.loop, names) : null),
    [experiment, query.loop, names],
  );
  const points = useMemo(
    () => (experiment && query.loop === null ? pointsOf(experiment, names) : []),
    [experiment, query.loop, names],
  );
  if (experiment === null) return null;
  // B168.21: a loop with a card shows it first, open, above the case-by-case evidence.
  const card = rowOf(experiment, query.loop)?.card ?? null;
  if (home === null)
    return points.length > 0 ? (
      <section className="wb-loophome" data-testid="loop-overview">
        <h2>Each run of the processes</h2>
        <table className="wb-points">
          <thead>
            <tr>
              <th>When</th>
              <th>{capital(names.vocabulary.cases)}</th>
              <th>Right</th>
              <th>Wrong</th>
              <th>Not verified</th>
              <th>To a person</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.label} data-point={point.label}>
                <td>{point.label}</td>
                <td>
                  <MarksLine row={{ ...point.row, label: "" }} experiment={query.experiment} />
                </td>
                <td data-count="right">{point.counts.right}</td>
                <td data-count="wrong">{point.counts.wrong}</td>
                <td data-count="not_verified">{point.counts.notVerified}</td>
                <td data-count="to_person">{point.counts.toPerson}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    ) : null;
  return (
    <section className="wb-loophome" data-testid="loop-home">
      {card ? (
        <>
          <LoopCard card={card} />
          <h2 className="wb-evidencehead">The case-by-case evidence</h2>
        </>
      ) : (
        <h1 className="wb-loophead" data-testid="loop-headline">
          {home.headline}
        </h1>
      )}
      {home.evidence ? <p className="wb-evidence">{home.evidence}</p> : null}
      {home.rows.length > 0 ? (
        <div className="wb-rows">
          {home.rowsNote ? <p className="wb-note">{capital(home.rowsNote)}.</p> : null}
          {home.rows.map((row) => (
            <MarksLine key={row.label} row={row} experiment={query.experiment} />
          ))}
        </div>
      ) : null}
      {home.paired ? (
        <div className="wb-paired">
          <div data-testid="fixed">
            <h2>Fixed: {home.paired.fixed.length}</h2>
            {home.paired.fixed.length > 0 ? (
              <ul>
                {home.paired.fixed.map((words, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: one line per pair, in order
                  <li key={index}>{words}: wrong before, right after.</li>
                ))}
              </ul>
            ) : (
              <p className="wb-note">No {names.vocabulary.case} went from wrong to right.</p>
            )}
          </div>
          <div data-testid="broke">
            <h2>Broke: {home.paired.broke.length}</h2>
            {home.paired.broke.length > 0 ? (
              <ul>
                {home.paired.broke.map((words, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: one line per pair, in order
                  <li key={index}>{words}: right before, wrong after.</li>
                ))}
              </ul>
            ) : (
              <p className="wb-note">No {names.vocabulary.case} went from right to wrong.</p>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Cases({ data }: { readonly data: FrameData }) {
  const { query, experimentId, names, live } = data;
  // A loop selected limits the list to its run (note 153 §2); `in=` still names one.
  const scope = query.scope ?? runOf(data.experiment, query.loop);
  const list: ListScope = useMemo(
    () => ({ scope: query.scope, agent: query.agent, filter: query.filter }),
    [query.scope, query.agent, query.filter],
  );
  const where = useMemo(
    () => ({
      experiment: experimentId,
      scope,
      agent: query.agent,
      filter: query.filter,
    }),
    [experimentId, scope, query.agent, query.filter],
  );
  const base = casesPath(where);
  const first = useJson<CasesPageData>(base, live ? LIVE_MS : null).read;

  // Older cases, a page at a time, for the list as it is filtered now.
  const [older, setOlder] = useState<{
    readonly base: string;
    readonly rows: readonly CaseListRow[];
    readonly next: string | null;
  } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: another list starts with no older cases
  useEffect(() => setOlder(null), [base]);
  const page = first.status === "ready" ? first.value : null;
  const more = older?.base === base ? older : null;
  const next = more ? more.next : (page?.next_after ?? null);
  const rows = useMemo(() => [...(page?.cases ?? []), ...(more?.rows ?? [])], [page, more]);
  const showOlder = async () => {
    if (next === null) return;
    const found = await getJson<CasesPageData>(
      casesPath({ ...where, after: next }),
      new AbortController().signal,
    );
    if (!found.ok) return;
    setOlder({
      base,
      rows: [...(more?.rows ?? []), ...found.value.cases],
      next: found.value.next_after ?? null,
    });
  };

  const named = useMemo(
    (): CaseKey | null => (query.case ? { run: query.run, case: query.case } : null),
    [query.run, query.case],
  );
  const view = useMemo(
    () =>
      page
        ? caseListOf(page, rows, { experiment: query.experiment, list, picked: named }, names)
        : null,
    [page, rows, query.experiment, list, named, names],
  );
  const picked = view?.picked ?? named;
  const pickedPath = picked ? casePath(picked) : null;
  const detail = useJson<CaseDetail>(pickedPath).read;
  const shown = useMemo(
    () => (detail.status === "ready" ? caseDetailOf(detail.value, names, query.experiment) : null),
    [detail, names, query.experiment],
  );

  if (first.status !== "ready" || view === null) return <Pending read={first} what="the cases" />;
  const scoped = scopeWords(data);
  return (
    <>
      <LoopCases data={data} />
      <div className="wb-two" data-ready>
        <aside className="wb-list" data-testid="cases">
          <h2>
            {names.vocabulary.cases.charAt(0).toUpperCase() + names.vocabulary.cases.slice(1)}
            {scoped ? <span data-testid="scope"> · {scoped}</span> : null}
          </h2>
          <nav className="wb-filters" aria-label="Filter by outcome">
            {view.filters.map((chip) => (
              <a
                key={chip.filter}
                {...within(chip.href)}
                aria-current={chip.current ? "true" : undefined}
                data-filter={chip.filter}
                data-count={chip.count}
              >
                {chip.word}
              </a>
            ))}
          </nav>
          {view.empty ? <p className="wb-note">{view.empty}</p> : null}
          <ul>
            {view.items.map((item) => (
              <li key={`${item.key.run}/${item.key.case}`}>
                <a
                  {...within(item.href)}
                  className={item.picked ? "sel" : ""}
                  aria-current={item.picked ? "true" : undefined}
                  data-case={item.key.case}
                  data-outcome={item.outcome.outcome}
                >
                  <span className="wb-file">
                    <FileIcon />
                  </span>
                  <b>{item.number}</b>
                  <span className="t">{item.title}</span>
                  <OutcomeMark outcome={item.outcome} />
                  <small>{item.why}</small>
                </a>
              </li>
            ))}
          </ul>
          {next !== null ? (
            <button type="button" className="wb-btn" onClick={showOlder}>
              Show older {names.vocabulary.cases}
            </button>
          ) : null}
        </aside>
        {shown ? (
          <Picked view={shown} data={data} />
        ) : picked === null ? (
          <p className="wb-note">Nothing to show yet: no {names.vocabulary.case} has finished.</p>
        ) : (
          <Pending read={detail} what={`the ${names.vocabulary.case}`} />
        )}
      </div>
    </>
  );
}

export function CasesPage() {
  return (
    <Frame current="cases">
      {(data) => (
        <>
          {/* Outside the list's loading, so the keys work while a loop's cases load. */}
          <LoopNav options={data.loops} value={data.query.loop} />
          <Cases data={data} />
        </>
      )}
    </Frame>
  );
}
