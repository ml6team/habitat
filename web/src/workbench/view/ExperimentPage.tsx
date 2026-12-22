"use client";

// Experiment (design note 147 §2): did it learn. One sentence from the log, a small chart
// beside it, the learning loops newest first, the baseline condition last, and what changed
// for people.
import { useMemo } from "react";
import {
  type Chart,
  type ExperimentPageView,
  experimentOf,
  type LoopView,
  type ProofView,
  type Verdict,
} from "../experiment";
import { Frame } from "./Frame";
import { MarksLine } from "./parts";
import type { FrameData } from "./use-frame";

const CHART = { width: 420, height: 158, left: 40, right: 28, top: 30, bottom: 34 };

/** Steps ending right: the baseline condition, then each learning loop. A filled dot adopted
 * a change, a hollow one did not. */
function LearningChart({ chart }: { readonly chart: Chart }) {
  const { width, height, left, right, top, bottom } = CHART;
  const span = width - left - right;
  const high = height - top - bottom;
  const count = chart.points.length;
  const x = (index: number) => left + (count === 1 ? span / 2 : (span * index) / (count - 1));
  const y = (value: number) => top + high - (chart.of === 0 ? 0 : (high * value) / chart.of);
  const line = chart.points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i)} ${y(p.right)}`).join(" ");
  return (
    <svg
      className="wb-chart"
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
      role="img"
      aria-label={chart.words}
      data-testid="chart"
    >
      <g stroke="var(--rule)" strokeWidth="1">
        <path d={`M${left} ${y(chart.of)}H${width - right}M${left} ${y(0)}H${width - right}`} />
      </g>
      <g className="axis">
        <text x={left - 8} y={y(chart.of) + 5} textAnchor="end">
          {chart.of}
        </text>
        <text x={left - 8} y={y(0) + 5} textAnchor="end">
          0
        </text>
        {chart.points.map((p, i) => (
          // Centred under its dot: "Baseline" started at its dot and ran into "1" once eight
          // loops narrowed the gaps (21 Nov 2026); the left margin holds its half.
          <text key={p.label} x={x(i)} y={height - 10} textAnchor="middle">
            {i === 0 ? p.label : count > 5 ? p.label : `Loop ${p.label}`}
          </text>
        ))}
      </g>
      <path d={line} fill="none" stroke="var(--teal)" strokeWidth="3" />
      {chart.points.map((p, i) => (
        <circle
          key={p.label}
          cx={x(i)}
          cy={y(p.right)}
          r="5.5"
          fill={p.filled ? "var(--teal)" : "#fff"}
          stroke="var(--teal)"
          strokeWidth="3"
          data-point={p.label}
          data-right={p.right}
          data-filled={p.filled}
        />
      ))}
      <g className="value">
        {chart.points.map((p, i) => (
          <text key={p.label} x={x(i)} y={y(p.right) - 12} textAnchor="middle">
            {p.right}
          </text>
        ))}
      </g>
    </svg>
  );
}

function VerdictColumn({
  verdict,
  casesHref,
  mapHref,
}: {
  readonly verdict: Verdict | null;
  readonly casesHref: string;
  readonly mapHref: string | null;
}) {
  return (
    <div className="wb-verdict">
      {verdict ? (
        <>
          <span
            className={`wb-chip ${verdict.kind}`}
            data-testid="verdict"
            data-verdict={verdict.kind}
          >
            {verdict.chip}
          </span>
          {verdict.reason ? <p data-testid="reason">{verdict.reason}</p> : null}
          {verdict.disagrees ? <p data-testid="disagrees">{verdict.disagrees}</p> : null}
        </>
      ) : null}
      <span className="wb-acts">
        <a href={casesHref}>See the cases</a>
        {mapHref ? <a href={mapHref}>Show on the map</a> : null}
      </span>
    </div>
  );
}

function LoopArticle({
  row,
  experiment,
}: {
  readonly row: LoopView | ProofView;
  readonly experiment: string | null;
}) {
  const loop = "loop" in row ? row : null;
  return (
    <article
      className="wb-round"
      data-testid={loop ? "loop" : "proof"}
      data-loop={loop?.loop}
      data-verdict={row.verdict.kind}
    >
      <div className="wb-rn">{row.name}</div>
      <div className="wb-what">
        {loop ? (
          loop.changes.map((sentence, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a loop's changes are a fixed list
            <h3 key={index}>{sentence}</h3>
          ))
        ) : (
          <h3>{row.changed}</h3>
        )}
        {loop ? <p>{loop.changed}</p> : null}
        {loop?.tried ? <p>{loop.tried}</p> : null}
      </div>
      <div className="wb-rows">
        {row.rows.map((line) => (
          <MarksLine key={line.label} row={line} experiment={experiment} />
        ))}
        {row.rowsNote ? (
          <p className="wb-small" data-testid="rows-note">
            {row.rowsNote}
          </p>
        ) : null}
      </div>
      <VerdictColumn verdict={row.verdict} casesHref={row.casesHref} mapHref={row.mapHref} />
    </article>
  );
}

function Experiment({ data }: { readonly data: FrameData }) {
  const { experiment, names, query } = data;
  const view: ExperimentPageView | null = useMemo(
    () => (experiment ? experimentOf(experiment, names, query.experiment) : null),
    [experiment, names, query.experiment],
  );
  if (view === null) {
    return (
      <header className="wb-lead" data-ready>
        <div>
          <h1 data-testid="headline">No experiment has played a case yet.</h1>
          <p>Once a baseline condition is measured, this page says whether its agents learned.</p>
        </div>
      </header>
    );
  }
  return (
    <div className="wb-stack" data-ready>
      <header className="wb-lead">
        <div>
          <h1 data-testid="headline">{view.headline}</h1>
          {view.transfer ? <p data-testid="transfer">{view.transfer}</p> : null}
          {view.outOfReach.map((said) => (
            <p key={said} data-testid="out-of-reach">
              {said}
            </p>
          ))}
          {view.sub ? <p>{view.sub}</p> : null}
        </div>
        {view.chart ? <LearningChart chart={view.chart} /> : null}
      </header>

      {view.checkpointVisits.length > 0 ? (
        <section className="wb-checkpoints" data-testid="checkpoint-visits">
          <h2>Each visit at the checkpoints</h2>
          {view.learningShows ? <p data-testid="learning-shows">{view.learningShows}</p> : null}
          <table className="wb-points">
            <thead>
              <tr>
                <th scope="col">Visit</th>
                <th scope="col">Starting checkpoint</th>
                <th scope="col">Final checkpoint</th>
                <th scope="col">Verdict</th>
              </tr>
            </thead>
            <tbody>
              {view.checkpointVisits.map((row) => (
                <tr key={row.visit} data-verdict={row.word}>
                  <td>{row.visit}</td>
                  <td>{row.before}</td>
                  <td>{row.after}</td>
                  <td>{row.verdict}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="wb-small">
            Passes of each checkpoint's plays, with a Wilson 95% interval. Fixed and broken:
            one-sided Fisher exact p below 0.05; unchanged: the rates less than 0.2 apart; else
            unclear.
          </p>
        </section>
      ) : null}

      <section className="wb-rounds">
        {view.loops.length > 0 ? <h2>The learning loops, newest first</h2> : null}
        {view.loops.map((row) => (
          <LoopArticle key={row.loop} row={row} experiment={query.experiment} />
        ))}
        {view.proofs.map((row, index) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: proof runs come in the order served
          <LoopArticle key={`proof-${index}`} row={row} experiment={query.experiment} />
        ))}
        {view.baseline ? (
          <article className="wb-round base" data-testid="baseline">
            <div className="wb-rn">{view.baseline.name}</div>
            <div className="wb-what">
              <h3>{view.baseline.sentence}</h3>
              <p>{view.baseline.detail}</p>
              {view.baseline.kept ? <p data-testid="baseline-kept">{view.baseline.kept}</p> : null}
            </div>
            <div className="wb-rows">
              <MarksLine row={view.baseline.row} experiment={query.experiment} />
            </div>
            <VerdictColumn verdict={null} casesHref={view.baseline.casesHref} mapHref={null} />
          </article>
        ) : null}
      </section>

      {view.people ? (
        <aside className="wb-people" data-testid="people">
          <h2>What changed for people</h2>
          <p>{view.people}</p>
        </aside>
      ) : null}
    </div>
  );
}

export function ExperimentPage() {
  return <Frame current="experiment">{(data) => <Experiment data={data} />}</Frame>;
}
