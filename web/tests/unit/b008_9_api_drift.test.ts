import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { generateSchema, loadOpenApi } from "../../scripts/gen-api.ts";

describe("B008.9 generated API types match the control API", () => {
  it("regenerates src/api/schema.ts without changes", async () => {
    const committed = readFileSync(new URL("../../src/api/schema.ts", import.meta.url), "utf8");
    expect(await generateSchema(loadOpenApi())).toBe(committed);
  });
});
