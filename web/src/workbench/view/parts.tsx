"use client";

// Parts every workbench page shares (design note 147 §7, §8): an outcome's mark and word, a row
// of marks, an agent's figure from the map's atlas, and a link back to the map.
import { useCallback, useEffect, useRef } from "react";
import { ATLAS_IMAGE, type AtlasMeta, frameKey } from "../../map/atlas";
import type { MapEnvironment } from "../../map/environment";
import { looksOf } from "../../map/scene";
import { Mark } from "../../map/view/Parts";
import { caseHref } from "../address";
import {
  arrowMayStep,
  type LoopOption,
  type LoopPick,
  loopHref,
  optionOf,
  ringStep,
} from "../loops";
import type { MarkRow } from "../marks";
import type { Marked } from "../words";
import { go } from "./use-frame";

/** An outcome as its shape and its word: the word is shown when `label`, else read aloud. */
export function OutcomeMark({
  outcome,
  label = false,
}: {
  readonly outcome: Marked;
  readonly label?: boolean;
}) {
  return (
    <span
      className={`wb-mark m-${outcome.mark}`}
      data-outcome={outcome.outcome}
      title={outcome.word}
    >
      <Mark mark={outcome.mark} />
      {label ? <b>{outcome.short}</b> : <span className="sr">{outcome.word}</span>}
    </span>
  );
}

/** One row of marks with its label and its count of right. Each case's marks are one link to
 * that case; a row of counts only shows no marks and links nowhere. */
export function MarksLine({
  row,
  experiment,
}: {
  readonly row: MarkRow;
  readonly experiment: string | null;
}) {
  return (
    <div className="wb-marks" data-row={row.label} data-right={row.right} data-of={row.of}>
      <span className="wb-marks-label">{row.label}</span>
      {row.countsOnly ? null : (
        <span className="wb-marks-cells">
          {row.groups.map((group) => (
            <a
              key={`${group.key.run}/${group.key.case}`}
              className="wb-marks-case"
              href={caseHref(group.key, experiment)}
              data-case={group.key.case}
              aria-label={`Open the case: ${group.steps.map((s) => s.word).join(", ")}`}
            >
              {group.steps.map((step, index) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: a case's steps are a fixed sequence
                <OutcomeMark key={index} outcome={step} />
              ))}
            </a>
          ))}
        </span>
      )}
      <b className="wb-marks-count">{row.counts}</b>
    </div>
  );
}

/** Marks with no row around them: an agent's last cases. */
export function MarksStrip({
  cells,
}: {
  readonly cells: readonly {
    readonly href: string;
    readonly outcome: Marked;
    readonly id: string;
  }[];
}) {
  return (
    <span className="wb-marks-cells loose">
      {cells.map((cell) => (
        <a
          key={cell.id}
          className="wb-marks-case"
          href={cell.href}
          aria-label={`Open the case: ${cell.outcome.word}`}
        >
          <OutcomeMark outcome={cell.outcome} />
        </a>
      ))}
    </span>
  );
}

/** An agent's or a person's figure as on the map: the same atlas and the same look
 * (`looksOf`), standing, facing the reader. `scale` is whole screen pixels per art pixel. */
export function Figure({
  id,
  environment,
  atlas,
  scale,
}: {
  readonly id: string | null;
  readonly environment: MapEnvironment;
  readonly atlas: AtlasMeta | null;
  readonly scale: number;
}) {
  const look = (id ? looksOf(environment).get(id) : undefined) ?? {
    body: "staff" as const,
    look: "agent-a",
  };
  const sprite = atlas?.sprites[look.body];
  const place = sprite?.frames[frameKey("idle-down-0", look.look)];
  const width = (sprite?.width ?? 16) * scale;
  const height = (sprite?.height ?? 32) * scale;
  return (
    <span
      className="wb-fig"
      aria-hidden="true"
      style={{
        width,
        height,
        ...(atlas && place
          ? {
              backgroundImage: `url(${ATLAS_IMAGE})`,
              backgroundPosition: `${-place.x * scale}px ${-place.y * scale}px`,
              backgroundSize: `${atlas.width * scale}px ${atlas.height * scale}px`,
            }
          : {}),
      }}
    />
  );
}

/** Previous and Next beside a page's heading, and the left and right arrows, round the ring of
 * loops (note 153 §1, B153.6): All loops, the baseline condition, each loop, the final
 * checkpoint. Each button says where it goes. */
export function LoopNav({
  options,
  value,
}: {
  readonly options: readonly LoopOption[];
  readonly value: LoopPick;
}) {
  // The keys read the latest selection, so a key pressed as the page redraws is not lost.
  const latest = useRef({ options, value });
  latest.current = { options, value };
  const to = useCallback((delta: 1 | -1) => {
    const { options: all, value: now } = latest.current;
    go(loopHref(window.location.pathname, window.location.search, ringStep(all, now, delta)));
  }, []);
  const many = options.length > 1;
  useEffect(() => {
    if (!many) return;
    const key = (event: KeyboardEvent) => {
      const delta = arrowMayStep(event);
      if (delta === null) return;
      event.preventDefault();
      to(delta);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [many, to]);
  if (options.length <= 1) return null;
  const previous = optionOf(options, ringStep(options, value, -1));
  const next = optionOf(options, ringStep(options, value, 1));
  return (
    <nav className="wb-loopnav" aria-label="Learning loops" data-testid="loop-nav">
      <button type="button" onClick={() => to(-1)} data-testid="loop-previous">
        <span aria-hidden="true">‹ </span>Previous: {previous.short}
      </button>
      <button type="button" onClick={() => to(1)} data-testid="loop-next">
        Next: {next.short}
        <span aria-hidden="true"> ›</span>
      </button>
    </nav>
  );
}
