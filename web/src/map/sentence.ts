// Design note 146 §5: the band's one sentence. What is happening now, in plain words, at most
// 14 words, from the log; and what waits for a person. No run id, count of events, profile,
// digest or layer id (B146.2). Pure.
import type { Envelope } from "../domain/types";
import { article } from "../floor/agent-now";
import type { AgentNow, Vocabulary } from "../floor/contract";
import { boardOf, casesOf, focusOf } from "./cases";
import type { MapEnvironment } from "./environment";
import { personName } from "./route";

export interface Waiting {
  readonly agent: string;
  /** The person asked: their name, else the environment's word for them. */
  readonly person: string;
  /** What is asked, in the record's words. */
  readonly what: string;
  readonly request: number;
}

export interface Said {
  readonly sentence: string;
  /** A second, smaller line: how far a trial is. */
  readonly detail: string | null;
  readonly waiting: readonly Waiting[];
}

export const SENTENCE_WORDS = 14;

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function sentenceOf(
  log: readonly Envelope[],
  environment: MapEnvironment,
  now: ReadonlyMap<string, AgentNow>,
  vocabulary: Vocabulary,
  names: ReadonlyMap<string, string>,
): Said {
  const name = (agent: string) => names.get(agent) ?? capital(agent);
  const states = [...now.values()];
  const first = environment.people[0];
  const person = first ? personName(environment, first.id) : `The ${vocabulary.person}`;
  // Inside a sentence "The controller" reads "the controller"; a name stays as it is.
  const asked = person.charAt(0).toLowerCase() + person.slice(1);
  const waiting: Waiting[] = states
    .filter((n) => n.state === "at_your_door")
    .map((n) => ({ agent: n.agent, person, what: n.what ?? "", request: n.request ?? 0 }))
    .sort((a, b) => a.request - b.request);

  const [one, two] = waiting;
  if (one) {
    const who =
      waiting.length === 1
        ? `${name(one.agent)} waits`
        : waiting.length === 2 && two
          ? `${name(one.agent)} and ${name(two.agent)} wait`
          : `${waiting.length} ${vocabulary.agent}s wait`;
    return { sentence: `${who} for ${asked}.`, detail: null, waiting };
  }
  const trial = states.find((n) => n.state === "on_trial");
  if (trial) {
    const board = boardOf(log, environment);
    return {
      sentence: `Active lab: ${name(trial.agent)}'s old and new way get the same fresh ${vocabulary.cases}.`,
      detail: board.kind === "trial" ? `${board.decided} of ${board.size} decided` : null,
      waiting,
    };
  }
  const sealed = states.find((n) => n.state === "sealed");
  if (sealed) {
    return {
      sentence: `${name(sealed.agent)} is graded where no learner can look.`,
      detail: null,
      waiting,
    };
  }
  const studied = states.find((n) => n.state === "studied");
  if (studied) {
    return {
      sentence: `A ${vocabulary.change} is being written for ${name(studied.agent)}.`,
      detail: null,
      waiting,
    };
  }
  const focus = focusOf(casesOf(log, environment), null);
  const step = focus?.steps.find((s) => s.status === "working");
  if (focus && step?.agent) {
    const department = environment.departments.find((d) => d.id === step.department)?.name;
    const where = department ? ` in ${department}` : "";
    return {
      sentence: `${name(step.agent)} is working on ${article(vocabulary.case)}${where}.`,
      detail: null,
      waiting,
    };
  }
  const count = states.length;
  if (count === 0) return { sentence: "Nobody is on the floor yet.", detail: null, waiting };
  const agents =
    count === 1
      ? `1 ${vocabulary.agent} is at its desk`
      : `${count} ${vocabulary.agent}s are at their desks`;
  return { sentence: `${agents}. Nothing is waiting.`, detail: null, waiting };
}
