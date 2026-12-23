# Four agents query the record; control does the rest

Status: in force, 23 Dec 2026.

## Context

Learning needs two kinds of work. Finding out why agents fail, and writing a fix, takes judgement over thousands of recorded steps. Counting, drawing cases and deciding what a number means takes rules nobody can talk round. A single prompt filled with clipped episodes does the first badly: whoever builds the prompt has already chosen what the learner may notice.

## Decision

- **Four agents do the judgement:** the [lab agent](../lab-agents/lab-agent.md) chooses the next move, the [diagnostic agent](../lab-agents/diagnostic-agent.md) explains failures, the [performance agent](../lab-agents/performance-agent.md) writes changes, the [tracker agent](../lab-agents/tracker-agent.md) remembers.
- **They query the record themselves.** Each is a recursive language model (DSPy's `RLM`): it writes code that calls the record's MCP tools, reads the answers and writes more code. Its question arrives in a prompt; the data does not.
- **Control does everything countable:** which cases may be read, which are played, every rate and test, what is legal, what is "verified", what is written to the log.
- **Each agent has its own key and its own tools,** checked by the [gateway](../platform/gateway.md). All four read interactions, traces and metrics: learning cases in full, held-out cases only as figures.
- **Their code runs in a sandbox** with the standard library and no network. Without a sandbox an agent does not run.
- **Two models:** the experiment's lab runner model thinks; a separate reading model (`read.<agent>`) answers bulk questions over text. The reading model has no fallback, so a missing one is an error and not a quiet cost on the larger model.

## Consequences

- The same agents can work on any dataset that loads into the record, including [exported traces](../platform/adapters.md).
- A weak step can be traced to one agent, because each has one job and one typed answer.
- The learning agents are slower than a single prompt: each question costs several model calls.

## Alternatives rejected

- **One learning agent:** hides which half of the work is weak.
- **A larger prompt with more episodes:** control would still choose what is seen.
- **Agents that compute their own figures:** a learner must not be the source of the number it is judged by.

Code: `apps/learn/src/habitat_learn/core/diagnose.py`, `performance.py`, `lab_agent.py`, `tracker.py`, `shell/agent.py`; `apps/dataset`.
