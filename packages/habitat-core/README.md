# habitat-core

Habitat's pure domain: immutable values, the hash-chained event log and its fold, content-addressed artefact ids, town rules, workspace manifest values, model roles and the generated agentgateway configuration; episode records with their hash-chained call log, grade reports and archives; train, validation and sealed splits; JSON state differences.

Pure by contract: no module here performs IO, reads a clock or draws unseeded randomness. Callers pass timestamps in; the split draw seeds its own generator from the constitution's seed. `import-linter` enforces it.

The decisions behind it are in `docs/adr/`.
