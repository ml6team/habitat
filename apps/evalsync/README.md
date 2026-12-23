# habitat-evalsync

An optional host for Habitat's rubric judges: a Langfuse you run yourself, in the open zone (design note 080; [record](../../docs/adr/evidence/judges.md)). Off by default, and not part of the stack.

| Command | Does |
|---|---|
| `python -m habitat_evalsync push < batch.json` | One LLM connection per `judge.*` role through agentgateway, one evaluator per rubric named with its digest (Habitat's own judge prompt), one evaluation rule per rubric over `habitat.episode` observations only |
| `python -m habitat_evalsync judge < batch.json` | Sends each episode as one observation (the judge's view: policy and conversation, never the verdict), then waits for its scores |
| `python -m habitat_evalsync pull < batch.json` | Reads the scores of episodes sent earlier |

Control starts each command in this app's own environment with the request on stdin (it carries the Langfuse project's keys), reads the answer from the last line of stdout, and records the scores as `EvaluationScored`: control is the log's single writer. A request holding a sealed episode is refused before anything is sent; sealed episodes are judged inside the grader (note 079).

`core/` is pure (the API bodies, the episode span, joining scores to episodes); `shell/` is the HTTP client. The offline suite runs against faked Langfuse responses; one `docker`-marked scenario runs against a Langfuse of your own.
