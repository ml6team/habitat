import { describe, expect, it } from "vitest";
import { fold, initialReplay, reduce } from "../../src/domain/reduce";
import type { Envelope } from "../../src/domain/types";
import { sampleEnvelopes } from "./sample";

describe("B008.2 an unknown event type stops the town", () => {
  it("stops advancing and names the seq", () => {
    const envelopes = sampleEnvelopes().slice(0, 20);
    const unknown = {
      ...envelopes[19],
      seq: 20,
      payload: { type: "SomethingNew" },
    } as unknown as Envelope;
    const after = sampleEnvelopes()[20] as Envelope;
    const stopped = reduce(fold(envelopes), unknown);
    expect(stopped.error).toEqual({ seq: 20, message: expect.stringContaining("SomethingNew") });
    const later = reduce(stopped, after);
    expect(later).toEqual(stopped);
    expect(later.state.last_seq).toBe(19);
  });

  it("refuses a message that is not an envelope", () => {
    const stopped = reduce(initialReplay(), { hello: "world" } as unknown as Envelope);
    expect(stopped.error?.message).toContain("not an envelope");
    expect(stopped.applied).toBe(0);
  });
});
