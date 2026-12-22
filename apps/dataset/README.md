# habitat-dataset

The dataset the learning agents query: one environment's record read through the contract's views (`cases`, `steps`, `spans`, `outcomes`, `organisation`, `changes`, `interactions`) by three read-only MCP servers, the `memory` server that holds what the harness remembers, and the loader that brings in the traces of a deployment the harness was not built on through an adapter. It depends on nothing of control or the lab (an import contract holds it), so it runs against an export alone.

- `habitat_dataset.core`: pure, enforced by import-linter. `index` (an episode's archive and its place give the interactions' rows), `query` (a query is one SELECT), `filters` (the filters every tool takes), `measure` (the measures, and small groups left out), `readers` (the closed set of formats: jsonl, json, csv, parquet through the shell, otlp-json), `adapters` (an adapter's manifest, its streams, keys and groups), `interchange` (the items an adapter returns, checked), `derive` (items and settings as cases, steps, spans, hand-overs, outcomes and interactions, with ids minted from a load's key), `report` (a try's or load's blocking checks and advisory findings), `loads` (a load spec, its key and its run), `tools` (the three reading servers' tools), `memory` (the `memory` server's tools, its requests and their checks).
- `habitat_dataset.shell`: `authoring` (try, save and propose an adapter against a staged source, the case-data screen, the intake on Postgres), `adapters_server` (the `adapters` server), `approval` (a load's adapters: shipped, or approved in this environment), `db` (one address, read-only transactions with a time limit and a row limit), `reading` (the tools' answers), `memory` (the `memory` server's answers), `index` (the index filled from the record), `server` (the MCP servers), `stage` (files read into `intake`), `adapters` (an adapter's directory, the shipped adapters of the repository's `adapters/`, run in process, and the fixture check), `load` (the loader and the index's writer).

Each server is one process on one database address. No tool takes a workspace or an environment: the address decides both.

The `memory` server (B159.57, B159.71, B159.86) runs at the tracker's address and has three addresses of its own. `/mcp` offers `read(bank, search, about, limit)` alone, for the banks `agent` and `precedents`. `/mcp/tracker` offers all five tools and is given to the tracker agent only: `read`, `remember(bank, entry, content, about, from_record)`, `edit(bank, entry, content, about)`, `index(experiment_run, loop)` and `report(scope)`. `/mcp/lab` offers `read` alone for every bank and is given to the lab agent only (B159.86): the `lab_agent` bank is read there and at the writing address, and refused at `/mcp`. A bank is `agent`, `precedents` or `lab_agent`. An entry is never changed: `remember` adds version 1, `edit` a new version, and `read` returns the newest. `report` returns the completion rate, wall time, tokens and hand-overs of a scope (any of experiment, experiment_run, loop, department, agent) per partition, computed by the measures of `metrics`. No tool runs a query of the caller's.

```
uv run pytest                                   # offline suite
uv run pytest -m docker                         # with a throwaway Postgres (Docker)
HABITAT_DATABASE_URL=postgresql://<reader>@<host>/<database> \
HABITAT_DATABASE_PASSWORD_FILE=<file> \
  uv run habitat-dataset serve traces --port 8080   # or interactions, metrics (the measurer's address), memory (the tracker's)
HABITAT_DATABASE_URL=postgresql://<control>@<host>/<database> \
HABITAT_DATABASE_PASSWORD_FILE=<file> \
  uv run habitat-dataset load ../../fixtures/exports/support-desk
HABITAT_DATABASE_URL=postgresql://<control>@<host>/<database> \
HABITAT_DATABASE_PASSWORD_FILE=<file> \
  uv run habitat-dataset stage langfuse-2026-11 <export directory or files>
HABITAT_DATABASE_URL=postgresql://<control>@<host>/<database> \
HABITAT_DATABASE_PASSWORD_FILE=<file> \
  uv run habitat-dataset load --spec <workspace>/constitution/loads/<name>.yaml
HABITAT_DATABASE_URL=postgresql://<intake>@<host>/<database> \
HABITAT_DATABASE_PASSWORD_FILE=<file> HABITAT_SANDBOX_URL=http://<sandbox pool> \
  uv run habitat-dataset serve adapters --port 8080   # or: sources, profile, sample, adapters try|propose
```

`stage SOURCE PATH...` reads a one-time export's files into the environment's `intake` schema with the five readers (jsonl, json, csv, parquet, otlp-json), and refuses a source with a file in any other format. Once staged, the files may be deleted. `load --spec` writes a load spec (design note 163 §8) as the run `load-<name>-<key12>` through the adapters it names. The load is `loading`, then `complete` and superseding the spec's earlier load, or `failed` with its report; the analysis views read only complete loads that nothing supersedes. A case keeps its partition in every load, and only new cases are drawn. Loading the same spec, sources and adapters again adds nothing. A spec may name a shipped adapter, or an agent's version a person approved in this environment (the run `intake`'s `AdapterApproved`, B163.8, B163.9); anything else is refused before a row is written.

The `adapters` server (design note 163 §7) runs at the environment's intake address, behind the gateway's target `adapters` that only the intake key reaches. Its tools are `contract`, `sources`, `profile`, `sample`, `try`, `save` and `propose`; the CLI's `contract`, `sources`, `profile`, `sample` and `adapters try DIRECTORY | propose NAME@VERSION` answer the same, as JSON. A try saves the version and plays it on 200 groups of a source, or on its fixture, and writes no other row (B163.28). A proposal is screened for the source's own values in the fixture and in `adapter.py` (B163.7), its fixture checked, then it plays over the whole source; a passing report is stored in `intake.reports` and control lists it at the person's desk. An agent's adapter runs in the sandbox at `HABITAT_SANDBOX_URL`; without one, it is refused. `templates/adapter/` is the working adapter a coding agent starts from, with its loop in `AGENTS.md`.

`load DIRECTORY` stages a Langfuse export (`observations*.jsonl`, `scores*.jsonl`) under the directory's name and loads it through the shipped adapter `adapters/langfuse`, with the directory's `organisation.json` as its settings. Nothing is written unless the report's blocking checks pass. The stored ids are minted from the load's key, its run is `load-<name>-<key12>`, and the source's own keys are kept as `habitat.source.trace` and `habitat.source.span`. A shipped adapter is reviewed in a pull request and runs in this process; an agent's adapter runs only in the sandbox.

| Setting | Meaning | Default |
|---|---|---|
| `HABITAT_DATABASE_URL` | The one address: the reader's for `interactions` and `traces`, the measurer's for `metrics`, the tracker's for `memory` and `index`, control's for `stage` and `load`, the intake's for `adapters` and the authoring commands | required |
| `HABITAT_SANDBOX_URL` | Where an agent's adapter runs (the sandbox pool's `/call/adapter`) | none: an agent's adapter is refused |
| `HABITAT_DATABASE_PASSWORD_FILE` | A file holding that role's password | none |
| `HABITAT_DATASET_TIMEOUT_MS` | The time limit of one statement | 5000 |
| `HABITAT_DATASET_ROW_LIMIT` | The most rows one answer holds | 200 |
| `HABITAT_DATASET_PORT` | The port `serve` listens on | 8080 |
| `HABITAT_MEMORY_WRITER` | `memory` only: who the writing address `/mcp/<writer>` is given to, recorded as an entry's `written_by`; not `lab`, the lab agent's address | `tracker` |
| `HABITAT_GATEWAY_TOKEN_FILE` | `serve` only: a file holding the gateway's credential. With it, an MCP request is answered only when it carries that credential in the `habitat-gateway` header, and any other with 403 (design note 160); `/healthz` stays open. A file that is missing or empty stops the server from starting | none: the server answers every caller and logs once that it is not locked |
| `HABITAT_INDEX_DATABASE_URL`, `HABITAT_INDEX_DATABASE_PASSWORD_FILE` | `load` only: the tracker's address, to index the export's interactions; without it the index is left alone | none |
| `HABITAT_ADAPTERS_DIR` | The shipped adapters' directory | the repository's `adapters/`; `/opt/habitat/adapters` in the image |
