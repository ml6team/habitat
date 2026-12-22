# ADR-019. Claims come only from the comparison; decisions come from the loop

Status: accepted, 15 Oct 2026 (milestone L1). Design notes 104, 105, 106 and 119. Builds on ADR-010 (the gate). Bounds note 098's layer experiment, which stays an exploratory tool until L5.

## Context

The review of 15 Oct 2026 found that the layer lab's per-layer gains cannot be quoted: they mix the order in which layers stepped, selection on the panel that also scored them, the reuse of the incumbent's episodes, and each step building on the last. Adaptively collected data give biased means and invalid naive intervals (Hadad et al., PNAS 2021); inference that survives adaptivity needs recorded assignment probabilities, floors on them and more observations than a run makes. The lab has two jobs that pull in opposite directions: deciding what to try and promote next, which is best done adaptively, and saying what a layer is worth, which needs a design fixed in advance.

## Decision

1. **A claim about what a layer, a model choice or a configuration is worth comes only from the layer comparison** (note 105): pre-registered before any episode, every layer's candidate optimised from the same frozen baseline at a matched budget in euros, frozen, and measured against the baseline condition (note 119) on fresh held-out tasks (note 104), with thresholds calibrated in simulation and exact paired tests with Holm's adjustment.
2. **Decisions** (what to promote, what to try next, which model a role runs on) come from the adaptive tools: the improvement loop (L5), the model frontier on the selection split (note 106) and the gate (ADR-010). Their numbers are never reported as findings.
3. **Selection results are never findings,** and per-task outcomes of held-out tasks never reach an optimiser.
4. **Note 098's runner is exploratory,** labelled so in every report and plan, until the loop replaces it.

## Consequences

- Every number that may reach the post or a deployment decision carries its registration, its baseline version, its draw and its drift tolerance; a claim that does not survive 3 points of drift is confirmed concurrently by a factorial before it is quoted.
- A run costs more before it can say anything: the baseline condition is measured once per baseline version, beside the run (decision 15).
- The adaptive tools stay free to be clever, because nothing they produce is claimed.

## Alternatives rejected

- **Claims from the adaptive loop with reweighted estimators:** valid in principle, but they need recorded assignment probabilities with floors and far more observations than a run makes at this budget.
- **One design for both jobs:** a fixed design wastes budget on decisions; an adaptive one cannot support claims.
