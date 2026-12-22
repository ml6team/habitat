"use client";

// Design note 168 §1: a learning loop's card, open, first in the Cases page's main panel when a
// loop is picked. The words are control's; this lays them out.
import { useMemo } from "react";
import { cardLayoutOf, type LoopCardView } from "../loop-card";

export function LoopCard({ card }: { readonly card: LoopCardView }) {
  const { top, sections } = useMemo(() => cardLayoutOf(card), [card]);
  return (
    <details className="wb-card" open data-testid="loop-card">
      <summary>
        <h1 className="wb-loophead" data-testid="loop-headline">
          {top.headline}
        </h1>
      </summary>
      <div className="wb-card-top" data-testid="card-performance">
        <p className="wb-card-perf">{top.performance}</p>
        {top.comparisons.length > 0 ? (
          <table className="wb-points">
            <thead>
              <tr>
                <th>Compared on</th>
                <th>Cases</th>
                <th>Right</th>
                <th>Wrong</th>
                <th>Not verified</th>
                <th>To a person</th>
              </tr>
            </thead>
            <tbody>
              {top.comparisons.flatMap((row) =>
                (["before", "after"] as const).map((side) => (
                  <tr key={`${row.label}-${side}`} data-purpose={row.label} data-side={side}>
                    <td>
                      {row.label}, {side === "before" ? "before" : "after"}
                    </td>
                    <td>{row.cases}</td>
                    <td>{row[side].right ?? 0}</td>
                    <td>{row[side].wrong ?? 0}</td>
                    <td>{row[side].not_verified ?? 0}</td>
                    <td>{row[side].to_person ?? 0}</td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        ) : null}
        {top.gain ? <p>{top.gain}</p> : null}
        <p className="wb-small">{top.cost}</p>
      </div>
      <div className="wb-card-parts">
        {sections.map((section) => (
          <section key={section.id} data-part={section.id}>
            <h3>{section.heading}</h3>
            <ul>
              {section.lines.map((line, index) => (
                <li
                  // biome-ignore lint/suspicious/noArrayIndexKey: the lines are a fixed sequence
                  key={index}
                  className={[line.under ? "under" : "", line.code ? "code" : ""]
                    .filter(Boolean)
                    .join(" ")}
                >
                  {line.mark ? <em className="wb-chip">{line.mark}</em> : null}
                  {line.code ? <code>{line.text}</code> : line.text}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </details>
  );
}
