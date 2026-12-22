"use client";

// The map (design note 146): the home page. One view: the strip, the floor with its signs, name
// tags and the bubble of the agent in focus, the inset, and the band with the sentence and the
// cases handled. Everything shown is derived by pure functions from the log and the
// environment's declaration.
import { useCallback, useEffect, useMemo, useState } from "react";
import { foldNow, nowOf } from "../../floor/agent-now";
import { PERSON_HEADER, TOKEN_KEY } from "../../replay/decisions";
import { mapAnswer, postMapAnswer } from "../../replay/requests";
import { namesOf } from "../../stage/beats";
import { agentHref, caseHref } from "../../workbench/address";
import type { LoopOption, LoopPick } from "../../workbench/loops";
import { TILE } from "../atlas";
import { closeUp, focusPoint, insetFrame, layoutOf, walkerPoint, wholeFloor } from "../camera";
import { boardOf, casesOf, focusOf, type Pick } from "../cases";
import { environmentOf, vocabularyFor } from "../environment";
import { floorPlan } from "../floor-plan";
import { honestyOf } from "../honesty";
import { positionOf, type Story, secondOfEvents, storyOf, timedStory } from "../moments";
import { bubbleOf, tagsOf } from "../overlay";
import type { FloorFrame } from "../phaser/FloorScene";
import { carriedDraws, caseDraws, figureDraw, floorPicture, legFills, lineStyle } from "../picture";
import { processChangesOf } from "../process-change";
import { route } from "../route";
import { sceneFrom } from "../scene";
import { sentenceOf } from "../sentence";
import { named, signsOf, stripOf, stripOnTrial } from "../strip";
import {
  barOf,
  behindMinutes,
  markAfter,
  markBefore,
  type Place,
  placeAt,
  type RunOfExperiment,
  startOf,
  type Timeline,
  type TimelineNames,
  timeAtX,
  timelineOf,
  whereWords,
} from "../timeline";
import { shownFigures, tripsOf, WALK_SECONDS, walkingAt } from "../walk";
import {
  type ExperimentClock,
  useAddress,
  useExperimentClock,
  useGlide,
  useLiveMotion,
  useReplayClock,
  useReplayLength,
  useScreen,
} from "./hooks";
import { MapCanvas } from "./MapCanvas";
import {
  Badge,
  BoardRows,
  Flag,
  Legend,
  Moments,
  Steps,
  StripBar,
  TimelineBar,
  TopBar,
  Transport,
  useWidth,
  WaitingPanel,
} from "./Parts";
import { type ExperimentRead, useExperiment } from "./use-experiment";
import { type RunData, useRun } from "./use-run";

/** An experiment replayed on the map (design note 152): its timeline, its runs, the clock and
 * where the clock stands. */
interface Replay {
  readonly timeline: Timeline;
  readonly runs: readonly RunOfExperiment[];
  readonly clock: ExperimentClock;
  readonly place: Place;
}

/** A segment as the loop dropdown names it (note 153 §1): the baseline condition, a loop by
 * its number, the final checkpoint by its own. */
function pickOf(timeline: Timeline, index: number): LoopPick {
  const segment = timeline.segments[index];
  if (!segment) return null;
  return segment.kind === "baseline" ? "baseline" : segment.loop;
}

function loopOptionsOf(timeline: Timeline): LoopOption[] {
  return [
    { pick: null, value: "", label: "All loops", short: "all loops", row: null },
    ...timeline.segments.map((segment, index): LoopOption => {
      const pick = pickOf(timeline, index);
      return {
        pick,
        value: pick === null ? "" : String(pick),
        label: segment.name,
        short: segment.name,
        row: null,
      };
    }),
  ];
}

// Reading the header's name keeps the decisions token's one home in view of this file.
void PERSON_HEADER;

const NO_STORY: Story = { moments: [], stops: [] };

function storedToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function MapView({
  data,
  room,
  reload,
  replay = null,
}: {
  readonly data: RunData;
  readonly room: boolean;
  readonly reload: () => void;
  readonly replay?: Replay | null;
}) {
  const { organisation, atlas, run, requests } = data;
  // An experiment's replay draws the run its clock stands in (note 152 §3).
  const segmentRun = replay ? (replay.runs[replay.place.segment] ?? null) : null;
  const recorded = segmentRun ? segmentRun.log : data.log;
  const screen = useScreen();
  const [address, go] = useAddress(room);
  const [picked, setPicked] = useState<Pick | null>(null);
  const [process, setProcess] = useState<string | null>(null);

  // The floor is the whole run's: who is on it does not change while a replay plays.
  const whole = useMemo(() => foldNow(recorded), [recorded]);
  const record = useMemo(() => namesOf(recorded), [recorded]);
  const names = record.agents;
  const declared = useMemo(
    () =>
      environmentOf(organisation, {
        agents: [...whole.agents].flatMap(([id, department]) =>
          department === null ? [] : [{ id, department }],
        ),
        departments: [...record.departments].map(([id, name]) => ({ id, name })),
      }),
    [organisation, whole, record],
  );
  const vocabulary = useMemo(
    () => vocabularyFor(organisation, declared.id),
    [organisation, declared],
  );
  // The floor is the declared organisation's: a change to a process moves no desk.
  const plan = useMemo(() => floorPlan(declared), [declared]);
  const picture = useMemo(() => floorPicture(plan, atlas), [plan, atlas]);
  const honesty = useMemo(() => honestyOf(run, recorded), [run, recorded]);

  // A replay's key moments, and where the replay stands (B146.19). With no clock running the
  // map shows the whole log, as a live map does.
  const story = useMemo(
    () =>
      run.mode === "live" || replay !== null
        ? NO_STORY
        : storyOf(recorded, declared, vocabulary, names),
    [run.mode, replay, recorded, declared, vocabulary, names],
  );
  const seconds = useReplayLength();
  const timed = useMemo(() => timedStory(story, seconds), [story, seconds]);
  const clock = useReplayClock(room && story.stops.length > 0, timed.total);
  const position = useMemo(
    () => (clock.t === null ? null : positionOf(recorded, story, timed, clock.t)),
    [clock.t, recorded, story, timed],
  );
  const applied = replay ? replay.place.applied : (position?.applied ?? recorded.length);
  const log = useMemo(
    () => (applied >= recorded.length ? recorded : recorded.slice(0, applied)),
    [recorded, applied],
  );
  // With no clock running a replay stands at its end: its last moment is the one it is at.
  const ended = replay
    ? replay.clock.t >= replay.timeline.total
    : position
      ? position.ended
      : story.stops.length > 0;
  // An experiment's mark the clock has reached in the run it stands in (note 152 §2).
  const reached = replay ? (replay.timeline.marks[replay.place.mark] ?? null) : null;
  const mark = reached && reached.segment === replay?.place.segment ? reached : null;
  const following = replay?.clock.following ?? false;
  const replaying = replay !== null;
  const stop = position
    ? position.stop >= 0
      ? (story.stops[position.stop] ?? null)
      : null
    : (story.stops.at(-1) ?? null);

  // B146.18: the processes as the log's changes have made them by now.
  const { environment, changes } = useMemo(() => processChangesOf(log, declared), [log, declared]);
  const fold = useMemo(() => foldNow(log), [log]);
  const now = useMemo(() => nowOf(fold, vocabulary), [fold, vocabulary]);
  const scene = useMemo(() => sceneFrom(plan, environment, now), [plan, environment, now]);

  // Motion (B146.13, B146.19): a figure walks when a logged event changes its place, on the
  // replay's own clock while it plays and on the wall clock as a live run's events arrive.
  // While the clock stands still (paused, held at a second, moved to a moment) nobody walks.
  const trips = useMemo(
    () => tripsOf(recorded, plan, declared, vocabulary),
    [recorded, plan, declared, vocabulary],
  );
  // At the head of a running experiment its events walk as they arrive, as a live map's do.
  const liveMotion = run.mode === "live" && (replay === null || following);
  const live = useLiveMotion(liveMotion, recorded.length, 2 * WALK_SECONDS);
  const replaySecondOf = useMemo(() => {
    const known = new Map<number, number>();
    return (count: number): number => {
      const found = known.get(count) ?? secondOfEvents(recorded, story, timed, count);
      known.set(count, found);
      return found;
    };
  }, [recorded, story, timed]);
  const segmentTimes = replay ? replay.timeline.times[replay.place.segment] : undefined;
  const scheduleSecondOf = useCallback(
    (count: number): number => segmentTimes?.[count - 1] ?? 0,
    [segmentTimes],
  );
  const motionT = liveMotion
    ? live.t
    : replay
      ? replay.clock.playing
        ? replay.clock.t
        : null
      : clock.playing || clock.capture
        ? clock.t
        : null;
  const secondOf = liveMotion ? live.secondOf : replay ? scheduleSecondOf : replaySecondOf;
  const walking = useMemo(
    () => (motionT === null ? new Map() : walkingAt(trips, secondOf, applied, motionT)),
    [motionT, trips, secondOf, applied],
  );
  const figures = useMemo(() => shownFigures(scene.figures, walking), [scene, walking]);
  const cases = useMemo(() => casesOf(log, environment), [log, environment]);
  const board = useMemo(() => boardOf(log, environment), [log, environment]);
  const said = useMemo(
    () => sentenceOf(log, environment, now, vocabulary, names),
    [log, environment, now, vocabulary, names],
  );

  // The case in focus: the picked one, else the one that last moved (B146.10). A process chosen
  // in the top bar shows its latest case, or the process alone when it has none yet.
  // An address may name a case or an agent (design note 147 §1, "Show on the map"): a case by
  // its key in the run or by the map's own id.
  const addressed = useMemo((): Pick | null => {
    const found = address.case
      ? cases.find((c) => c.key === address.case || c.id === address.case)
      : undefined;
    if (found) return { case: found.id };
    if (address.agent) return { agent: address.agent };
    return address.zone ? { zone: address.zone } : null;
  }, [address, cases]);
  const pick: Pick | null = picked ?? addressed;
  const focus = useMemo(() => {
    if (process !== null && pick === null) {
      const own = cases.filter((c) => c.process === process);
      return own.length > 0 ? focusOf(own, null) : null;
    }
    return focusOf(cases, pick);
  }, [cases, pick, process]);

  // Who the camera stays with when nothing is picked: whoever waits for a person, else the
  // agent that is learning (on trial, under seal, studied: that happens in the lab), else the
  // agent that has the case in focus.
  const learning = useMemo(
    () =>
      [...now.values()].find((n) => n.state === "on_trial") ??
      [...now.values()].find((n) => n.state === "sealed") ??
      [...now.values()].find((n) => n.state === "studied") ??
      null,
    [now],
  );
  // B146.14: while an agent is on trial and nothing is picked, the strip shows the process that
  // agent has a step in, that step on trial.
  const strip = useMemo(() => {
    const trial =
      pick === null && process === null && learning?.state === "on_trial"
        ? stripOnTrial(environment, learning.agent)
        : null;
    if (trial) return trial;
    const shown = focus?.process ?? process ?? environment.processes[0]?.id ?? null;
    return stripOf(environment, focus, process, shown ? (changes.get(shown) ?? null) : null);
  }, [environment, changes, focus, process, pick, learning]);
  const onTrial = scene.figures.some((f) => f.way !== null);
  const signs = useMemo(
    () => signsOf(plan, environment, strip, { trial: onTrial }),
    [plan, environment, strip, onTrial],
  );
  const ofCase =
    focus?.request != null
      ? [...now.values()].find((n) => n.request === focus.request)?.agent
      : focus?.at.agent;
  const agentInFocus =
    pick?.agent ?? (pick ? ofCase : (said.waiting[0]?.agent ?? learning?.agent ?? ofCase)) ?? null;
  // At a key moment of a replay the camera goes where that moment happens.
  const focusZone =
    pick?.zone ??
    (pick === null && !ended ? (stop?.zone ?? mark?.zone) : null) ??
    scene.figures.find((f) => f.agent === agentInFocus)?.zone ??
    (focus?.at.person ? `person:${focus.at.person}` : null) ??
    (focus?.at.department ? `department:${focus.at.department}` : null) ??
    strip.stations[0]?.zone ??
    null;

  const layout = useMemo(
    () => (screen ? layoutOf(plan, screen, address.mode, room, replaying) : null),
    [plan, screen, address.mode, room, replaying],
  );
  const canvas = useMemo(
    () => (screen && layout ? { width: screen.width, height: layout.map.height } : null),
    [screen, layout],
  );
  const target = useMemo(() => {
    if (!layout || !canvas) return null;
    if (layout.mode === "whole") return wholeFloor(plan, canvas, layout.scale);
    // The camera stays with whoever is on the way to where it looks: the agent in focus,
    // else the first figure walking into the zone in focus.
    const walker =
      figures.find((f) => f.walk && f.agent === agentInFocus) ??
      figures.find((f) => f.walk && f.zone === focusZone);
    return closeUp(
      plan,
      canvas,
      layout.scale,
      walker ? walkerPoint(walker.tile) : focusPoint(plan, focusZone),
    );
  }, [plan, layout, canvas, focusZone, figures, agentInFocus]);
  const view = useGlide(target, clock.capture ? clock.t : null);

  const frame = useMemo((): FloorFrame | null => {
    if (!layout || !canvas || !view || !target) return null;
    // An agent in the sealed booth is not drawn: the booth is.
    const drawn = figures
      .filter((figure) => figure.pose !== "inside")
      .map((figure) => ({ id: figure.id, draw: figureDraw(figure, atlas) }));
    const legs = strip.process ? route(plan, strip.process) : [];
    // A person's leg is painted over the agents' legs, so the way to a person reads as one line.
    const change = strip.process ? (changes.get(strip.process.id) ?? null) : null;
    const fills = legs.flatMap((leg, order) =>
      legFills(leg, lineStyle(leg, change), leg.kind === "person" ? legs.length + order : order),
    );
    // The inset: the whole floor in the corner of the close-up.
    const wide = Math.round(220 + ((layout.unit - 0.64) / 0.36) * 80);
    const gap = Math.round(24 * layout.unit);
    const high = Math.round((wide * plan.height) / plan.width);
    return {
      floor: JSON.stringify(plan),
      picture,
      figures: drawn,
      draws: [...caseDraws(plan, cases, figures, atlas), ...carriedDraws(figures)],
      fills,
      view,
      walking: walking.size > 0,
      inset:
        layout.mode === "close"
          ? {
              left: canvas.width - gap - wide,
              top: canvas.height - gap - high,
              width: wide,
              height: high,
              zoom: wide / (plan.width * TILE),
            }
          : null,
    };
  }, [layout, canvas, view, target, figures, walking, atlas, strip, plan, picture, cases, changes]);

  const onAnswer = useCallback(
    async (approve: boolean, typed: string | null): Promise<string | null> => {
      const first = said.waiting[0];
      const row = requests?.requests.find((r) => r.seq === first?.request);
      const answer = row ? mapAnswer(row.reason, approve) : null;
      const token = typed ?? storedToken();
      if (!first || !answer || !token || !requests?.run)
        return "this request cannot be answered here";
      const sent = await postMapAnswer(requests.run, first.request, answer, token);
      if (!sent.ok) return sent.message;
      try {
        window.sessionStorage.setItem(TOKEN_KEY, token);
      } catch {
        // The answer went through; the token is asked for again next time.
      }
      reload();
      return null;
    },
    [said.waiting, requests, reload],
  );

  // The experiment's bar, as wide as the band lays it out (note 152 §2).
  const [barHolder, barWidth] = useWidth();
  const bar = useMemo(
    () => (replay && barWidth > 0 ? barOf(replay.timeline, barWidth, replay.place) : null),
    [replay, barWidth],
  );

  // For a room the replay starts by itself; until it has, nothing of the run's end is shown.
  const starting = room && story.stops.length > 0 && clock.t === null;
  if (!screen || !layout || !canvas || !view || !frame || starting) {
    return <p className="map-note">Loading the map.</p>;
  }

  const X = (x: number) => (x - view.x) * view.scale;
  const Y = (y: number) => (y - view.y) * view.scale;
  const seen = (x: number, y: number) =>
    x > -40 && x < canvas.width + 40 && y > 0 && y < canvas.height + 8;
  const scale = layout.scale;
  const tags = tagsOf(figures, environment, names);
  const bubble = bubbleOf(figures, now, environment, agentInFocus, plan.width);
  const firstWaiting = said.waiting[0];
  const row = requests?.requests.find((r) => r.seq === firstWaiting?.request);
  // A request seen while scrubbed back is history: answering is offered only at the head.
  const atHead = replay === null || following || ended;
  const canAct =
    atHead && honesty.mode === "Live" && requests?.enabled === true && row !== undefined;
  const answer = row ? mapAnswer(row.reason, true) : null;
  const labels: readonly [string, string] | null =
    canAct && answer
      ? answer.kind === "review"
        ? ["Approve", "Send back"]
        : ["Approve", "Refuse"]
      : null;
  const shownStations = named(
    strip.stations,
    (agent) => names.get(agent) ?? agent.charAt(0).toUpperCase() + agent.slice(1),
  );
  // The sentence changes only at a key moment: a replay says its moment's. At its end the
  // last moment's sentence stands, unless somebody waits for a person now: then the log's own
  // sentence says so.
  const moment = stop ? (story.moments[stop.moment] ?? null) : null;
  const markSentence = stop?.sentence ?? mark?.sentence ?? null;
  const ofMoment = markSentence !== null && !(ended && said.waiting.length > 0);
  const sentence = ofMoment && markSentence !== null ? markSentence : said.sentence;
  const trialDetail =
    moment?.kind === "trial" && board.kind === "trial"
      ? `${board.decided} of ${board.size} decided`
      : null;
  // For a room nothing can be answered: what is asked is a line beside the sentence, and the
  // band keeps its width for the moments.
  const detail =
    (ofMoment ? trialDetail : said.detail) ?? (room ? (said.waiting[0]?.what ?? null) : null);
  const currentMoment = stop ? stop.moment : -1;
  const seekTo = (index: number) => {
    const first = story.stops.findIndex((s) => s.moment === index);
    const slot = timed.slots.find((s) => s.beat === first);
    if (slot) {
      setPicked(null);
      clock.seek(slot.at);
    }
  };
  const inset = frame.inset;
  const framed = insetFrame(plan, canvas, view);
  const label = `The floor of ${environment.name || "the organisation"}: ${environment.departments
    .map((d) => d.name)
    .join(", ")}.`;

  return (
    <div
      className={`page ${layout.mode}${room ? " room" : ""}`}
      data-testid="map"
      data-mode={layout.mode}
      data-scale={scale}
      data-stop={position ? position.stop : undefined}
      data-clock={clock.capture && clock.t !== null ? clock.t.toFixed(3) : undefined}
      data-total={clock.capture ? timed.total.toFixed(3) : undefined}
      data-moment={moment?.kind}
      data-focus-case={focus?.key}
      data-segment={replay?.place.segment}
      data-applied={replay?.place.applied}
      data-mark={replay ? mark?.kind : undefined}
      data-t={replay ? replay.clock.t.toFixed(2) : undefined}
      data-playing={replay ? String(replay.clock.playing && !following) : undefined}
      data-following={replay ? String(following) : undefined}
      style={
        {
          "--u": layout.unit,
          "--bar": `${layout.bar}px`,
          "--strip": `${layout.strip}px`,
          "--map": `${layout.map.height}px`,
          "--tag": `${Math.min(7.3 * scale, 30)}px`,
          "--sign": `${Math.min(8.6 * scale, 36)}px`,
          "--bub": `${Math.min(8.6 * scale, 34)}px`,
        } as React.CSSProperties
      }
    >
      {room ? null : (
        <TopBar
          environment={environment.name}
          processes={environment.processes}
          process={strip.process?.id ?? null}
          onProcess={(id) => {
            setPicked(null);
            setProcess(id);
            go({ mode: address.mode, zone: null });
          }}
          loops={
            replay
              ? {
                  options: loopOptionsOf(replay.timeline),
                  value: pickOf(replay.timeline, replay.place.segment),
                  onPick: (pick) => {
                    if (pick === null) return;
                    const index = replay.timeline.segments.findIndex(
                      (_, i) => pickOf(replay.timeline, i) === pick,
                    );
                    if (index >= 0) replay.clock.seek(startOf(replay.timeline, index));
                  },
                }
              : null
          }
        />
      )}
      {layout.strip > 0 ? (
        <div className="stripwrap">
          <StripBar
            stations={shownStations}
            onPick={
              room
                ? null
                : (zone) => {
                    setPicked(null);
                    go({ mode: "close", zone });
                  }
            }
          />
        </div>
      ) : null}

      <div className="floor">
        <MapCanvas atlas={atlas} frame={frame} label={label} />
        <div className="over">
          {layout.mode === "whole" && !room
            ? plan.zones.map((zone) => {
                const sign = signs.find((s) => s.zone === zone.id);
                return (
                  <button
                    key={zone.id}
                    type="button"
                    className="zone-hit"
                    data-zone={zone.id}
                    aria-label={`Zoom in on ${sign?.name ?? "this zone"}`}
                    style={{
                      left: X(zone.rect.x * TILE),
                      top: Y(zone.rect.y * TILE),
                      width: zone.rect.w * TILE * view.scale,
                      height: zone.rect.h * TILE * view.scale,
                    }}
                    onClick={() => {
                      setPicked(null);
                      go({ mode: "close", zone: zone.id });
                    }}
                  />
                );
              })
            : null}
          {signs.map((sign) => {
            const x = X(sign.tile.x * TILE - 3);
            const y = Y(sign.tile.y * TILE + 1);
            if (!seen(x, y) || y > canvas.height - 20) return null;
            return (
              <div
                key={sign.zone}
                className={`sign st-${sign.state} ${sign.kind}`}
                data-sign={sign.zone}
                data-state={sign.state}
                style={{ left: x, top: y }}
              >
                <Badge numbers={sign.numbers} state={sign.state} />
                {sign.name}
                <Flag state={sign.state} lab={sign.kind === "lab"} />
              </div>
            );
          })}
          {tags.map((tag) => {
            const x = X(tag.x);
            const y = Y(tag.y);
            if (!seen(x, y) || (!tag.below && y < 20) || (tag.below && y > canvas.height - 24))
              return null;
            // An agent's name tag opens that agent (design note 147 §1); for a room it is a word.
            return room || tag.kind === "person" ? (
              <div
                key={tag.id}
                className={`tag ${tag.kind}${tag.below ? " below" : ""}`}
                data-tag={tag.id}
                style={{ left: x, top: y }}
              >
                {tag.name}
              </div>
            ) : (
              <a
                key={tag.id}
                className={`tag ${tag.kind}${tag.below ? " below" : ""}`}
                data-tag={tag.id}
                aria-current={tag.agent === agentInFocus ? "true" : undefined}
                style={{ left: x, top: y }}
                href={agentHref(tag.agent)}
              >
                {tag.name}
              </a>
            );
          })}
          {bubble && seen(X(bubble.x), Y(bubble.y)) ? (
            <div
              className={`bubble ${bubble.side}`}
              data-testid="bubble"
              style={{ left: X(bubble.x), top: Y(bubble.y) }}
            >
              {bubble.text}
            </div>
          ) : null}
          <p className={`mode ${honesty.mode === "Live" ? "live" : "replay"}`} data-testid="mode">
            <b>{honesty.mode}</b>
            {honesty.label ? <span data-testid="honesty">{honesty.label}</span> : null}
          </p>
          {inset && room ? (
            <div
              className="mini"
              data-testid="inset"
              style={{ left: inset.left, top: inset.top, width: inset.width, height: inset.height }}
            >
              <i
                style={{
                  left: `${framed.left * 100}%`,
                  top: `${framed.top * 100}%`,
                  width: `${framed.width * 100}%`,
                  height: `${framed.height * 100}%`,
                }}
              />
              <b>Whole floor</b>
            </div>
          ) : null}
          {inset && !room ? (
            <button
              type="button"
              className="mini"
              data-testid="inset"
              style={{ left: inset.left, top: inset.top, width: inset.width, height: inset.height }}
              onClick={() => {
                setPicked(null);
                go({ mode: "whole", zone: null });
              }}
            >
              <i
                style={{
                  left: `${framed.left * 100}%`,
                  top: `${framed.top * 100}%`,
                  width: `${framed.width * 100}%`,
                  height: `${framed.height * 100}%`,
                }}
              />
              <b>Whole floor</b>
            </button>
          ) : null}
        </div>
      </div>

      <footer
        className={`band${firstWaiting && !room ? " asks" : ""}${story.moments.length > 0 ? " story" : ""}${replay ? " replaying" : ""}`}
      >
        <div className="say">
          <h1 data-testid="sentence">{sentence}</h1>
          {detail ? <p className="sub">{detail}</p> : null}
          {story.moments.length > 0 ? (
            <Moments
              moments={story.moments}
              current={currentMoment}
              playing={clock.playing}
              onPlay={room ? null : clock.play}
              onPause={clock.pause}
              onSeek={room ? null : seekTo}
            />
          ) : null}
        </div>
        <div className="panel">
          {room ? null : firstWaiting ? (
            <WaitingPanel
              waiting={firstWaiting}
              more={said.waiting.length - 1}
              labels={labels}
              onAnswer={onAnswer}
              needsToken={labels !== null && storedToken() === null}
            />
          ) : board.kind === "trial" ? null : layout.mode === "whole" ? (
            <Steps stations={shownStations} />
          ) : (
            <Legend vocabulary={vocabulary} />
          )}
        </div>
        <BoardRows
          board={board}
          vocabulary={vocabulary}
          hrefOf={
            room
              ? null
              : (cell) =>
                  cell.key === null
                    ? null
                    : caseHref({
                        run: segmentRun?.run ?? run.run?.run_id ?? null,
                        case: cell.key,
                      })
          }
        />
        {replay ? (
          <div className="xp-replay" data-testid="replay">
            <Transport
              playing={replay.clock.playing && !following}
              speed={replay.clock.speed}
              where={whereWords(replay.timeline, replay.runs, replay.place)}
              following={following}
              running={replay.runs.some((r) => r.running)}
              behind={behindMinutes(replay.timeline, replay.runs, replay.place)}
              onRestart={replay.clock.restart}
              onPrevious={() => replay.clock.seek(markBefore(replay.timeline, replay.clock.t))}
              onNext={
                markAfter(replay.timeline, replay.clock.t) === null
                  ? null
                  : () => {
                      const next = markAfter(replay.timeline, replay.clock.t);
                      if (next !== null) replay.clock.seek(next);
                    }
              }
              onPlay={replay.clock.play}
              onPause={replay.clock.pause}
              onSpeed={replay.clock.setSpeed}
              onLive={replay.clock.goLive}
            />
            <TimelineBar
              holder={barHolder}
              bar={bar}
              segments={replay.timeline.segments}
              where={whereWords(replay.timeline, replay.runs, replay.place)}
              total={replay.timeline.total}
              t={replay.clock.t}
              onSeek={(x) => {
                if (bar) replay.clock.seek(timeAtX(replay.timeline, bar, x));
              }}
            />
          </div>
        ) : null}
      </footer>

      {/* What the canvas draws, in words: who is where (the map's text alternative). */}
      <ul className="sr" data-testid="figures">
        {scene.figures.map((figure) => (
          <li
            key={figure.id}
            data-figure={figure.id}
            data-kind={figure.kind}
            data-zone={figure.zone}
            data-pose={figure.pose}
            data-tile={`${figure.tile.x},${figure.tile.y}`}
          >
            {tags.find((t) => t.id === figure.id)?.name} is in{" "}
            {signs.find((s) => s.zone === figure.zone)?.name}.
          </li>
        ))}
      </ul>
    </div>
  );
}

function capitalised(id: string): string {
  return id.charAt(0).toUpperCase() + id.slice(1);
}

const ARROWS_IGNORE = "input, select, textarea, button[aria-expanded='true'], [contenteditable]";

/** The map replaying an experiment (design note 152): the timeline from its runs, its clock,
 * and the arrow keys stepping its marks. */
function ExperimentMap({
  data,
  reload,
  read,
}: {
  readonly data: RunData;
  readonly reload: () => void;
  readonly read: Extract<ExperimentRead, { status: "ready" }>;
}) {
  const names = useMemo((): TimelineNames => {
    const environment = environmentOf(data.organisation);
    const vocabulary = vocabularyFor(data.organisation, environment.id);
    const recordNames = namesOf(read.runs[0]?.log ?? []);
    return {
      agent: (id) => read.agents.get(id) ?? recordNames.agents.get(id) ?? capitalised(id),
      department: (id) =>
        environment.departments.find((d) => d.id === id)?.name ??
        recordNames.departments.get(id) ??
        capitalised(id),
      case: vocabulary.case,
    };
  }, [data.organisation, read]);
  const timeline = useMemo(() => timelineOf(read.runs, names), [read.runs, names]);
  const clock = useExperimentClock(
    timeline.total,
    read.runs.some((r) => r.running),
  );
  const place = useMemo(() => placeAt(timeline, clock.t), [timeline, clock.t]);

  // B152.10: on /map the left and right arrows step the marks; not with a modifier held, nor
  // while focus is in a field or an open list.
  const { seek, t } = clock;
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const target = event.target as Element | null;
      if (target?.closest?.(ARROWS_IGNORE)) return;
      const to = event.key === "ArrowLeft" ? markBefore(timeline, t) : markAfter(timeline, t);
      if (to === null) return;
      event.preventDefault();
      seek(to);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [timeline, t, seek]);

  const replay = useMemo(
    () => ({ timeline, runs: read.runs, clock, place }),
    [timeline, read.runs, clock, place],
  );
  return <MapView data={data} room={false} reload={reload} replay={replay} />;
}

export function MapPage({ room = false }: { readonly room?: boolean }) {
  const loaded = useRun();
  const ready = loaded.status === "ready";
  const live = ready && loaded.data.run.mode === "live";
  const experiment = useExperiment(ready && !room, live);
  if (loaded.status === "loading") return <p className="map-note">Loading the map.</p>;
  if (loaded.status === "failed") {
    return (
      <p className="map-note" role="alert">
        The map could not load: {loaded.message}. Check that the server is running, then reload.
      </p>
    );
  }
  if (!room && experiment.status === "loading") return <p className="map-note">Loading the map.</p>;
  if (!room && experiment.status === "ready")
    return <ExperimentMap data={loaded.data} reload={loaded.reload} read={experiment} />;
  return <MapView data={loaded.data} room={room} reload={loaded.reload} />;
}
