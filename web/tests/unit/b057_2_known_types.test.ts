import { describe, expect, it } from "vitest";
import { loadOpenApi } from "../../scripts/gen-api.ts";
import { KNOWN_TYPES } from "../../src/domain/reduce";

describe("B057.2 the reducer knows every event type the contract document serves", () => {
  it("equals the payload union of the envelope", () => {
    const document = loadOpenApi() as unknown as {
      components: {
        schemas: { Envelope: { properties: { payload: { oneOf: { $ref: string }[] } } } };
      };
    };
    const served = document.components.schemas.Envelope.properties.payload.oneOf
      .map((ref) => ref.$ref.split("/").at(-1))
      .sort();
    expect(Object.keys(KNOWN_TYPES).sort()).toEqual(served);
  });
});
