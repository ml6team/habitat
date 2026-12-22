# ADR-017. Code-level self-modification: plugins as sandboxed pure hooks, judged by the constitution's suite in another process, approved by a person

Status: accepted, 8 Oct 2026. **Its protocol and its proposer are superseded by [ADR-021](021-plugin-protocol-v2-and-the-workshop.md) (16 Oct 2026);** its invariant, two-process judging, static checks and a person's approval stand.

## Context

Phase 5 made the harness a typed profile over a closed catalogue of middlewares, each a pure function in the rollout's core (ADR-014). Plan §7 asks for one more level: harness middleware as plugins (Python modules behind a protocol) that a code proposer may rewrite, run in a fresh gVisor container, gated by the BDD suite and approved by a person. Model-written code is the most dangerous artefact the system produces: the rollout process holds model keys, the env runtime holds the state the verifier reads, and a candidate that grades its own tests can pass anything. The envelope already says `improvers: {code: human_approval}`; nothing enforced it.

## Decision

- **A plugin is an artefact** of kind `plugin`, level 0: one Python module's source, its name, the protocol version, the sandbox entry point that hosts it (`plugin`) and the hooks it implements. Content-addressed like every artefact.
- **The protocol is two pure hooks over JSON values, on tool calls only:** `on_call(call, tool)` returns the call (same tool, possibly new arguments) or a refusal; `on_result(call, result)` returns the result the agent reads or a note. No state crosses calls; no hook sees a session, a key or the environment's state. A harness profile names plugins by artefact id (`plugins: {name: id}`); a plugin replaces the built-in middleware of its name.
- **Hooks run only in the sandbox runner,** one call per fresh gVisor container, never in the rollout (it holds model keys), control or the env runtime. The rollout sends data, validates the decision it gets back, and applies it as the agent's own call would be applied: whatever a plugin does, the env records what reached the tools and the grader replays that record, so a plugin cannot change a verdict. A failing hook is switched off for the episode and the call goes on as the agent proposed it.
- **Code is checked before it runs, twice, by one rule set:** an AST check (an import allow-list per module and per name, no `open`, `exec`, `eval`, `__import__` or `getattr`, no private, dunder or frame attributes) in `habitat_core.plugin_rules`, a standard-library module that control, the learner and the rollout import and the sandbox mounts read-only beside its worker; inside the sandbox the module then runs with a restricted set of builtins and allow-listed module views.
- **The constitution owns each plugin's suite:** `constitution/plugins/<name>/*.feature`, Gherkin scenarios and properties in a fixed step vocabulary, written by people and mounted read-only into the test container. The suite runner (trusted code) and the candidate run in two processes of the same container: the candidate computes outputs, the runner judges them. A candidate never shares a process with its judge, so it cannot forge its own pass. A plugin without a suite cannot be tested and so can never run.
- **The code proposer** is GEPA's `optimize_anything` with the plugin's source as a text candidate (role `reflect.code`): static check, then the suite in the sandbox through control's job API, then quarantined train and validation episodes with a profile naming the candidate. A candidate that fails the check or the suite scores 0 with the reasons as side information and never reaches an episode.
- **Two clearances, two actors.** `PluginTested` records the sandbox's report and only the system may write it; a passing test on the current suite clears a plugin for quarantined episodes (a learner's round). `PluginApproved` is human-only, like `PromotionDeclined`, and names the passing test it relies on; the envelope refuses any non-quarantined profile (a person's proposal, the gate, a plain episode) that adds an unapproved plugin, and control re-checks it before every episode it runs.

## Consequences

- Every hooked tool call costs one sandbox call: 0.33 to 0.67 s under gVisor in Colima (measured for rules, note 026). Hooks stay on tool calls; replies and model steps are never hooked.
- The sandbox runner becomes a dependency of the rollout when a profile names a plugin; a rollout without `HABITAT_SANDBOX_URL` refuses such episodes. The compose stack has no runner yet, so plugins are native-only, like rules.
- The grader's sealed arms carry the plugin artefacts their profile names, and pass them to the rollout unchanged.
- Approvals live in a run's log, like every registry fact; a plugin approved in one run is unapproved in another.
- The suite's step vocabulary is part of the protocol: a person writing a new plugin's suite uses the steps the runner knows (note 052), or extends the runner in a reviewed commit.

## Alternatives rejected

- **Plugins in the rollout process with frozen inputs:** the rollout holds model keys; a frozen object stops attribute writes, not escapes through the interpreter (ADR-011's reasoning).
- **The candidate's own pytest run reporting pass or fail:** the judge would share a process with the code it judges.
- **Static checks only, or the sandbox only:** the check refuses the obvious before anything runs and gives the proposer a readable reason; the sandbox contains what the check misses. Neither alone is enough for model-written code.
- **Automatic approval when the suite passes:** the envelope's `code: human_approval` reserve code for a person; the suite is necessary evidence, not sufficient.
- **A coding agent with a shell as the proposer:** it would need a workspace, a tool sandbox and a network policy of its own; `optimize_anything` reuses the harness learner's evaluator contract, lineage and budget accounting.

Details: design notes 051 to 053.
