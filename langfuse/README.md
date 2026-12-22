# Langfuse

Langfuse is no part of Habitat's stack (design note 150 §10). Trace storage is Habitat's own:
the gateway's open spans are kept in the experiment record, and the trace page reads them
there. The `observability` profile, its compose file and its networks are gone.

What stays, off by default, for a workspace that runs a Langfuse elsewhere:

- **Open spans to Langfuse:** `collector/pipelines/langfuse.yaml`, beside the MLflow, LangSmith,
  Cloud Trace and Azure Monitor pipelines. It runs the sealed filter of design notes 067 and
  095 first, names the episode as the trace's session, and exports over OTLP/HTTP. Its header
  says how to switch it on. An episode is one trace, so it needs nothing more.
- **Filling it afterwards:** `habitat spans replay --run <run> --to <collector>` sends a run's
  spans from the record through that pipeline. No sealed span is in the record to replay.
- **Judges on Langfuse:** the judge host `langfuse` and its sync app (`apps/evalsync`,
  `habitat judges push`, `habitat judges pull`, design notes 079, 080 and 097) stay in the
  repository. Nothing in the stack starts them; `HABITAT_JUDGES=langfuse` with `LANGFUSE_URL`
  and the project's keys from the shell selects them.

Sealed traces never reach Langfuse or any other advisory platform, whatever is switched on.
