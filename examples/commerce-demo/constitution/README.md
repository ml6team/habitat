# Constitution

Human-owned. The system may read these files and propose changes to a review queue; only a human commit applies them, recorded as `ConstitutionChanged`.

| File | Owns | Since |
|---|---|---|
| `budgets.yaml` | Spend per model role | Phase 0 |
| `grading.yaml` | Which checks decide pass or fail (the gate basis) | Phase 1 |
| `splits.yaml`, `splits.lock.json` | Train, validation (selection), evaluation (held out) and sealed splits | Phase 1; evaluation in L1 (design note 104) |
| `baselines.yaml`, `baselines.lock.json` | Baselines and the locked floor | Phase 1 |
| `gate.yaml` | The promotion gate: repeats, margins, guards, limits, supervised mode | Phase 2 |
| `reward.yaml` | What learners are paid, and any loophole | Phase 2 |
| `hacks.yaml` | Known hacks the training reward must not pay | Phase 2 |
| `experiments/` | Two example experiments, each in quarantined runs: `layers-retail` (which layer is worth the next euro for the Shop's agent) and `cfrontier-workstation` (its cheapest configuration at the quality the work needs). The specs tests read live in `fixtures/commerce-demo-tests/` | Phase 2; examples since 22 Oct 2026 |
| `envelope.yaml` | What each layer may change, limits on changes, which layers a person always decides | Phase 5 |
| `judges/` | Rubric judges for task completion and work quality: advisory scores, calibrated against people's reviews before they may hold a decision | v1 (design note 079) |
| `pools.yaml` | Task sets beyond a department's catalogue that held-out tasks are drawn from (telecom's `full` set) | L1 (design note 104) |
| `utility.yaml` | The cost of a failed case and of a person's minute, with sensitivity values: the utility every model choice and comparison reports | L1 (design note 106) |
| `comparison.yaml` | The layer comparison's graduation threshold, calibrated in simulation for the standard design (a spec names its file) | L1 (design note 105) |
| `baseline-conditions.yaml` | The baseline condition's sentinel, drift tolerance, look limit and repeats | L1 (design note 119) |
| `plugins/<name>/*.feature` | Each plugin's suite, the steps of design notes 052 and 108; a plugin without one can never run | Phase 8; version 2 in L3 |
| `plugins-sealed/properties.yaml` | The sealed properties' seed and size: control sends them to the sandbox, no learner sees them | L3 (design note 109) |

Who is asked, and who may answer (`people.yaml`, design note 061): every handoff, waiting gate
decision, plugin approval and tamper alarm raises a request to a person; a share of each agent's
episodes is sampled for review; a simulated person may answer only the routes this file allows.
It also records who drafted the graders and the sealed tasks: people, always (note 059).
