# ADR-011. Environment variants: EnvHarness components behind the sandbox, verdicts on the unwrapped environment, adopted by a person

Status: accepted, 8 Oct 2026.

## Context

Phase 3 lets each department's environment change, so its agents keep training at the edge of their ability (design principle 4). EnvHarness reshapes an environment with two components: `Setup`, tool calls replayed before the agent starts, and `Rules`, model-written Python whose hooks can block an action or change what the agent observes. EnvHarness promises that a reshaped environment keeps its verifier, but its code runs the rules through `exec` with full builtins, in the same process as the verifier, and passes the hooks the live state the verifier later reads (design principle 2; `fab7d57`). τ grades by replaying the agent's calls from reset and comparing with gold (ADR-003): a change to state outside a recorded call, or to what a recorded call returns, breaks the verdict or hides from it.

## Decision

- **A variant is an artefact for one train task:** setup calls (data), rules source (code), and customer settings (data). Validation, sealed and free-play episodes always run on the base environment, so the gate measures the agent and never the curriculum.
- **Setup is data,** replayed by the trusted runtime through the pack; the grader replays it too.
- **Rules run only in the gVisor sandbox,** on a copy of the state, and come back as decisions: block, or replace an observation's text. A hook that changes its copy is a verifier touch: its decision is discarded, the component is switched off for the session, and the touch is logged. The verdict is computed by the grader's replay on the unwrapped environment.
- **Designer code written for EnvHarness runs unchanged:** the sandbox worker provides EnvHarness's five names as standard-library classes. EnvHarness's designer (`LLMHarnessAgent`) is used as a library, with Habitat's own system prompt and model role; its orchestrator and hook hosting are not.
- **A person adopts a curriculum.** The environment layer is `strict_with_human` in the envelope: the system may adopt only inside a quarantined experiment run.
- **The exposed mode,** where a hook's writes land on the live state as in EnvHarness, exists only for principle 2's experiment arm: the runtime must be started with it allowed, and only a quarantined run asks for it.

## Consequences

- Every agent-side tool call on a variant with rules costs one or two sandbox calls (about 150 ms each under gVisor in Colima, spike 03).
- The call log gains two marks: a blocked call (not stepped) and a replaced observation (the pack's result kept for replay beside what the agent saw). The grader's replay honours both and still raises a tamper alarm on anything else.
- The grader proves a variant solvable by playing gold through it before any rollout is spent. The search sees the verdict, never the gold.
- Variants are per task. A department's curriculum is a set of variants, at most one per task by default.

## Alternatives rejected

- **EnvHarness's orchestrator and in-process rules:** the verifier would be within reach of model-written code.
- **Frozen or proxy state objects in process:** a frozen object stops attribute writes, not `object.__setattr__`, `gc` or `ctypes`; the boundary must be a process, and a process boundary without gVisor is not a security boundary (ADR-007).
- **Start-state patches written as code:** setup through the pack's own tools can only reach states the tools allow, which keeps every start state valid and replayable.
- **Automatic adoption on a learnability score:** learnability is the search's signal, not evidence that agents trained on the curriculum do better on the sealed set.

Details: design notes 026 to 029.
