"use client";

// The workbench's frame (design note 147 §1): the ink top bar with the product's name, what is
// shown and the five words; under it a light sheet that may scroll.
import { type ReactNode, useEffect, useRef, useState } from "react";
import { navOf, pickedHref, type ViewId } from "../address";
import { whenWords } from "../decisions";
import { type LoopOption, type LoopPick, loopHref, optionOf } from "../loops";
import { counted } from "../words";
import type { ExperimentsView, FrameData, Read } from "./use-frame";
import { go, useFrame, within } from "./use-frame";

/** The five words, each a link, the current one marked (B147.9). The map's top bar shows the
 * same ones. */
export function ViewsNav({
  current,
  experiment = null,
  loop = null,
}: {
  readonly current: ViewId;
  readonly experiment?: string | null;
  readonly loop?: LoopPick;
}) {
  return (
    <nav aria-label="Views">
      {navOf(current, experiment, loop).map((link) => (
        <a key={link.id} href={link.href} aria-current={link.current ? "page" : undefined}>
          {link.word}
        </a>
      ))}
    </nav>
  );
}

/** One experiment as the top bar's list shows it (note 151 §2). */
export interface PickRow {
  readonly experiment: string;
  readonly title: string;
  /** "4 learning loops · changed 26 Oct, 10:36". */
  readonly detail: string;
  readonly running: boolean;
  /** The one shown. */
  readonly current: boolean;
}

export interface Picker {
  /** The shown experiment's title; none when no experiment is shown. */
  readonly title: string | null;
  /** A menu only with two or more experiments (B151.9). */
  readonly menu: boolean;
  readonly rows: readonly PickRow[];
}

/** The top bar's experiment: its title and, with two or more, the list to pick from, in the
 * order control serves them (the one that changed last first). `zone` fixes the time zone for
 * a test. */
export function pickerOf(
  list: ExperimentsView | null,
  shown: string | null,
  shownTitle: string | null,
  zone?: string,
): Picker {
  const rows = (list?.experiments ?? []).map(
    (row): PickRow => ({
      experiment: row.experiment,
      title: row.title,
      detail: [
        counted(row.loops, "learning loop", "learning loops"),
        row.last ? `changed ${whenWords(row.last, zone)}` : "",
      ]
        .filter((part) => part !== "")
        .join(" · "),
      running: row.running,
      current: row.experiment === shown,
    }),
  );
  const title = rows.find((row) => row.current)?.title ?? shownTitle ?? shown;
  return { title: title ?? null, menu: rows.length > 1, rows };
}

/** The experiment's title in the top bar: plain text with one experiment, else a button that
 * opens the list (B151.8, B151.9). Picking keeps the view and the rest of its query. */
function ExperimentPicker({ picker }: { readonly picker: Picker }) {
  const [open, setOpen] = useState(false);
  const holder = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (holder.current && !holder.current.contains(event.target as Node)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  if (picker.title === null) return null;
  if (!picker.menu)
    return (
      <span className="wb-picked" data-testid="experiment-name">
        {picker.title}
      </span>
    );
  return (
    <div className="wb-picker" ref={holder}>
      <button
        type="button"
        ref={button}
        data-testid="experiment-name"
        aria-expanded={open}
        aria-controls="wb-experiments"
        onClick={() => setOpen((was) => !was)}
      >
        {picker.title}
      </button>
      {open ? (
        <ul id="wb-experiments" aria-label="Experiments" data-testid="experiments">
          {picker.rows.map((row) => {
            const link = within(
              pickedHref(window.location.pathname, window.location.search, row.experiment),
            );
            return (
              <li key={row.experiment}>
                <a
                  href={link.href}
                  aria-current={row.current ? "true" : undefined}
                  onClick={(event) => {
                    setOpen(false);
                    link.onClick(event);
                  }}
                >
                  <b>
                    {row.current ? <span aria-hidden="true">✓ </span> : null}
                    {row.title}
                  </b>
                  {row.running ? <span className="wb-running">running</span> : <span />}
                  <span>{row.detail}</span>
                </a>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}

/** The top bar's learning loop dropdown (note 153 §1): a native list, so the keyboard and a
 * screen reader know it. `onPick` is the page's: the workbench changes its address, the map
 * moves its playhead. */
export function LoopSelect({
  options,
  value,
  onPick,
}: {
  readonly options: readonly LoopOption[];
  readonly value: LoopPick;
  readonly onPick: (pick: LoopPick) => void;
}) {
  if (options.length <= 1) return null;
  const shown = optionOf(options, value);
  return (
    <select
      className="wb-loops"
      data-testid="loop-select"
      aria-label="Learning loop"
      value={shown.value}
      onChange={(event) => {
        const found = options.find((o) => o.value === event.target.value);
        onPick(found ? found.pick : null);
      }}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

export function Frame({
  current,
  children,
}: {
  readonly current: ViewId;
  readonly children: (data: FrameData) => ReactNode;
}) {
  const framed = useFrame();
  const data = framed.status === "ready" ? framed.data : null;
  const honesty = data?.experiment?.honesty ?? null;
  const picker = data
    ? pickerOf(data.experiments, data.experimentId, data.experiment?.title ?? null)
    : null;
  return (
    <div className="wb" data-testid="workbench" data-view={current}>
      <header className="bar">
        <b>Habitat</b>
        {data?.environment.name ? <span>{data.environment.name}</span> : null}
        {picker?.title ? <span aria-hidden="true">·</span> : null}
        {picker ? <ExperimentPicker picker={picker} /> : null}
        {data ? (
          <LoopSelect
            options={data.loops}
            value={data.query.loop}
            onPick={(pick) => go(loopHref(window.location.pathname, window.location.search, pick))}
          />
        ) : null}
        <ViewsNav
          current={current}
          experiment={data?.query.experiment ?? null}
          loop={data?.query.loop ?? null}
        />
      </header>
      <main className="wb-sheet">
        {honesty?.label ? (
          <p className="wb-honesty" data-testid="honesty">
            {honesty.label}
          </p>
        ) : null}
        {framed.status === "loading" ? <p className="wb-note">Loading.</p> : null}
        {framed.status === "failed" ? (
          <p className="wb-note" role="alert">
            This page could not load: {framed.message}. Check that the server is running, then
            reload.
          </p>
        ) : null}
        {data ? children(data) : null}
      </main>
    </div>
  );
}

/** A page's projection while it loads, or when it could not be read. */
export function Pending({ read, what }: { readonly read: Read<unknown>; readonly what: string }) {
  if (read.status === "failed")
    return (
      <p className="wb-note" role="alert">
        {what.charAt(0).toUpperCase() + what.slice(1)} could not be read: {read.message}.
      </p>
    );
  return <p className="wb-note">Loading {what}.</p>;
}
