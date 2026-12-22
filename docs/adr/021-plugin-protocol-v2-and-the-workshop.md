# ADR-021. Plugin protocol v2 and the workshop: kinds with manifests, explicit state, composite tools through a broker, one warm sandbox per episode, and a coding agent behind GEPA's seam

Status: accepted, 16 Oct 2026 (milestone L3). Design notes 108 and 109. **Supersedes ADR-017's protocol and its proposer**; keeps ADR-017's invariant, its two-process judging, its static checks and a person's approval. Builds on ADR-019 (claims come only from the comparison) and ADR-020 (the information rule).

## Context

ADR-017 made plugins safe by making them small: two stateless hooks on tool calls, each in a fresh gVisor container, judged by the constitution's suite in another process, approved by a person. Its proposer was GEPA's `optimize_anything` over one plugin's source; it rejected "a coding agent with a shell". Note 121 deleted that proposer. The living-lab plan (§2.3) asks the harness layer for code that ADR-017's protocol cannot express (prerequisite guards that remember what the episode looked up, composite tools, compaction before a model call, reply checks) and for the method that found the largest harness gains on τ² (research 02 §3a): mine failures by a signature the grader grounds, route each cluster to the surface that can fix it, propose minimal edits under a closed grammar, admit them on a second split, and retire what never fires.

## Decision

1. **The invariant stays:** a candidate never touches environment state, and the grader replays what reached the tools. Composite tools reach the tools only through a broker in the rollout, which makes the calls as the agent's; the environment records them, and grading by replay is unchanged.
2. **The protocol becomes version 2** (note 108): a closed grammar of kinds, each with the hooks it may define and a typed manifest; explicit per-episode state passed in and out and recorded; `before_model` edit plans the rollout validates; an `on_reply` hook that answers pass or a note; composite tools whose calls cross the broker's five checks (candidate, allow-list, closed argument schema, policy predicates, budgets) and leave an audit written from outside the sandbox. Version 1 artefacts keep their ids and their path.
3. **One warm sandbox per episode replaces one container per hook call** for version 2, with a fresh interpreter per call inside it; a saturated pool fails the episode as infrastructure instead of switching the plugin off.
4. **The proposer becomes a small coding agent** (note 109): an agent loop inside Habitat, behind GEPA's `reflection_strategy` seam, on the role `reflect.code`, every call through the gateway and admitted on the meter, over a read-only workspace of train evidence, with no shell and no execution. This reverses ADR-017's rejection of a coding agent: what ADR-017 feared (a shell, a network, a workspace of its own) is still refused; what it lacked (the history on disk, several files, reading results) is what the loop has.
5. **Before a code candidate counts, it climbs a ladder:** static checks, the people's suite, a sealed property suite, a replay with a differential diff against the parent, canaries, quarantined episodes with admission on a second train minibatch, and a person's approval before anything leaves the lab. A passing suite and ladder suffice inside quarantined experiment runs (plan decision 7).
6. **Two-process judging and the static checks stay as ADR-017 made them,** extended to version 2's hooks and steps; the rule set stays one standard-library module shared by every caller and the sandbox.

## Consequences

- The harness layer's round searches configuration and code in one GEPA run, under one allowance and one meter; the comparison (note 105) budget-matches it like any layer.
- An episode with a version 2 plugin holds a pool worker for its whole length: four workers allow four such episodes at once; a fifth waits up to 30 s, then fails as infrastructure and is retried.
- A version 2 plugin's suite needs the new steps; a plugin without a suite still can never run.
- `sub_agent` is in the grammar but refused until the broker has a model capability with its own budget and audit.

## Alternatives rejected

- **Keep ADR-017's protocol and add hooks one by one:** state would still not cross calls, and each new hook would cost a container per step.
- **An external coding agent:** a second framework, its own sandbox and network policy, and a record outside Habitat's (plan decision 8).
- **Clearance by the suite alone:** the suite is what people foresaw; the replay, the canaries and the sealed properties catch what they did not (research 02 §5.4: tests written after seeing a candidate catch fewer faults).
