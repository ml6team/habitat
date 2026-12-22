# ADR-007. Sandboxing per tier: gVisor everywhere

Status: accepted, 7 Oct 2026. Local tier settled by spike 03.

## Context

EnvHarness components are model-written code executed at every rollout; code candidates and bring-your-own harnesses are untrusted too. Process sandboxes share the host kernel and fail inside default containers. A hook that receives live state can change what the verifier reads; frozen objects do not prevent it, a process boundary does.

## Decision

- **Untrusted code runs only in gVisor (`runsc`) containers** with no network or gateway-only egress, a read-only root, all capabilities dropped, `no-new-privileges`, pid, memory and CPU limits, a non-root user and no secrets.
- **Per tier:**

| Tier | Boundary |
|---|---|
| Mac (development) | gVisor inside Colima's Linux VM: the VM protects the Mac, gVisor protects the VM's engine. `runc` with the same flags only where a profile allows it explicitly; `habitat doctor` shows which is active |
| Linux workstation or server | Docker with `runsc`, warm worker pools, the same images and flags |
| Kubernetes or EU cloud | kubernetes-sigs/agent-sandbox with a gVisor RuntimeClass, or GKE Agent Sandbox; an explicitly empty egress allow-list plus one rule to the gateway |

- **The τ database, tools and verifier stay in trusted processes.** Generated components receive a copy of state and return decisions as data.
- **No container mounts the Docker socket.** Fresh containers per call come from a host-side runner, from one-job workers that compose restarts, or from the cluster's sandbox controller.
- **A key canary** (planted case 3) proves that no credential reaches a sandbox.
- E2B (Firecracker) and microVMs (Kata, Firecracker) are optional backends behind the same `Sandbox` port for when VM-level isolation or memory fork is needed.

## Settled by spike 03

Measured in Colima on Apple silicon, 7 Oct 2026:

- **gVisor works in Colima** on the `systrap` platform, without nested virtualisation. Cold start is about 150 ms, an idle Python worker uses about 28 MiB of VM memory, and syscall-heavy code runs several times slower than under `runc`.
- **Process limit 256, not 64.** gVisor's own host tasks count against `--pids-limit`; a limit of 64 kills the whole sandbox after 10 to 20 guest processes.
- **Writable space is a `noexec`, `nosuid`, `nodev` tmpfs at `/tmp`, capped in size** (16 MiB by default). The root stays read-only.
- **Two runtimes.** Plain `runsc` for code candidates and one-shot calls; `runsc-uds` (`--host-uds=create`) only for long-lived workers that serve RPC over a Unix socket on their own volume, which keeps their network at `none`.
- **Exit codes 2 and 137 are sandbox violations** when no timeout fired, and are logged as such rather than as ordinary failures.
- **gVisor releases are pinned and verified:** one archive per release with sidecar binaries, SHA-512 checked, and `runsc install --download-sidecars=NEVER --require-sidecars=ALWAYS`. `scripts/colima-gvisor.sh` installs it and makes it persistent.

## Consequences

- gVisor overhead per call and memory per worker were measured in spike 03; on the Mac, workers start on demand with a warm pool of 0 to 4.
- Docker Desktop users get `runc`, labelled as weaker.

## Alternatives rejected

- **Subprocess with resource limits:** not a security boundary.
- **srt, bubblewrap or nsjail inside containers:** need privileges a default container lacks.
- **E2B as default:** production self-hosting is an enterprise offering, the EU cluster is on request, and sandboxes in its cloud would reach our gateway over the internet.

Details: design note 006.
