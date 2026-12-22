import { describe, expect, it } from "vitest";
import {
  AGENT_NOW_ORDER,
  BEAT_ORDER,
  DEFAULT_VOCABULARY,
  FACILITY_OF,
  LAP,
  LEARNING_PLACES,
  PLACE_OF_STATE,
  vocabularyOf,
  words,
} from "../../src/floor/contract";

// Design note 145, step 0: the shared contract's two small functions and the tables the
// tracks rely on.

describe("note 145's contract: the vocabulary", () => {
  it("is the defaults when an environment declares none", () => {
    expect(vocabularyOf(null)).toEqual(DEFAULT_VOCABULARY);
    expect(vocabularyOf({})).toEqual(DEFAULT_VOCABULARY);
  });

  it("takes the declared words, and a plural that is not given from the singular", () => {
    const found = vocabularyOf({ case: "order", source: "customer" });
    expect(found.case).toBe("order");
    expect(found.cases).toBe("orders");
    expect(found.source).toBe("customer");
    expect(found.person).toBe("person");
    expect(vocabularyOf({ case: "enquiry", cases: "enquiries" }).cases).toBe("enquiries");
  });

  it("fills a template from the vocabulary and the values, and leaves an unknown name", () => {
    const vocabulary = vocabularyOf({ case: "claim" });
    expect(words("{who} resolves {rate}% of {cases}", vocabulary, { who: "A", rate: 41 })).toBe(
      "A resolves 41% of claims",
    );
    expect(words("Working on a {case} for {nobody}", vocabulary)).toBe(
      "Working on a claim for {nobody}",
    );
  });
});

describe("note 145's contract: the tables", () => {
  it("orders the seven states and gives each a place", () => {
    expect(AGENT_NOW_ORDER).toHaveLength(7);
    expect(AGENT_NOW_ORDER[0]).toBe("at_your_door");
    expect(Object.keys(PLACE_OF_STATE).sort()).toEqual([...AGENT_NOW_ORDER].sort());
  });

  it("laps the learning places clockwise from a desk and back", () => {
    expect(LAP[0]).toBe("desk");
    expect(LAP.at(-1)).toBe("desk");
    expect(Object.keys(FACILITY_OF).sort()).toEqual([...LEARNING_PLACES].sort());
  });

  it("tells a run in ten beats", () => {
    expect(BEAT_ORDER).toHaveLength(10);
    expect(new Set(BEAT_ORDER).size).toBe(10);
  });
});
