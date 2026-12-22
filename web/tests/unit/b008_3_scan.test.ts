import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { scan } from "../../scripts/scan.ts";

function folder(files: Record<string, string>): string {
  const root = mkdtempSync(join(tmpdir(), "habitat-scan-"));
  for (const [name, text] of Object.entries(files)) {
    mkdirSync(join(root, name, ".."), { recursive: true });
    writeFileSync(join(root, name), text);
  }
  return root;
}

describe("B008.3 the scanner finds leaks in a built export", () => {
  it("passes a clean export", () => {
    expect(
      scan(folder({ "index.html": "<html>Habitat</html>" }), { env: {}, home: "/nowhere" }),
    ).toEqual([]);
  });

  it("finds a home-directory path, an environment value and key shapes", () => {
    const fakeKey = ["sk", "abcdefghijklmnopqrstuvwx"].join("-");
    const root = folder({
      // Built from parts so this file itself never contains a home-directory path.
      "a.js": `const p = "${["", "Users", "someone", "projects"].join("/")}";`,
      "b.js": `const v = "${["tok", "planted", "value", "123456"].join("-")}";`,
      "c/d.txt": `key ${fakeKey}`,
    });
    const findings = scan(root, {
      env: { MY_TOKEN: ["tok", "planted", "value", "123456"].join("-") },
      home: "/home/nobody",
    });
    expect(findings.map((f) => f.kind).sort()).toEqual(["env-value", "home-path", "key-shape"]);
    expect(findings.every((f) => !f.excerpt.includes("planted-value"))).toBe(true);
  });
});
