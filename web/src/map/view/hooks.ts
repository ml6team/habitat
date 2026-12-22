"use client";

// Small hooks of the map's page (design note 146 §3): the screen's size, the view in the URL,
// and a view that glides from one place to the next: a zoom, never a cut.
import { useCallback, useEffect, useRef, useState } from "react";
import { STAGE } from "../../floor/contract";
import { glideStep, openingMode, type Size, type View, type ViewMode } from "../camera";

export function useScreen(): Size | null {
  const [size, setSize] = useState<Size | null>(null);
  useEffect(() => {
    const read = () => setSize({ width: window.innerWidth, height: window.innerHeight });
    read();
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, []);
  return size;
}

export interface Address {
  readonly mode: ViewMode;
  /** The zone a click picked, if any. */
  readonly zone: string | null;
  /** A case or an agent the address names (design note 147 §1): "Show on the map" points at
   * one. A pick on the map itself replaces it. */
  readonly case?: string | null;
  readonly agent?: string | null;
}

const VIEW = "view";
const ZONE = "zone";
const CASE = "case";
const AGENT = "agent";

function read(room: boolean): Address {
  const params = new URLSearchParams(window.location.search);
  return {
    mode: openingMode(window.location.search, room),
    zone: params.get(ZONE),
    case: params.get(CASE),
    agent: params.get(AGENT),
  };
}

/** The view as the URL says it, and a way to change both (B146.12). On `/map` the close-up is
 * `?view=close` and the whole floor has no `view`; the room's map is the other way round. */
export function useAddress(room = false): [Address, (next: Address) => void] {
  const [address, setAddress] = useState<Address>({
    mode: room ? "close" : "whole",
    zone: null,
  });
  useEffect(() => {
    setAddress(read(room));
    const back = () => setAddress(read(room));
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [room]);
  const go = useCallback(
    (next: Address) => {
      const params = new URLSearchParams(window.location.search);
      const opening: ViewMode = room ? "close" : "whole";
      if (next.mode !== opening) params.set(VIEW, next.mode);
      else params.delete(VIEW);
      if (next.zone) params.set(ZONE, next.zone);
      else params.delete(ZONE);
      if (next.case) params.set(CASE, next.case);
      else params.delete(CASE);
      if (next.agent) params.set(AGENT, next.agent);
      else params.delete(AGENT);
      const query = params.toString();
      window.history.replaceState(
        null,
        "",
        `${window.location.pathname}${query ? `?${query}` : ""}`,
      );
      setAddress(next);
    },
    [room],
  );
  return [address, go];
}

/** The view on its way to `target`: it eases there, and jumps for a reader who asked for less
 * motion or on the first frame. For a capture (`second` given) it moves by the time between
 * two frames, never by the wall clock, so the same frames give the same views (B146.25). */
export function useGlide(target: View | null, second: number | null = null): View | null {
  const [view, setView] = useState<View | null>(target);
  const shown = useRef<View | null>(target);
  const wanted = useRef<View | null>(target);
  wanted.current = target;
  const stepped = useRef<{ view: View | null; second: number; key: string }>({
    view: null,
    second: 0,
    key: "",
  });
  // A view is its three numbers: the effect runs when one of them changes.
  const key = target ? `${target.scale},${target.x},${target.y}` : "";
  const capture = second !== null;
  useEffect(() => {
    const to = wanted.current;
    if (capture || key === "" || !to) return;
    const from = shown.current;
    const still =
      !from ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches ||
      (from.scale === to.scale && from.x === to.x && from.y === to.y);
    if (still || !from) {
      shown.current = to;
      setView(to);
      return;
    }
    let frame = 0;
    let last = performance.now();
    const step = (now: number) => {
      const next = glideStep(shown.current, to, (now - last) / 1000);
      last = now;
      shown.current = next;
      setView(next);
      if (next !== to) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [key, capture]);

  if (second === null || !target) return view;
  const frameKey = `${second},${key}`;
  if (stepped.current.key !== frameKey) {
    // The first frame, or a step back in time, is a cut: a render starts from its first frame.
    const before = stepped.current;
    stepped.current = {
      view: glideStep(before.view, target, second - before.second),
      second,
      key: frameKey,
    };
  }
  return stepped.current.view;
}

export interface LiveMotion {
  /** The wall clock in seconds while somebody may still be on the way; else none. */
  readonly t: number | null;
  /** When the log first held `count` events, on that clock; long ago for what it held when
   * the page opened. */
  readonly secondOf: (count: number) => number;
}

/** A live map's clock for walks (B146.13): events walk from the moment they arrive, for as
 * long as the longest trip takes. Nothing that was already in the log when the page opened
 * walks. */
export function useLiveMotion(live: boolean, events: number, seconds: number): LiveMotion {
  const arrivals = useRef<{ readonly from: number; readonly upTo: number; readonly at: number }[]>(
    [],
  );
  const known = useRef<number | null>(null);
  const [t, setT] = useState<number | null>(null);
  const [until, setUntil] = useState(0);

  useEffect(() => {
    if (!live) return;
    const before = known.current;
    known.current = events;
    if (before === null || events <= before) return;
    const at = performance.now() / 1000;
    arrivals.current = [...arrivals.current.slice(-200), { from: before, upTo: events, at }];
    setUntil(at + seconds);
  }, [live, events, seconds]);

  useEffect(() => {
    if (!live || until === 0) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    const step = () => {
      const now = performance.now() / 1000;
      if (now >= until) {
        setT(null);
        return;
      }
      setT(now);
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [live, until]);

  const secondOf = useCallback(
    (count: number) =>
      arrivals.current.find((a) => count > a.from && count <= a.upTo)?.at ??
      Number.NEGATIVE_INFINITY,
    [],
  );
  return { t, secondOf };
}

/** How long a replay is asked to take, in seconds: `?seconds=`, else the stage's 90. */
export function useReplayLength(): number {
  const [seconds, setSeconds] = useState<number>(STAGE.defaultSeconds);
  useEffect(() => {
    const asked = Number(new URLSearchParams(window.location.search).get("seconds"));
    if (Number.isFinite(asked) && asked > 0) setSeconds(asked);
  }, []);
  return seconds;
}

export interface ReplayClock {
  /** The replay's second; none while no replay is playing or held: the whole log is shown. */
  readonly t: number | null;
  readonly playing: boolean;
  /** Opened for a capture (`?capture=1`): the clock is set from outside, frame by frame, and
   * what moves is shown at each second as it is on the way (B146.25). */
  readonly capture: boolean;
  readonly play: () => void;
  readonly pause: () => void;
  readonly seek: (t: number) => void;
}

/** The replay's clock (B146.19). It starts by itself for a room (`auto`); `?t=` holds it at one
 * second, for a still frame that is the same every time (B146.20). */
export function useReplayClock(auto: boolean, total: number): ReplayClock {
  const [state, setState] = useState<{ t: number | null; playing: boolean }>({
    t: null,
    playing: false,
  });
  const [capture, setCapture] = useState(false);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const held = params.get("t");
    if (params.get("capture") === "1") {
      // A capture sets the clock itself: the frame's second, in order from the first.
      setCapture(true);
      setState({ t: 0, playing: false });
      const seekable = window as unknown as { __mapSeek?: (second: number) => void };
      seekable.__mapSeek = (second: number) => setState({ t: Math.max(0, second), playing: false });
      return () => {
        delete seekable.__mapSeek;
      };
    }
    if (held !== null && Number.isFinite(Number(held))) {
      setState({ t: Math.max(0, Number(held)), playing: false });
    } else if (auto) {
      setState({ t: 0, playing: true });
    }
  }, [auto]);

  const { playing } = state;
  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    let last = performance.now();
    const step = (now: number) => {
      const passed = (now - last) / 1000;
      last = now;
      setState((s) => {
        if (!s.playing || s.t === null) return s;
        const t = s.t + passed;
        return t >= total ? { t: total, playing: false } : { t, playing: true };
      });
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, total]);

  const play = useCallback(
    () => setState((s) => ({ t: s.t === null || s.t >= total ? 0 : s.t, playing: true })),
    [total],
  );
  const pause = useCallback(() => setState((s) => ({ ...s, playing: false })), []);
  const seek = useCallback((t: number) => setState({ t, playing: false }), []);
  return { t: state.t, playing: state.playing, capture, play, pause, seek };
}

export interface ExperimentClock {
  /** The 1x clock's second the map stands at (design note 152). */
  readonly t: number;
  readonly playing: boolean;
  readonly speed: number;
  /** At the head of a running experiment, moving with it. */
  readonly following: boolean;
  readonly play: () => void;
  readonly pause: () => void;
  readonly restart: () => void;
  readonly seek: (t: number) => void;
  readonly setSpeed: (speed: number) => void;
  readonly goLive: () => void;
}

/** The experiment replay's clock (note 152 §1, §4, §5). It opens at the head: following while
 * the experiment runs, paused at its end when it has finished (B152.11). Playing advances it
 * by the wall clock times the speed; at the end of a finished experiment it stops, and at the
 * head of a running one it follows again. Seeking, restart and pause stop following. */
export function useExperimentClock(total: number, running: boolean): ExperimentClock {
  const [state, setState] = useState(() => ({
    t: total,
    playing: running,
    speed: 1,
    following: running,
  }));
  const totalRef = useRef(total);
  totalRef.current = total;
  const runningRef = useRef(running);
  runningRef.current = running;

  // Following: the head moves as the log grows.
  useEffect(() => {
    setState((s) => (s.following && s.t !== total ? { ...s, t: total } : s));
  }, [total]);

  useEffect(() => {
    if (!state.playing || state.following) return;
    let frame = 0;
    let last = performance.now();
    const step = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      let done = false;
      setState((s) => {
        if (!s.playing || s.following) return s;
        const end = totalRef.current;
        const t = Math.min(end, s.t + dt * s.speed);
        if (t < end) return { ...s, t };
        done = true;
        return runningRef.current
          ? { ...s, t: end, following: true }
          : { ...s, t: end, playing: false };
      });
      if (!done) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [state.playing, state.following]);

  const play = useCallback(() => {
    setState((s) =>
      s.t >= totalRef.current && !runningRef.current
        ? { ...s, t: 0, playing: true, following: false }
        : { ...s, playing: true },
    );
  }, []);
  const pause = useCallback(
    () => setState((s) => ({ ...s, playing: false, following: false })),
    [],
  );
  const restart = useCallback(() => setState((s) => ({ ...s, t: 0, following: false })), []);
  const seek = useCallback(
    (t: number) =>
      setState((s) => ({ ...s, t: Math.min(Math.max(t, 0), totalRef.current), following: false })),
    [],
  );
  const setSpeed = useCallback((speed: number) => setState((s) => ({ ...s, speed })), []);
  const goLive = useCallback(
    () => setState((s) => ({ ...s, t: totalRef.current, playing: true, following: true })),
    [],
  );
  return { ...state, play, pause, restart, seek, setSpeed, goLive };
}
