// Design note 151 §1 and §1a: the session's lines in words and blocks (features/151-trace-voices.feature).
import { describe, expect, it } from "vitest";
import {
  argumentsWords,
  type Block,
  blocksOf,
  resultWords,
  type TraceLine,
} from "../../src/workbench/voices";
import { setting } from "./workbench-fixture";

const { names } = setting();

function line(fields: Partial<TraceLine> & Pick<TraceLine, "voice">): TraceLine {
  return { count: 1, failed: false, spans: [], ...fields };
}

function only<K extends Block["block"]>(
  blocks: readonly Block[],
  kind: K,
): Extract<Block, { block: K }>[] {
  return blocks.filter((block): block is Extract<Block, { block: K }> => block.block === kind);
}

describe("B151.1 reasoning counts", () => {
  it("shows no count without reasoning tokens, and a count with nothing to open", () => {
    const blocks = blocksOf(
      [
        line({ voice: "agent", agent: "dev", text: "Hello.", reasoning_tokens: null }),
        line({ voice: "agent", agent: "dev", text: "Found it.", reasoning_tokens: 412 }),
      ],
      names,
      "dev",
    );
    const said = only(blocks, "agent");
    expect(said[0]?.reasoning).toBeNull();
    expect(said[1]?.reasoning).toBe("Thought for 412 tokens");
  });
});

describe("B151.2 the end", () => {
  it("is said in words", () => {
    const blocks = blocksOf(
      [line({ voice: "customer", kind: "said", text: "Thanks." }), line({ voice: "end" })],
      names,
      "dev",
    );
    expect(blocks.at(-1)).toEqual({
      block: "end",
      text: `The ${names.vocabulary.source} ended the conversation`,
    });
    expect(JSON.stringify(blocks)).not.toContain("###STOP###");
  });
});

describe("B151.4 a failed tool call", () => {
  it("says it failed, with the error, and keeps its arguments and result", () => {
    const [chain] = only(
      blocksOf(
        [
          line({
            voice: "tool",
            chain: 1,
            agent: "dev",
            tool: "book_reservation",
            title: "Book a reservation",
            arguments: { cabin: "economy" },
            result: "Error: Not enough seats on flight HAT213",
            failed: true,
          }),
        ],
        names,
        "dev",
      ),
      "chain",
    );
    const hop = chain?.hops[0];
    expect(hop?.failed).toBe(true);
    expect(hop?.result).toBe("failed: Error: Not enough seats on flight HAT213");
    expect(hop?.arguments).toEqual([["cabin", "economy"]]);
    expect(hop?.full).toBe("Error: Not enough seats on flight HAT213");
  });
});

describe("B151.10 a chain", () => {
  const lines = [
    line({ voice: "customer", kind: "said", text: "Check all three airports." }),
    line({
      voice: "reasoning",
      kind: "thought",
      chain: 1,
      agent: "dev",
      text: "I will search LGA.",
      reasoning_tokens: 511,
      seconds: 28,
    }),
    line({
      voice: "tool",
      chain: 1,
      agent: "dev",
      tool: "search_direct_flight",
      arguments: { origin: "LGA" },
      result: "[]",
      seconds: 0.1,
    }),
    line({
      voice: "reasoning",
      kind: "thought",
      chain: 1,
      agent: "dev",
      text: "Now EWR.",
      reasoning_tokens: 213,
      seconds: 15,
    }),
    line({
      voice: "tool",
      chain: 1,
      agent: "dev",
      tool: "search_direct_flight",
      arguments: { origin: "EWR" },
      result: '[{"a":1},{"b":2}]',
      seconds: 0.1,
    }),
    line({
      voice: "agent",
      agent: "dev",
      text: "No direct flights.",
      reasoning_tokens: 300,
      seconds: 20,
    }),
  ];
  const blocks = blocksOf(lines, names, "dev");

  it("is one block, worked before answering, its tool calls numbered", () => {
    expect(blocks.map((block) => block.block)).toEqual(["customer", "chain", "agent"]);
    const [chain] = only(blocks, "chain");
    expect(chain?.head).toMatch(/^Dev worked before answering: 2 tool calls, 3 model calls, /);
    expect(chain?.hops.map((hop) => hop.n)).toEqual([null, 1, null, 2]);
    expect(chain?.hops.map((hop) => hop.result)).toEqual([
      null,
      "→ nothing found",
      null,
      "→ 2 found",
    ]);
  });

  it("quotes each note and says it was not said", () => {
    const [chain] = only(blocks, "chain");
    const thoughts = chain?.hops.filter((hop) => hop.voice === "reasoning") ?? [];
    expect(thoughts.map((hop) => [hop.what, hop.detail])).toEqual([
      ["Thought for 511 tokens:", "“I will search LGA.”"],
      ["Thought for 213 tokens:", "“Now EWR.”"],
    ]);
    for (const hop of thoughts) expect(hop.meta).toContain("not said to the customer");
  });

  it("says a chain with no tool call without a count of none", () => {
    const [chain] = only(
      blocksOf(
        [
          line({ voice: "reasoning", kind: "thought", chain: 1, agent: "dev", text: "Hello!" }),
          line({ voice: "agent", agent: "dev", text: "Hello." }),
        ],
        names,
        "dev",
      ),
      "chain",
    );
    expect(chain?.head).not.toContain("0 tool calls");
  });
});

describe("B151.11 unread answers", () => {
  it("are one line with their count", () => {
    const [chain] = only(
      blocksOf(
        [
          line({
            voice: "reasoning",
            kind: "unread",
            chain: 1,
            agent: "dev",
            count: 34,
            output_tokens: 69632,
          }),
        ],
        names,
        "dev",
      ),
      "chain",
    );
    expect(chain?.hops[0]?.what).toBe("34 answers in a row with no readable reply");
    expect(chain?.head).toContain("34 model calls");
  });
});

describe("B151.12 a sorting", () => {
  it("is a reasoning line that chose no process when it named no label", () => {
    const [sorted] = only(
      blocksOf(
        [
          line({
            voice: "reasoning",
            kind: "sorted",
            agent: "dev",
            reasoning_tokens: 511,
            output_tokens: 2048,
          }),
        ],
        names,
        "dev",
      ),
      "sorted",
    );
    expect(sorted?.text).toBe("Dev sorted the request: chose no process");
    expect(sorted?.meta).toContain("its answer was cut off at 2,048 tokens");
  });
});

describe("B151.13 the customer's note", () => {
  it("is labelled as its note for its next visit", () => {
    const [note] = only(
      blocksOf([line({ voice: "customer", kind: "note", text: "Address changed." })], names, "dev"),
      "customer",
    );
    expect(note?.label).toBe(`The ${names.vocabulary.source} noted, for its next visit`);
    expect(note?.note).toBe(true);
  });
});

describe("words", () => {
  it("says a result and arguments in short", () => {
    expect(resultWords("kofi_verbeek_1261")).toBe("kofi_verbeek_1261");
    expect(argumentsWords({ zip: "83702", first_name: "Kofi" })).toBe("83702, Kofi");
  });
});
