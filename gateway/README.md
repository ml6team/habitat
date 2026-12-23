# gateway

agentgateway is the stack's route to models and MCP tools ([record](../docs/adr/platform/gateway.md)). This folder holds its version pin, its configuration schema and the provider-credential template. It holds no routes: the configuration is rendered from the workspace by `habitat gateway render` (design note 003).

## Pin

| | |
|---|---|
| Version | v1.5.0, released 27 Aug 2026 (spike 01; v1.6.0 was inside the seven-day cooldown) |
| Image | `cr.agentgateway.dev/agentgateway:v1.5.0@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896` (index for linux/amd64 and linux/arm64) |
| Schema | `schema/config-v1.5.0.json`, `schema/config.json` at tag v1.5.0 |

The image runs as uid 65532 with no shell. Change the pin only in its own commit, together with the schema file and the `compose.yaml` image line, after reading the release's breaking changes.

## How the configuration reaches the gateway

1. The one-shot `gateway-config` service in `compose.yaml` runs the control image: `habitat gateway render --workspace /workspace --profile $HABITAT_PROFILE --run $HABITAT_RUN --out /gateway/config.yaml`. It writes the configuration and the run's virtual keys (`keys.json`, mode 0600) into the `gateway-config` volume.
2. agentgateway mounts that volume read-only at `/config` and watches the file.

The configuration is written from inside the Docker network on purpose. Under Colima, an edit made on the Mac side of a bind mount never triggers the gateway's reload (spike 01). To re-render during a run: `docker compose run --rm gateway-config`.

## Tool grants, the caller and the key canary

- **Tools are granted by name** (design note 076). Each department's rule names the tools in the workspace's `constitution/tools.lock.json`. `habitat tools lock` writes it from the packs; review the diff and commit it. A tool a pack adds stays hidden until it is locked, and `habitat gateway render` refuses a workspace without a lock.
- **The gateway names the caller to the env runtime:** `habitat-agent` from the verified key, and its own credential (`runs/secrets/gateway-token`, mounted into the gateway and the env runtime only) in `habitat-gateway`. A session opened for an agent takes no other caller's tool calls.
- **The learning harness's servers are targets too** (design note 160). Where `HABITAT_HARNESS_SERVERS` names them (`interactions=http://host:port,traces=...,metrics=...,memory=...,workshop=...,lab=...`, as compose does for `gateway-config` and for control), the render adds a listener of their own (port 3001, a gateway `harness` with one route at `/mcp`) with eight targets (`interactions`, `traces`, `metrics`, `memory`, `memory-tracker`, `memory-lab`, `workshop`, the learn service's `/mcp/workshop`, for the performance agent alone, and `lab`, its `/mcp/lab`, for the lab agent alone), a key entry for each of `tools.harness.lab`, `.diagnostic`, `.performance`, `.tracker` and `.control`, and one rule a target naming the roles that may call it. The gateway sends them a credential of their own (`runs/secrets/harness-token`, `HABITAT_HARNESS_TOKEN_PATH`; not the env runtime's), and they answer no request without it; a render that names them with no such file is refused. Each listener knows its own keys only, so a department's key is answered 401 at the harness's listener and a harness key 401 at the departments'. Unset, nothing of the harness is rendered. A listing asks every target of its listener, so a harness server that is down fails the harness keys' listings and no department's.
- **The access log carries no payloads;** the traces do, for the grader's first witness (note 077).
- **The key canary** (`runs/secrets/key-canary`, note 078) is planted in the rollout's environment as `HABITAT_GATEWAY_KEY`. The configuration holds only its hash; any use is refused and becomes an alarm a person sees.

## Credentials

- `.env` in this folder is the only file with provider credentials, and agentgateway is the only service that reads it (design note 009, B009.1).
- Copy `.env.example` to `.env` and fill in only what your profile needs; the `local` profile needs none.
- Never put a provider key in a root `.env`: tau2 loads the nearest `.env` it finds.

The admin UI listens on 127.0.0.1 inside the container (set by the renderer) and is not published.

## Licence

`schema/config-v1.5.0.json` is copied unchanged from agentgateway (Apache-2.0, https://github.com/agentgateway/agentgateway). Its notice belongs in `THIRD_PARTY_NOTICES`.
