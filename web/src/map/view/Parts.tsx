"use client";

// The parts of the map's page around the floor (design note 146 §2, §5, §7): the top bar, the
// strip of stations, and the band's board, legend and waiting panel. They show what the pure
// functions derived; none reads the log.
import { useCallback, useRef, useState } from "react";
import { article } from "../../floor/agent-now";
import type { OutcomeMark, Vocabulary } from "../../floor/contract";
import { DECISIONS_HREF } from "../../workbench/address";
import type { LoopOption, LoopPick } from "../../workbench/loops";
import { LoopSelect, ViewsNav } from "../../workbench/view/Frame";
import type { Board, BoardCell } from "../cases";
import type { MapProcess } from "../environment";
import type { Moment } from "../moments";
import type { Waiting } from "../sentence";
import type { MarkedStation, StationState } from "../strip";
import { type Bar, type Segment, SPEEDS_OF_REPLAY } from "../timeline";

// --- Icons: one stroke, drawn for the map -----------------------------------------------------

export function Tick() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M4 13l5 5L20 6"
        fill="none"
        stroke="currentColor"
        strokeWidth="3.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function Cross() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M5 5l14 14M19 5L5 19"
        fill="none"
        stroke="currentColor"
        strokeWidth="3.6"
        strokeLinecap="round"
      />
    </svg>
  );
}

function Ring() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="7.5" fill="none" stroke="currentColor" strokeWidth="3.2" />
    </svg>
  );
}

function Handed() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="7.5" r="4.2" fill="currentColor" />
      <path d="M3.5 22c0-5 3.6-8 8.5-8s8.5 3 8.5 8z" fill="currentColor" />
    </svg>
  );
}

export function FileIcon() {
  return (
    <svg viewBox="0 0 24 20" aria-hidden="true">
      <path
        d="M1 3.5h7l2 2.5h13v13H1z"
        fill="var(--amber)"
        stroke="var(--ink)"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path d="M4 9.5h16" stroke="var(--paper)" strokeWidth="2" />
    </svg>
  );
}

export function Mark({ mark }: { readonly mark: OutcomeMark }) {
  if (mark === "tick") return <Tick />;
  if (mark === "cross") return <Cross />;
  if (mark === "hollow_circle") return <Ring />;
  return <Handed />;
}

// --- A station's number and mark --------------------------------------------------------------

const FLAG: Partial<Record<StationState | "place", string>> = { new: "New", trial: "Active lab" };
/** The lab's own sign while a change is tested there: its name is on it already. */
const LAB_FLAG = "Active";
const STATE_WORD: Record<StationState, string> = {
  done: "done",
  now: "now",
  to_come: "to come",
  new: "new",
  trial: "active lab",
};

export function Badge({
  numbers,
  state,
}: {
  readonly numbers: readonly number[];
  readonly state: StationState | "place";
}) {
  if (numbers.length === 0) return null;
  return <span className="num">{state === "done" ? <Tick /> : numbers.join("·")}</span>;
}

export function Flag({
  state,
  lab = false,
}: {
  readonly state: StationState | "place";
  readonly lab?: boolean;
}) {
  const word = lab && state === "trial" ? LAB_FLAG : FLAG[state];
  return word ? <em>{word}</em> : null;
}

// --- The top bar (a laptop only) ----------------------------------------------------------------

export function TopBar({
  environment,
  processes,
  process,
  onProcess,
  loops = null,
}: {
  readonly environment: string;
  readonly processes: readonly MapProcess[];
  readonly process: string | null;
  readonly onProcess: (id: string) => void;
  /** An experiment's runs (note 153 §1): picking one moves the playhead to its start. */
  readonly loops?: {
    readonly options: readonly LoopOption[];
    readonly value: LoopPick;
    readonly onPick: (pick: LoopPick) => void;
  } | null;
}) {
  return (
    <header className="bar">
      <b>Habitat</b>
      {environment ? <span>{environment}</span> : null}
      {processes.length > 1 ? (
        <label className="process">
          <span>Process</span>
          <select
            value={process ?? ""}
            onChange={(event) => onProcess(event.target.value)}
            data-testid="process"
          >
            {processes.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {loops ? (
        <LoopSelect options={loops.options} value={loops.value} onPick={loops.onPick} />
      ) : null}
      {/* Design note 147 §1: the five words, the map the last of them. */}
      <ViewsNav current="map" />
    </header>
  );
}

// --- The strip across the top -------------------------------------------------------------------

export function StripBar({
  stations,
  onPick,
}: {
  readonly stations: readonly MarkedStation[];
  readonly onPick: ((zone: string) => void) | null;
}) {
  return (
    <ol className="strip" data-testid="strip">
      {stations.map((station) => {
        const inner = (
          <>
            <Badge numbers={[station.number]} state={station.state} />
            {station.name}
            <Flag state={station.state} />
            <span className="sr">, {STATE_WORD[station.state]}</span>
          </>
        );
        return (
          <li
            key={station.number}
            className={`st-${station.state} ${station.kind}`}
            data-station={station.number}
            data-state={station.state}
          >
            {onPick && station.zone ? (
              <button type="button" onClick={() => onPick(station.zone ?? "")}>
                {inner}
              </button>
            ) : (
              <span className="stop">{inner}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** The process as a list, for the whole floor, where no strip is shown. */
export function Steps({ stations }: { readonly stations: readonly MarkedStation[] }) {
  return (
    <ol className={`steps${stations.length > 4 ? " many" : ""}`} data-testid="steps">
      {stations.map((station) => (
        <li key={station.number} className={`st-${station.state} ${station.kind}`}>
          <Badge numbers={[station.number]} state={station.state} />
          <b>{station.name}</b>
        </li>
      ))}
    </ol>
  );
}

// --- The band: a replay's key moments ---------------------------------------------------------

function PlayIcon({ playing }: { readonly playing: boolean }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      {playing ? (
        <path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" fill="currentColor" />
      ) : (
        <path d="M7 4.5v15l12-7.5z" fill="currentColor" />
      )}
    </svg>
  );
}

/** The run as a row of key moments, the current one lit. On a laptop the row has play and pause
 * and a moment is a button; for a room it has no control. */
export function Moments({
  moments,
  current,
  playing,
  onPlay,
  onPause,
  onSeek,
}: {
  readonly moments: readonly Moment[];
  /** The moment the replay is at; -1 before the first. */
  readonly current: number;
  readonly playing: boolean;
  readonly onPlay: (() => void) | null;
  readonly onPause: () => void;
  readonly onSeek: ((index: number) => void) | null;
}) {
  // One learning loop's moments at a time: the loop the replay is in.
  const loop = moments[Math.max(0, current)]?.loop ?? 1;
  return (
    <div className="moments" data-testid="moments">
      {onPlay ? (
        <button
          type="button"
          className="play"
          aria-label={playing ? "Pause the replay" : "Play the replay"}
          onClick={playing ? onPause : onPlay}
        >
          <PlayIcon playing={playing} />
        </button>
      ) : null}
      <ol>
        {moments.map((moment, index) => {
          if (moment.loop !== loop) return null;
          const state = index === current ? "on" : index < current ? "past" : "";
          return (
            <li key={`${moment.loop}-${moment.kind}`} className={state} data-moment={moment.kind}>
              {onSeek ? (
                <button
                  type="button"
                  aria-current={index === current ? "step" : undefined}
                  onClick={() => onSeek(index)}
                >
                  {moment.name}
                </button>
              ) : (
                <span>{moment.name}</span>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// --- The band: an experiment's transport and timeline (design note 152) ---------------------

function Glyph({ d }: { readonly d: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d={d} fill="currentColor" />
    </svg>
  );
}

const RESTART =
  "M12 4.5a7.5 7.5 0 1 1-7.1 10h2.6a5 5 0 1 0 1.3-5.6L11 11H4V4l2.6 2.6A7.47 7.47 0 0 1 12 4.5z";
const PREVIOUS = "M6 5h2.5v14H6zM19 5v14L9.5 12z";
const NEXT = "M15.5 5H18v14h-2.5zM5 5v14l9.5-7z";

export interface TransportProps {
  readonly playing: boolean;
  readonly speed: number;
  readonly where: string;
  readonly following: boolean;
  /** Whether the experiment still runs: "Go live" is offered when it does. */
  readonly running: boolean;
  readonly behind: number;
  readonly onRestart: () => void;
  readonly onPrevious: () => void;
  readonly onNext: (() => void) | null;
  readonly onPlay: () => void;
  readonly onPause: () => void;
  readonly onSpeed: (speed: number) => void;
  readonly onLive: () => void;
}

/** Restart, previous, play or pause, next, the speed and where it is, in words (note 152 §1). */
export function Transport(props: TransportProps) {
  const { playing, speed, where, following, running, behind } = props;
  return (
    <div className="transport" data-testid="transport">
      <button type="button" className="tb" aria-label="Restart" onClick={props.onRestart}>
        <Glyph d={RESTART} />
      </button>
      <button type="button" className="tb" aria-label="Previous mark" onClick={props.onPrevious}>
        <Glyph d={PREVIOUS} />
      </button>
      <button
        type="button"
        className="play"
        aria-label={playing ? "Pause" : "Play"}
        data-testid="play"
        onClick={playing ? props.onPause : props.onPlay}
      >
        <PlayIcon playing={playing} />
      </button>
      <button
        type="button"
        className="tb"
        aria-label="Next mark"
        disabled={props.onNext === null}
        onClick={props.onNext ?? undefined}
      >
        <Glyph d={NEXT} />
      </button>
      <fieldset className="speed" aria-label="Speed">
        {SPEEDS_OF_REPLAY.map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={s === speed}
            className={s === speed ? "on" : undefined}
            onClick={() => props.onSpeed(s)}
          >
            {s}×
          </button>
        ))}
      </fieldset>
      <p className="where" data-testid="where">
        {where}
      </p>
      {running ? (
        following ? (
          <span className="livetag" data-testid="following">
            Live
          </span>
        ) : (
          <span className="behind">
            <span data-testid="behind">
              {behind} {behind === 1 ? "minute" : "minutes"} behind
            </span>
            <button type="button" className="golive" onClick={props.onLive}>
              Go live
            </button>
          </span>
        )
      ) : null}
    </div>
  );
}

const CHIP: Readonly<Record<NonNullable<Segment["verdict"]>, readonly [string, string]>> = {
  adopted: ["Adopted", "✓"],
  no_better: ["No better", "="],
  not_settled: ["Not settled", "…"],
  running: ["Running", "▸"],
};

/** The bar's width as laid out: read when its node is attached, and again when it changes. */
export function useWidth(): [(node: HTMLDivElement | null) => void, number] {
  const [width, setWidth] = useState(0);
  const observer = useRef<ResizeObserver | null>(null);
  const ref = useCallback((node: HTMLDivElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!node) return;
    const read = () => setWidth(node.getBoundingClientRect().width);
    read();
    observer.current = new ResizeObserver(read);
    observer.current.observe(node);
  }, []);
  return [ref, width];
}

/** The experiment's timeline (note 152 §2): a segment per run as wide as its wall time, its
 * marks, the verdicts under the loops, and the playhead. A click or a drag seeks. */
export function TimelineBar({
  holder,
  bar,
  segments,
  where,
  total,
  t,
  onSeek,
}: {
  readonly holder: (node: HTMLDivElement | null) => void;
  readonly bar: Bar | null;
  readonly segments: readonly Segment[];
  readonly where: string;
  readonly total: number;
  readonly t: number;
  readonly onSeek: (x: number) => void;
}) {
  const dragging = useRef(false);
  const xOf = (event: React.PointerEvent<HTMLDivElement>) =>
    event.clientX - event.currentTarget.getBoundingClientRect().left;
  return (
    <div
      className="tl"
      ref={holder}
      data-testid="timeline"
      role="slider"
      tabIndex={-1}
      aria-label="The experiment's timeline"
      aria-valuemin={0}
      aria-valuemax={Math.round(total)}
      aria-valuenow={Math.round(t)}
      aria-valuetext={where}
      onPointerDown={(event) => {
        dragging.current = true;
        event.currentTarget.setPointerCapture?.(event.pointerId);
        onSeek(xOf(event));
      }}
      onPointerMove={(event) => {
        if (dragging.current) onSeek(xOf(event));
      }}
      onPointerUp={() => {
        dragging.current = false;
      }}
    >
      {bar
        ? bar.segments.map((placed) => {
            const segment = segments[placed.index];
            if (!segment) return null;
            const wide = placed.w > 130 && segment.agent;
            const label = wide
              ? `${segment.label} · ${segment.agent}`
              : placed.w >= 90
                ? segment.label
                : segment.kind === "loop"
                  ? `${segment.loop}`
                  : segment.kind === "baseline"
                    ? "Base"
                    : "Final";
            const chip = segment.verdict ? CHIP[segment.verdict] : null;
            const count =
              segment.verdict === "adopted" && segment.adoptions > 1 ? ` ${segment.adoptions}` : "";
            return (
              <div
                key={placed.index}
                className={`seg${segment.running ? " run" : ""}`}
                data-segment={segment.label}
                data-kind={segment.kind}
                style={{ left: placed.x, width: placed.w }}
              >
                <div className="played" style={{ width: Math.max(0, placed.played) }} />
                <span className="lab" title={segment.name}>
                  {label}
                </span>
                {chip ? (
                  <span
                    className={`chip ${segment.verdict}`}
                    data-verdict={segment.verdict}
                    title={chip[0]}
                  >
                    {placed.w < 90 ? chip[1] : chip[0]}
                    {count}
                  </span>
                ) : null}
              </div>
            );
          })
        : null}
      {bar
        ? bar.marks.map((mark) => (
            <i
              key={`${mark.kind}:${mark.at}`}
              className={`mk ${mark.kind}`}
              data-mark={mark.kind}
              title={mark.sentence}
              style={{ left: mark.x }}
            />
          ))
        : null}
      {bar ? <div className="head" data-testid="playhead" style={{ left: bar.playhead }} /> : null}
    </div>
  );
}

// --- The band: the cases handled ----------------------------------------------------------------

/** A trial longer than this shows its latest cases only; the sentence says how many are decided. */
const ROW_CELLS = 30;

function Cells({
  cells,
  size,
  hrefOf = null,
}: {
  readonly cells: readonly BoardCell[];
  readonly size: number;
  /** Where a case on the board opens (design note 147 §1); none for a room. */
  readonly hrefOf?: ((cell: BoardCell) => string | null) | null;
}) {
  const shown = size > ROW_CELLS ? cells.slice(-20) : cells;
  const waiting = size > ROW_CELLS ? 0 : Math.max(0, size - cells.length);
  return (
    <span className="cells">
      {shown.map((cell, index) => {
        const inner = (
          <>
            <FileIcon />
            <b>
              <Mark mark={cell.mark} />
            </b>
            <span className="sr">{cell.word}</span>
          </>
        );
        const href = hrefOf ? hrefOf(cell) : null;
        return href ? (
          <a
            // biome-ignore lint/suspicious/noArrayIndexKey: a row is a fixed sequence of cases
            key={index}
            className={`c c-${cell.mark}`}
            data-outcome={cell.outcome}
            data-case={cell.key}
            title={cell.word}
            href={href}
          >
            {inner}
          </a>
        ) : (
          <i
            // biome-ignore lint/suspicious/noArrayIndexKey: a row is a fixed sequence of cases
            key={index}
            className={`c c-${cell.mark}`}
            data-outcome={cell.outcome}
            title={cell.word}
          >
            {inner}
          </i>
        );
      })}
      {Array.from({ length: waiting }, (_, index) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: empty places have no identity
        <i key={`w${index}`} className="c c-wait" aria-hidden="true">
          <FileIcon />
          <b />
        </i>
      ))}
    </span>
  );
}

export function BoardRows({
  board,
  vocabulary,
  hrefOf = null,
}: {
  readonly board: Board;
  readonly vocabulary: Vocabulary;
  readonly hrefOf?: ((cell: BoardCell) => string | null) | null;
}) {
  if (board.kind === "trial") {
    return (
      <div className="board" data-testid="board" data-kind="trial">
        <div className="row old" data-row="old" data-right={board.old.right}>
          <span className="lab">
            The old way<em>{board.old.right} right</em>
          </span>
          <Cells cells={board.old.cells} size={board.size} />
        </div>
        <div className="row fresh" data-row="new" data-right={board.fresh.right}>
          <span className="lab">
            The new way<em>{board.fresh.right} right</em>
          </span>
          <Cells cells={board.fresh.cells} size={board.size} />
        </div>
      </div>
    );
  }
  const { right, wrong, notVerified } = board.counts;
  const title =
    board.cells.length < board.size
      ? board.cells.length === 0
        ? `No ${vocabulary.cases} handled yet`
        : `${board.cells.length} ${board.cells.length === 1 ? vocabulary.case : vocabulary.cases} handled`
      : `The last ${board.size} ${vocabulary.cases}`;
  return (
    <div className="board one" data-testid="board" data-kind="cases">
      <div className="row" data-right={right} data-wrong={wrong} data-not-verified={notVerified}>
        <span className="lab">
          {title}
          <em>
            {right} right · {wrong} wrong · {notVerified} not verified
          </em>
        </span>
        <Cells cells={board.cells} size={board.size} hrefOf={hrefOf} />
      </div>
    </div>
  );
}

export function Legend({ vocabulary }: { readonly vocabulary: Vocabulary }) {
  return (
    <ul className="legend">
      <li>
        <span className="tag agent">Agent</span>wears teal
      </li>
      <li>
        <span className="tag person">Person</span>
        own clothes
      </li>
      <li>
        <span className="ic">
          <FileIcon />
        </span>
        {article(vocabulary.case)}
      </li>
    </ul>
  );
}

// --- The band: what waits for a person ----------------------------------------------------------

export type Answering = "idle" | "sending" | { readonly failed: string };

export function WaitingPanel({
  waiting,
  more,
  labels,
  onAnswer,
  needsToken,
}: {
  readonly waiting: Waiting;
  /** How many more requests wait behind this one. */
  readonly more: number;
  /** The words on the two actions; none when the viewer may not act (a replay, B146.1). */
  readonly labels: readonly [string, string] | null;
  readonly onAnswer: (approve: boolean, token: string | null) => Promise<string | null>;
  /** Whether the viewer still has to give the token that lets them answer. */
  readonly needsToken: boolean;
}) {
  const asked = waiting.person.charAt(0).toLowerCase() + waiting.person.slice(1);
  const [state, setState] = useState<Answering>("idle");
  const [token, setToken] = useState("");
  const send = async (approve: boolean) => {
    setState("sending");
    const failed = await onAnswer(approve, needsToken ? token : null);
    setState(failed === null ? "idle" : { failed });
  };
  const blocked = state === "sending" || (needsToken && token.trim() === "");
  return (
    <section className="waiting" data-testid="waiting" data-request={waiting.request}>
      <h3>
        {/* Design note 147 §1: what waits for a person opens Decisions. */}
        <a href={DECISIONS_HREF} data-testid="to-decisions">
          Waiting for {asked}
        </a>
      </h3>
      <p>{waiting.what}</p>
      {more > 0 ? <p className="more">{more} more behind it.</p> : null}
      {labels ? (
        <div className="acts">
          {needsToken ? (
            <label className="token">
              <span>Your decisions token</span>
              <input
                type="password"
                autoComplete="off"
                value={token}
                onChange={(event) => setToken(event.target.value)}
              />
            </label>
          ) : null}
          <button
            type="button"
            className="btn primary"
            disabled={blocked}
            onClick={() => send(true)}
          >
            {labels[0]}
          </button>
          <button type="button" className="btn" disabled={blocked} onClick={() => send(false)}>
            {labels[1]}
          </button>
        </div>
      ) : null}
      {typeof state === "object" ? (
        <p className="failed" role="alert">
          That did not go through: {state.failed}. Check the token and try again.
        </p>
      ) : null}
    </section>
  );
}
