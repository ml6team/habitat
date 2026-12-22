# ADR-003. Grading by replay from gateway-recorded calls; the tamper alarm

Status: accepted, 7 Oct 2026. Amended after spike 02: the gate basis is a constitution setting. Amended 8 Oct 2026: τ's per-task basis without the judge-scored part is adopted as the working setting. The source of witness 1 is settled by spike 01. Amended 9 Oct 2026 (note 077): witness 1 is the gateway's tool spans for governed episodes.

## Context

The environment runtime runs next to model-written components and returns final snapshots. If the grader trusts the runtime's reported state, a bug or a component that changes state can change the verdict. τ's evaluator already decides by replaying gold actions and comparing database hashes.

## Decision

- The grader computes every verdict itself from two independent witnesses: (1) the tool calls agentgateway recorded, and (2) the runtime's final snapshot.
- It replays the recorded writes on a fresh environment and the gold actions on another, and compares database hashes. The verdict is `passed = replayed == gold`.
- If the replayed hash differs from the runtime's reported hash, the result is a **tamper alarm**, not a verdict. The episode is excluded from scores and shown on the gate view.
- Which reward components gate is a constitution setting. LLM-judged assertions never gate. Spike 02 showed that database state alone cannot grade telecom (scored on state assertions) or the 29 telecom and banking tasks that require a tool-call check; the adopted setting (8 Oct 2026) is τ's per-task basis without the judge-scored part, which replaces plan decision 10.
- Gold and candidate are replayed the way τ replays live, including the customer-side state sync; τ's own gold-replay hash comparison skips it and falsely fails 71 of 114 telecom tasks.
- Witness 1 needs every recorded call's arguments and results. If agentgateway's MCP spans do not carry both, witness 1 is the runtime's call log, hash-chained into the event log and written before the runtime returns its snapshot.

## Consequences

- The grader needs its own copy of the environment code (its own tau2 lockfile) and read access to traces or the call log.
- Replays double the environment work per graded episode; environment steps are cheap next to model calls.

## Alternatives rejected

- **Trusting the runtime's verdict:** the runtime is the component under attack in planted case 2.
- **Grading from the agent's transcript:** the agent's claims are not evidence.

Details: design note 007.

## Amendment, 9 Oct 2026: witness 1 from the gateway (note 077)

For a governed episode the grader reads the gateway's `tools/call` spans from the trace store in its own zone, joined to the runtime's log on the session each call names (`habitat.session`, recorded by the gateway from the request body), and compares them before it replays: a logged call no span records, a forwarded call the log leaves out (unless the runtime answered it with an error), or other arguments or another result is a tamper alarm. The runtime's log stays the replay's input; the spans check it. Missing spans after a bounded wait are an alarm too. Ungoverned episodes, and a grader without a trace store, keep the runtime's log as witness 1, and the report says so (`gateway_spans` absent).
