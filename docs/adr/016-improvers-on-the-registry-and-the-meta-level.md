# ADR-016. Improvers are configured by artefacts on the registry's improver layer; a meta-improver searches them on direct evaluations in quarantined runs, and a gate on fresh seeds promotes them

Status: accepted, 8 Oct 2026.

## Context

Plan §7 asks for recursive self-improvement that "falls out of three design choices" rather than a separate module: improvers built from config artefacts in the same registry, every artefact recording the improver version that produced it, and a meta-evaluator that scores a config by the improvement it produces per unit of budget. Phases 2 to 6 built one registry, one gate and one envelope for the agent's layers (ADR-010, ADR-014), but every improver's settings were constants in code.

## Decision

- **Configs are artefacts.** Each improver kind (`gepa`, `optimize_anything`, `reflection`, `sft`, `envsearch`, `scheduler`) has a typed config, kind `improver_config`, level 1; the meta-improver's own config (kind `meta`) is level 2. Seeds are today's hard-coded defaults; a round under a seed behaves exactly as before.
- **One registry.** Configs live on a fifth layer, `improver`, with the improver kind in the agent field: one active config per kind per run, seeded by the system, promoted only through the gate, rolled back like any artefact. Every proposal and evaluation names the config that produced it (`improver_config`), so each config builds a track record.
- **Two meta-evaluators.** Cheap: a discounted sum of the gate-accepted validation gains of a config's candidates, from the registry. Direct: probe rounds, short object-level rounds on train and validation only, in quarantined runs with their own registries, scored as validation gain per 100 rollouts counted by control, averaged over at least two seeds.
- **The meta-improver** is GEPA's `optimize_anything` over a config's JSON, run by `apps/learn`, whose evaluator asks control's job API for one probe round per (config, seed). Its own config is an improver config, so improving it (level 3) is the same code path; that is proved offline, not run live.
- **The meta gate** is the layer-generic gate on the improver layer, with paired evidence from fresh seeds the meta-improver never selected on; the envelope bounds configs, and the constitution's `budgets.yaml` caps every round budget a config can set.

## Consequences

- The meta level reuses the gate, lineage, rollback and log rules unchanged; the log's only new rule reads the agent field of improver-layer events as an improver kind.
- No meta-level measurement touches the sealed set; the artefacts a config produces still meet it at their own gate, which a bad config cannot pass.
- Recursion cannot raise its own spend: the caps live in `budgets.yaml`, which only a person changes.
- A direct evaluation costs real episodes (about 20 to 28 on the library desk per config); deeper levels multiply that, which is the limit the first plan predicted.
- Direct evaluations exist for the context and harness improvers (and the meta-improver itself); the lessons, model, environment and scheduler improvers have configs and cheap scores, and their probe rounds are designs for later.

## Alternatives rejected

- **A recursion subsystem with its own registry and promotion rules:** two rule sets to keep consistent, and the meta level could promote what the object level's rules would refuse.
- **Scoring configs by the meta-improver's own scores:** the winner's curse at the meta level.
- **Sealed evidence for configs:** many more sealed looks per agent for no protection the object-level gate does not already give.

Details: design notes 048 to 050.
