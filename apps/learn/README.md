# habitat-learn

Context and harness learners (zone B): `dspy.GEPA` core over instructions and GEPA `optimize_anything` over harness profiles, run only as steps of an experiment (design note 121). Learners evaluate candidates by submitting jobs to the control plane's job API; they never read sealed sets or the training reward's configuration.

| Command | Round | Design note |
|---|---|---|
| `python -m habitat_learn context < request.json` | GEPA over an agent's context, round-robin over its components: the instructions of every module that runs, the playbook (the curator's deltas, merged), the exemplars (bootstrapped from passing train episodes, no model call) and the tool guides | 023, 107 |
| `python -m habitat_learn harness < request.json` | `optimize_anything` over an agent's harness settings as one JSON text; a candidate that is not valid settings or breaks the envelope scores 0 and runs no episode. With a coding endpoint, also over the profile's version 2 plugins (`bundle`, first): a coding agent at GEPA's reflection seam writes one plugin per proposal for a failure cluster routed to harness code, from a read-only workspace of train evidence; a child climbs the testing ladder through the job API before any episode and is admitted only on a second train minibatch; plugins that never fired are retired from the best | 042, 109 |
| `python -m habitat_learn digest < request.json` | Not a round: one reflection call drafts a department's policy digest, with the coverage check's report; nothing is registered | 107 |

Control starts each command in this app's own environment: the request (with the reflection model's key) on stdin, the job API's token in `HABITAT_JOBS_TOKEN` (not needed by `digest`), progress on stderr, the result as the last line on stdout.

`core/` is pure (reflective records, the context round's component texts, the curator's and the guides' prompts, the paired ledger's counts, the digest draft, the harness round's background, candidate checks and result mapping, weakness mining, the coding agent's workspace and loop, bundles' plugins and retirement); `shell/` holds the GEPA rounds, the per-component proposals, the coding agent, the workshop's round state, the job client and the DSPy reflection models. The offline suite drives the real GEPA engines with a scripted job API and reflection model.
