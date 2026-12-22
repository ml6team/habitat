// Scans a built export for things that must never ship (design note 008, B008.3): absolute
// home-directory paths, values of secret-looking environment variables, and API-key shapes.
// Findings never echo the leaked value.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

export interface Finding {
  readonly kind: "home-path" | "env-value" | "key-shape";
  readonly file: string;
  readonly excerpt: string;
}

export interface ScanContext {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly home: string;
}

const HOME_PATHS = [
  /\/Users\/[A-Za-z0-9._-]+\//,
  /\/home\/[a-z][a-z0-9._-]*\//,
  /[A-Z]:\\Users\\[^\\]+\\/,
];
const KEY_SHAPES = [
  /sk-[A-Za-z0-9_-]{20,}/,
  /AIza[0-9A-Za-z_-]{30,}/,
  /gh[pousr]_[A-Za-z0-9]{30,}/,
  /xox[abprs]-[A-Za-z0-9-]{10,}/,
  /AKIA[0-9A-Z]{16}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
];
const SECRET_NAME = /(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)/i;
const TEXT_FILES = /\.(html|js|mjs|css|json|txt|map|svg|xml)$/;

function files(root: string): string[] {
  return readdirSync(root).flatMap((name) => {
    const path = join(root, name);
    return statSync(path).isDirectory() ? files(path) : TEXT_FILES.test(name) ? [path] : [];
  });
}

function secretValues(context: ScanContext): string[] {
  const named = Object.entries(context.env)
    .filter(([name, value]) => SECRET_NAME.test(name) && value !== undefined && value.length >= 8)
    .map(([, value]) => value as string);
  return context.home.length > 1 ? [...named, context.home] : named;
}

export function scan(root: string, context: ScanContext): Finding[] {
  const values = secretValues(context);
  return files(root).flatMap((path) => {
    const text = readFileSync(path, "utf8");
    const file = relative(root, path);
    const found: Finding[] = [];
    const home = HOME_PATHS.map((pattern) => text.match(pattern)).find((m) => m !== null);
    if (home) found.push({ kind: "home-path", file, excerpt: `${home[0].slice(0, 7)}…` });
    if (values.some((value) => text.includes(value))) {
      found.push({ kind: "env-value", file, excerpt: "[redacted]" });
    }
    const key = KEY_SHAPES.map((pattern) => text.match(pattern)).find((m) => m !== null);
    if (key) found.push({ kind: "key-shape", file, excerpt: `${key[0].slice(0, 4)}…` });
    return found;
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const root = process.argv[2] ?? "out";
  const findings = scan(root, { env: process.env, home: homedir() });
  for (const finding of findings)
    console.error(`${finding.kind}: ${finding.file} (${finding.excerpt})`);
  if (findings.length > 0) process.exit(1);
  console.log(`scan clean: ${files(root).length} files in ${root}`);
}
