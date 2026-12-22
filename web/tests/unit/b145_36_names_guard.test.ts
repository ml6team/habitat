import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  ALLOWED_FILES,
  COMMON_WORDS,
  exampleEnvironments,
  guard,
  guardedNames,
} from "../../scripts/names.ts";

const WEB = join(__dirname, "..", "..");
const REPO = join(WEB, "..");

function folder(files: Record<string, string>): string {
  const root = mkdtempSync(join(tmpdir(), "habitat-names-"));
  for (const [name, text] of Object.entries(files)) {
    mkdirSync(join(root, name, ".."), { recursive: true });
    writeFileSync(join(root, name), text);
  }
  return root;
}

describe("B145.36 the frontend names no example environment", () => {
  const names = guardedNames(exampleEnvironments(REPO));

  it("reads the names from the example environments' own declarations", () => {
    const found = exampleEnvironments(REPO).map((path) => path.split(/[\\/]/).slice(-2).join("/"));
    expect(found).toEqual(
      expect.arrayContaining([
        "examples/commerce-demo",
        "fixtures/library-desk",
        "fixtures/back-office",
      ]),
    );
    // An organisation, a department (id and title), an agent (id and name), a tool, a process.
    for (const name of [
      "Kestrel Works",
      "ledger_office",
      "Ledger",
      "pell",
      "Pell",
      "match_invoice_lines",
      "change_request",
      "transfer_to_librarian",
      "Robin",
    ])
      expect(names).toContain(name);
  });

  it("fails on a declared name in a source file, naming the file and the word", () => {
    const root = folder({
      "components/Room.tsx": `export const sign = "Ledger";\n`,
      "floor/clean.ts": "export const word = 'department';\n",
    });
    expect(guard(root, names, {})).toEqual([
      { file: "components/Room.tsx", line: 1, word: "Ledger" },
    ]);
  });

  it("does not look in fixtures or tests, and passes a line that carries its reason", () => {
    const root = folder({
      "fixtures/org.ts": `export const sign = "Ledger";\n`,
      "floor/a.test.ts": `export const sign = "Ledger";\n`,
      "floor/month.ts": `const m = "Pell"; // names-guard: allow (a word, not the agent)\n`,
    });
    expect(guard(root, names, {})).toEqual([]);
  });

  it("matches whole words only, and leaves Habitat's own words alone", () => {
    const root = folder({ "a.ts": "const ledgers = 'Ledgers'; const place = 'library';\n" });
    expect(guard(root, names, {})).toEqual([]);
    expect(Object.keys(COMMON_WORDS)).toContain("library");
  });

  it("finds nothing in web/src, apart from the files it lists with their reasons", () => {
    expect(guard(join(WEB, "src"), names)).toEqual([]);
    for (const reason of Object.values(ALLOWED_FILES)) expect(reason.length).toBeGreaterThan(10);
  });
});
