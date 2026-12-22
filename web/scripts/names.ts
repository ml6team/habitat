// Design note 145 §2f (B145.36): the frontend names no example environment. Reads every name an
// example environment declares (its organisations and departments, its agents, its tools and its
// processes) from the environment's own files, and finds them in `web/src` outside fixtures and
// tests. A finding names the file and the word. Run as `node scripts/names.ts`; `make web-check`
// runs it through its Vitest binding.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

export interface NameFinding {
  readonly file: string;
  readonly line: number;
  readonly word: string;
}

/** Words an example declares that are also Habitat's own vocabulary or plain English, so they
 * name nothing of the example: each with its reason. */
export const COMMON_WORDS: Readonly<Record<string, string>> = {
  desk: "Habitat's own word: an agent's desk and your desk",
  library: "Habitat's own word: the learning place where a learner studies an agent",
  Library: "Habitat's own word: the library's sign",
  dev: "a development run (`dev` runs) in Habitat's own run kinds",
  Dev: "a development run in words",
  inform: "plain English",
  calculate: "plain English",
  grep: "a command's name",
  Journeys: "the processes' general word in Habitat's pages before note 145",
};

/** Files that keep a name for a reason other than drawing an environment: each with its reason.
 * A file here is unfinished generalisation work and listed in design note 145 ("Track B, the town"). */
export const ALLOWED_FILES: Readonly<Record<string, string>> = {
  "api/schema.ts": "generated from the control API's docstrings by `make api-types`",
  "domain/names.ts": "maps a retired environment id of recorded logs to its current one",
};

/** A line that carries this marker, with its reason, keeps a word that is not a name there
 * (a month's abbreviation that is also an agent's name). */
export const LINE_ALLOWED = /names-guard: allow \([^)]+\)/;

/** The example environments: every directory under `examples/` and `fixtures/` that declares an
 * organisation (`org.yaml`). */
export function exampleEnvironments(repo: string): string[] {
  return ["examples", "fixtures"].flatMap((top) => {
    const root = join(repo, top);
    if (!existsSync(root)) return [];
    return readdirSync(root)
      .map((name) => join(root, name))
      .filter((path) => existsSync(join(path, "org.yaml")));
  });
}

function unquoted(text: string): string {
  return text.trim().replace(/^["']|["']$/g, "");
}

const NAMED_FIELDS =
  /(?:^|[{,]\s*|\s)(id|name|title|sign|front|agent|process|organisation|pack)\s*:\s*([^,{}[\]\n#]+)/gm;
const LISTED_FIELDS = /(?:^|\s)(units|processes)\s*:\s*\[([^\]]*)\]/gm;
const AGENT_MAP = /(?:^|\s)agents\s*:\s*\{([^}]*)\}/gm;

/** The names a declaration file's fields hold. A YAML subset read by pattern, enough for the
 * declarations' shapes: scalar fields, flow lists and the environment's agent map. */
export function declaredNames(yaml: string): string[] {
  const text = yaml.replace(/(^|\s)#.*$/gm, "$1");
  const found: string[] = [];
  for (const match of text.matchAll(NAMED_FIELDS)) found.push(unquoted(match[2] ?? ""));
  for (const match of text.matchAll(LISTED_FIELDS))
    found.push(...(match[2] ?? "").split(",").map(unquoted));
  for (const match of text.matchAll(AGENT_MAP))
    for (const pair of (match[1] ?? "").split(",")) {
      const [unit, agent] = pair.split(":");
      found.push(unquoted(unit ?? ""), unquoted(agent ?? ""));
    }
  return found;
}

/** The process names of a workspace's layouts (`habitat.yaml`, `layouts: {scenarios: {...}}`). */
export function processNames(yaml: string): string[] {
  const lines = yaml.split("\n");
  const found: string[] = [];
  lines.forEach((line, index) => {
    const head = /^(\s*)(scenarios|evaluation)\s*:\s*$/.exec(line);
    if (head === null) return;
    const indent = (head[1] ?? "").length;
    let child: number | null = null;
    for (const next of lines.slice(index + 1)) {
      if (next.trim() === "") continue;
      const depth = next.length - next.trimStart().length;
      if (depth <= indent) break;
      child ??= depth;
      const key = /^\s*([A-Za-z_][\w-]*)\s*:/.exec(next);
      if (depth === child && key?.[1]) found.push(key[1]);
    }
  });
  return found;
}

function toolNames(environment: string): string[] {
  const path = [
    join(environment, "constitution", "tools.lock.json"),
    join(environment, "tools.lock.json"),
  ].find((p) => existsSync(p));
  if (path === undefined) return [];
  const lock = JSON.parse(readFileSync(path, "utf8")) as {
    departments?: Record<string, string[]>;
  };
  return Object.values(lock.departments ?? {}).flat();
}

/** Every name one example environment declares. */
export function environmentNames(environment: string): string[] {
  const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");
  const agents = join(environment, "agents");
  const agentFiles = existsSync(agents)
    ? readdirSync(agents)
        .filter((name) => name.endsWith(".yaml"))
        .map((name) => read(join(agents, name)))
    : [];
  return [
    ...declaredNames(read(join(environment, "org.yaml"))),
    ...declaredNames(read(join(environment, "processes.yaml"))),
    ...agentFiles.flatMap((text) =>
      [...text.matchAll(/^(?:id|name)\s*:\s*(.+)$/gm)].map((m) => unquoted(m[1] ?? "")),
    ),
    ...toolNames(environment),
    ...processNames(read(join(environment, "habitat.yaml"))),
  ];
}

/** The names to look for: every example's, without the common words. */
export function guardedNames(environments: readonly string[]): string[] {
  const all = new Set(environments.flatMap(environmentNames));
  return [...all].filter((name) => name.length > 1 && COMMON_WORDS[name] === undefined).sort();
}

function sources(root: string): string[] {
  return readdirSync(root).flatMap((name) => {
    const path = join(root, name);
    if (statSync(path).isDirectory())
      return /^(fixtures|tests|__tests__)$/.test(name) ? [] : sources(path);
    return /\.(ts|tsx|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

function escaped(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** The names found in the sources under `root`, file by file; `allowed` files are skipped. */
export function guard(
  root: string,
  names: readonly string[],
  allowed: Readonly<Record<string, string>> = ALLOWED_FILES,
): NameFinding[] {
  const patterns = names.map(
    (name) => [name, new RegExp(`(?<![\\w])${escaped(name)}(?![\\w])`)] as const,
  );
  return sources(root).flatMap((path) => {
    const file = relative(root, path).split("\\").join("/");
    if (allowed[file] !== undefined) return [];
    return readFileSync(path, "utf8")
      .split("\n")
      .flatMap((text, index) =>
        LINE_ALLOWED.test(text)
          ? []
          : patterns
              .filter(([, pattern]) => pattern.test(text))
              .map(([word]) => ({ file, line: index + 1, word })),
      );
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const web = join(dirname(fileURLToPath(import.meta.url)), "..");
  const findings = guard(join(web, "src"), guardedNames(exampleEnvironments(join(web, ".."))));
  for (const f of findings) console.error(`${f.file}:${f.line}: names "${f.word}"`);
  if (findings.length > 0) process.exit(1);
  console.log("no example environment is named in web/src");
}
