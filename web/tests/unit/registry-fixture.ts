// The registry fixture run, written by tests/fixtures/make_registry_run.py (design note 024).
// The registry and the episode rows come from the Python projections the control API serves,
// run once through uv (as B008.9 does), so these tests cannot drift from the API.
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type {
  Envelope,
  EpisodeArchive,
  EpisodeRow,
  Registry,
  StoredArtefact,
} from "../../src/domain/types";

const REPO = fileURLToPath(new URL("../../..", import.meta.url));
const FIXTURES = fileURLToPath(new URL("../fixtures/", import.meta.url));
const RUN = `${FIXTURES}registry-run/`;

const DUMP = [
  "import json, sys",
  "from pathlib import Path",
  "from habitat_core.jsonl import load",
  "from habitat_core.registry import registry",
  "from habitat_control.core.episodes import episodes",
  "log = load(Path(sys.argv[1]).read_text(encoding='utf-8')).log",
  "print(json.dumps({'registry': registry(log).model_dump(mode='json')," +
    " 'episodes': [row.model_dump(mode='json') for row in episodes(log)]}))",
].join("\n");

interface Projected {
  readonly registry: Registry;
  readonly episodes: EpisodeRow[];
}

let projected: Projected | null = null;

function project(): Projected {
  if (projected === null) {
    const output = execFileSync(
      "uv",
      ["run", "-q", "--project", "apps/control", "python", "-c", DUMP, `${RUN}events.jsonl`],
      { cwd: REPO, encoding: "utf8", env: { ...process.env, PYTHON_DOTENV_DISABLED: "1" } },
    );
    projected = JSON.parse(output) as Projected;
  }
  return projected;
}

/** A fresh copy each time, so a test may change it freely. */
export function fixtureRegistry(): Registry {
  return structuredClone(project().registry);
}

export function fixtureEpisodes(): EpisodeRow[] {
  return structuredClone(project().episodes);
}

export function registryEnvelopes(): Envelope[] {
  return readFileSync(`${RUN}events.jsonl`, "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function storedArtefact(id: string): StoredArtefact {
  const name = `${id.replace(/^sha256:/, "")}.json`;
  return JSON.parse(readFileSync(`${FIXTURES}artefacts/${name}`, "utf8")) as StoredArtefact;
}

export function registryArchives(): EpisodeArchive[] {
  const folder = `${RUN}trajectories/`;
  return readdirSync(folder)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => JSON.parse(readFileSync(folder + name, "utf8")) as EpisodeArchive);
}

export function archiveOf(episodeId: string): EpisodeArchive {
  const found = registryArchives().find((archive) => archive.episode_id === episodeId);
  if (found === undefined) throw new Error(`the registry fixture has no archive ${episodeId}`);
  return found;
}

/** The fixture's four contexts for Ava: the seed, A (GEPA), B (planted) and C (lessons). */
export function contexts(): { seed: string; a: string; b: string; c: string } {
  const registry = project().registry;
  const by = (improver: string) => {
    const found = registry.candidates.find((row) => row.improver === improver);
    if (found === undefined) throw new Error(`no candidate by ${improver}`);
    return found.candidate;
  };
  const seed = registry.artefacts.find((node) => node.parents.length === 0)?.id;
  if (seed === undefined) throw new Error("no seed");
  return { seed, a: by("gepa"), b: by("planted"), c: by("reflection") };
}

/** The fixture's four harness profiles for Ava (note 043): the seed, H1, H2 and H3. */
export function profiles(): { seed: string; h1: string; h2: string; h3: string } {
  const registry = project().registry;
  const seed = registry.artefacts.find(
    (node) => node.kind === "harness" && node.parents.length === 0,
  )?.id;
  if (seed === undefined) throw new Error("no harness seed");
  const proposed = registry.candidates
    .filter((row) => row.layer === "harness")
    .map((row) => row.candidate);
  const [h1, h2, h3] = proposed;
  if (h1 === undefined || h2 === undefined || h3 === undefined) {
    throw new Error("the fixture proposes three harness candidates");
  }
  return { seed, h1, h2, h3 };
}
