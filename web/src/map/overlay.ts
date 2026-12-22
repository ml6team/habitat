// Design note 146 §4: the words over the floor. Name tags over every figure, and a speech
// bubble in plain words for the agent in focus, from `agentNow`. Positions are art pixels. Pure.
import type { AgentNow } from "../floor/contract";
import { TILE } from "./atlas";
import type { MapEnvironment } from "./environment";
import { personName } from "./route";
import type { Figure } from "./scene";

export interface Tag {
  /** The figure's id; `agent` is whose figure it is. */
  readonly id: string;
  readonly agent: string;
  readonly kind: "agent" | "person";
  readonly name: string;
  /** The middle of the tag's edge at the figure: its lower edge over the figure's head, or its
   * upper edge at the figure's feet when `below`. */
  readonly x: number;
  readonly y: number;
  /** Under the figure: for an agent standing at a person's desk, whose head is at the desk. */
  readonly below: boolean;
}

export interface Bubble {
  readonly agent: string;
  readonly text: string;
  /** The side of the figure the bubble is on. */
  readonly side: "left" | "right";
  /** Where the bubble's pointer touches the figure. */
  readonly x: number;
  readonly y: number;
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Who a figure is, in the words on its tag. */
export function nameOf(
  figure: Pick<Figure, "agent" | "kind" | "way" | "walk">,
  environment: MapEnvironment,
  names: ReadonlyMap<string, string>,
): string {
  if (figure.kind === "agent") {
    const name = names.get(figure.agent) ?? capital(figure.agent);
    // On its way to the benches a figure is tagged by its name alone: which way it plays is
    // said once it sits down, where the two tags have room.
    return figure.way === null || figure.walk ? name : `${name}, the ${figure.way} way`;
  }
  const person = environment.people.find((p) => p.id === figure.agent);
  return capital(person ? person.role : figure.agent);
}

export function tagsOf(
  figures: readonly Figure[],
  environment: MapEnvironment,
  names: ReadonlyMap<string, string>,
): readonly Tag[] {
  return figures.map((figure) => {
    const below = figure.pose === "stand" && figure.facing === "up";
    // In the booth: the tag is over the booth, which is two tiles wide and three high.
    if (figure.pose === "inside") {
      return {
        id: figure.id,
        agent: figure.agent,
        kind: figure.kind,
        name: nameOf(figure, environment, names),
        x: (figure.tile.x + 1) * TILE,
        y: (figure.tile.y - 2) * TILE,
        below: false,
      };
    }
    return {
      id: figure.id,
      agent: figure.agent,
      kind: figure.kind,
      name: nameOf(figure, environment, names),
      x: (figure.tile.x + 0.5) * TILE,
      // A figure is two tiles high; a seated one sits lower on its tile.
      y: below
        ? (figure.tile.y + 1) * TILE - 5
        : (figure.tile.y - 1) * TILE + (figure.pose === "sit" ? 3 : 0),
      below,
    };
  });
}

/** What an agent is doing, as it would say it: `agentNow`'s words, with "you" as the person
 * the map names, since a room has no "you". An agent that is studied says so in the map's own
 * words: the lab has no runner to name (note 146, open question 2), and the map names no
 * layer. */
export function saidBy(now: AgentNow, environment: MapEnvironment): string {
  if (now.state === "studied") return "The lab studies what I got wrong";
  const first = environment.people[0];
  if (now.state !== "at_your_door" || !first) return now.words;
  const person = personName(environment, first.id);
  const asked = person.charAt(0).toLowerCase() + person.slice(1);
  return now.words.replace(/^Waiting for you/, `Waiting for ${asked}`);
}

/** The bubble of the agent in focus; on the side with more room. */
export function bubbleOf(
  figures: readonly Figure[],
  now: ReadonlyMap<string, AgentNow>,
  environment: MapEnvironment,
  agent: string | null,
  floorWidth: number,
): Bubble | null {
  // Of an agent on trial, the figure that plays the new way speaks.
  const own = figures.filter((f) => f.agent === agent && f.kind === "agent");
  const figure = own.find((f) => f.way === "new") ?? own[0];
  const state = agent ? now.get(agent) : undefined;
  // An agent that is free at its desk has nothing to say; for one on trial the two name tags
  // and the band say it.
  // Nothing shows of an agent in the sealed booth but its name.
  if (!figure || !state || state.state === "free" || state.state === "on_trial") return null;
  // Nor does an agent say what it does at its place while it is on its way there.
  if (figure.pose === "inside" || figure.walk) return null;
  const side = figure.tile.x > floorWidth / 2 ? "left" : "right";
  return {
    agent: figure.agent,
    text: saidBy(state, environment),
    side,
    x: (side === "right" ? figure.tile.x + 1 : figure.tile.x) * TILE,
    y: (figure.tile.y - 0.35) * TILE,
  };
}
