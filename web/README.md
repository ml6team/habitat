# Habitat web

Two views of one record. The workbench (`/`, Cases, Agent, Decisions) shows an experiment's evidence; the map shows the organisation's floor, its processes and what its agents learn. A Next.js static export (`out/`) served by the control app; no Node at runtime.

```
npx --yes pnpm@12.8.1 install      # pinned versions, seven-day cooldown (pnpm-workspace.yaml)
npx --yes pnpm@12.8.1 build        # the atlas, the static export to out/, then the leak scan
uv run --project ../apps/control habitat replay fixtures/back-office/events.jsonl \
  --workspace fixtures/back-office --web-dir web/out     # from the repository root
```

Then open `/map` on a laptop, or `/stage` for the same view for a room.

| Script | Does |
|---|---|
| `dev` | Compiles the art, then the Next dev server; `/api` is read from a local `habitat replay` on port 8080 |
| `build` | Compiles the art, the static export, then `scripts/scan.ts` over `out/` |
| `art` | Compiles the sprite sources in `art/` into `public/art/atlas.png` and `atlas.json` (not committed) |
| `gen:api` | Regenerates `src/api/schema.ts` from the control API's OpenAPI document (via uv, or `OPENAPI_URL`) |
| `lint` | Biome, then `tsc --noEmit` |
| `test` | Vitest, the unit tests in `tests/unit/` |
| `e2e` | Playwright with the installed Chrome against `habitat replay` on the built export |

From the repository root: `make web-check` (lint, types, unit tests, build, scan), `make e2e`, `make capture`, `make stage-video`.

## Structure

Everything the page shows is derived by pure functions from the event log and the environment's declaration. React components and the Phaser scene hold no rules.

| Path | Holds |
|---|---|
| `art/` | The sprites as text (`.px`), the palette and the art guide (`ART.md`); `scripts/art.ts` compiles them |
| `src/api/` | Types generated from the control API |
| `src/domain/`, `src/replay/` | The fold of the event log (mirroring `habitat_core.state`; tests hold the two equal, the pages read control's), and the only network code: `GET` reads, and on a live run the answer to a request |
| `src/floor/`, `src/stage/` | `agentNow` (what each agent is doing, from the log) and `beatsFrom` (the cuts a replay stops at), kept from the old interface |
| `src/map/environment.ts` | What the map reads of an environment: departments, agents, the roles of people, processes |
| `src/map/floor-plan.ts`, `route.ts` | The floor plan, scaled to the organisation, and a process as stations and as a line on the floor |
| `src/map/scene.ts`, `walk.ts` | Who is where, and who is on the way: trips start at logged events and take a fixed time |
| `src/map/cases.ts`, `strip.ts`, `process-change.ts` | Cases and their outcomes, the cases board, the strip's marks, and a process as the log's changes make it |
| `src/map/moments.ts`, `sentence.ts`, `overlay.ts` | A replay's key moments and their timing, the band's sentence, name tags and the bubble |
| `src/map/camera.ts`, `picture.ts` | What the screen shows of the floor, and what to paint where from the atlas |
| `src/map/phaser/` | The only Phaser code: it paints what it is handed and reports the tiles it drew (`data-drawn`, `data-walking`) |
| `src/map/view/` | The page: the top bar, the strip, the floor's signs and tags, the band |

## Tests and fixtures

- `features/146-*.feature` hold the behaviours; `tests/unit/b146_*.test.ts` and `tests/e2e/b146_*.spec.ts` bind them.
- The browser scenarios replay recorded runs: the back office (`fixtures/back-office` in the repository root), a trial that ended no better (`tests/fixtures/stage-run/futility`), a change to a process (`tests/fixtures/process-change-run`), two journeys of the commerce demo (`tests/fixtures/journey-run`) and the library front desk (`tests/fixtures/library-run`). Every run is synthetic and says so on screen.
- Each fixture has a generator beside it (`tests/fixtures/make_*.py`), run with `uv run --project apps/control python <script>` from the repository root. Biome skips the fixture folders.
- `tests/capture/` is not a test suite: it is what `habitat capture` and `make stage-video` run.

## Capture

- `make capture LOG=<events.jsonl> WORKSPACE=<workspace>` writes stills of the close-up, the whole floor and each key moment, and a short video of the room's replay, at 1280 by 720 and 1920 by 1080, into `test-results/capture/`.
- `make stage-video RUN=<run> SECONDS=90` renders the room's replay frame by frame from the frame number (`/stage?capture=1`), so two renders of one run are the same video; it writes a `.webm` and a SHA-256 per frame beside it. `FRAMES=<n>` renders only the first frames.
