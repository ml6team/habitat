# ADR-004. agentgateway as the single gateway; configuration and virtual keys generated per workspace

Status: accepted, 7 Oct 2026. Pin and configuration rules settled by spike 01 (below). Amended 9 Oct 2026 (notes 076 and 078): tools granted by name, the caller named to the env runtime, payloads out of the access log, the key canary.

## Context

Every model call, tool call and agent-to-agent call must be authorised, budgeted, observable and the same whatever framework a harness uses. Bring-your-own harnesses and self-modified code cannot be trusted to call an in-process proxy. Provider keys must exist in one place: LiteLLM 1.82.7 and 1.82.8 stole credentials from the environments they were installed in.

## Decision

- **agentgateway** (Linux Foundation, Apache-2.0) is the only route to models, MCP tools and A2A agents, as one OpenAI-compatible endpoint, one MCP endpoint and A2A routing.
- **Its configuration is generated** by a pure function from the workspace (design note 003): one virtual model per declared role, one caller key per agent, customer simulator, judge and learner, CEL authorization from badges, budgets from the constitution. Equal inputs render byte-identical YAML.
- **Provider credentials live only in the gateway's environment.** The configuration names environment variables; no other service receives a provider key. Virtual keys are generated per run and written under `runs/`, never into the repository.
- **Egress:** untrusted services sit on internal networks whose only exit is the gateway.
- The version is pinned by digest, and a contract test loads the rendered configuration into the pinned binary.

## Settled by spike 01

A spike (7 Oct 2026) ran these against the pinned gateway.
- **Pin:** agentgateway v1.5.0, `cr.agentgateway.dev/agentgateway:v1.5.0@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896`. v1.6.0 was inside the seven-day cooldown and adds nothing Habitat needs yet. The schema is in `gateway/schema/config-v1.5.0.json`.
- **One key per role, not per agent:**
  - Spans report the provider model (`gemma4:e2b`), not the requested role, even through a virtual model.
  - Each key therefore carries its role in metadata, with an allow-list of exactly that role and a token budget.
  - Keys are stored as `keyHash`.
- **Expiry by CEL rule:** keys have no expiry field. Each key carries `expiresAt` in its metadata, and an authorization rule refuses expired keys. In the spike an expired key got 403.
- **Payload attributes in `frontendPolicies.tracing`:**
  - Spans carry no tool arguments, results, prompts or caller identity by default.
  - The rendered configuration adds `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`, `gen_ai.input.messages`, `gen_ai.output.messages` and `habitat.role` through CEL, with full sampling.
  - The top-level `config.tracing` is deprecated and cannot be combined with it.
  - A test guards these attributes, because the grader's first witness depends on them.
- **Configuration written from inside the Docker network, after validation:**
  - The gateway watches its file and reloads keys, models and rules live; it rejects an invalid file but only logs the rejection.
  - Under Colima, edits on the Mac side of a bind mount never fire the watcher.
  - A one-shot render service therefore writes into a named volume that the gateway mounts read-only.
- **The gateway's own budget store:**
  - Budgets need `storage.mode: hybrid` and a database.
  - The gateway keeps SQLite on its own volume, owned by its uid 65532, never in control's database.
  - Budgets are charged after the response, so the last request can overshoot.
- **Admin UI:** on 127.0.0.1 inside the container, not published. In hybrid mode it can create keys.

## Consequences

- One extra service and a configuration reload per change of routing; per-candidate routing uses one route per candidate.
- Fast-moving releases (1.0 in March 2026, 1.6 in October) mean configuration changes between versions; the contract test catches them.
- Budgets, cost attribution per role and guardrails come from the gateway instead of being built.

## Alternatives rejected

- **LiteLLM proxy plus a Habitat MCP proxy:** enforcement would sit in or beside the agent's process, and LiteLLM's supply-chain incident argues for keeping it out of the key path.
- **The cloud platform's managed agent gateway:** ties the workspace to one cloud; Habitat documents the mapping instead.

Details: design notes 003 and 009.

## Amendment, 9 Oct 2026: findings 5 to 8 of the gateway review, and the key canary (notes 076 and 078)

Verified against v1.5.0 in Docker before it was rendered:
- **Tools are granted by name.** Each department's rule names the tools of the constitution's `tools.lock.json`; a tool a pack adds is hidden and refused until a person re-locks. `plan` refuses a lock that does not name every department.
- **The gateway names the verified caller.** The MCP route sets `habitat-agent` from the key's role (a client's own value is overwritten), and each target sends the gateway's credential (a compose secret, `backendAuth`) in `habitat-gateway`. The env runtime binds a session to the agent it was opened for and refuses every other caller, including calls that skip the gateway.
- **Payloads stay in the traces.** The access log adds only the caller's role and the canary mark; its defaults carry no payload. The tracing policy also records the session each tool call names, for witness 1 (note 077).
- **The key canary.** A planted key is rendered only as its hash in both key lists, with no model and no badge; `require: !has(apiKey.canary)` refuses it on both listeners, so its use is logged with the key's metadata (a `model_not_allowed` refusal carries none). An authorization refusal (403) carries the key's metadata in v1.5.0; spike 01's note that 403 spans carry none held for the `allowedModels` refusal only.
