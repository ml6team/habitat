# habitat-evalsync-genai

The Gen AI evaluation service as a host for Habitat's rubric judges (design note 080; the second lens after Langfuse). Built as an interface with an offline test only: the service needs the Google Cloud project (milestone M2b).

| Command | Does |
|---|---|
| `python -m habitat_evalsync_genai judge < batch.json` | One `evaluateInstances` request per episode and rubric: the same judge prompt Langfuse's evaluator uses, the episode's view as the instance, and the judge model named explicitly (the service's default retires on 20 Oct 2026) |

Without a transport, every episode is unscored with the reason. It is its own uv project so the evaluation SDK, or Google's credentials library, never shares an environment with tau2 or `evalsync` (spike 04); it imports no provider SDK until M2b decides how to call the service.
