Feature: The harness runs the context it is given
  An agent's instructions and lessons are an artefact the context learner writes; the
  rollout builds each module from them and refuses a context that does not fit the agent.
  Design note 020.

  Scenario: B020.6 A context for a module the agent does not have is refused
    Given an agent with the modules "triage" and "resolve"
    And a context with instructions for "triage", "resolve" and "plan"
    When the episode is requested
    Then it is refused naming "plan"

  Scenario: B020.6 A context that leaves out one of the agent's modules is refused
    Given an agent with the modules "triage" and "resolve"
    And a context with instructions for "resolve"
    When the episode is requested
    Then it is refused naming "triage"

  Scenario: B020.10 The resolve module carries the context's instructions and lessons
    Given an agent with the modules "triage" and "resolve"
    And a context whose resolve instructions say "Always quote the order id with its #."
    And the lesson "Order ids start with #."
    When the resolve module is built
    Then its instructions are "Always quote the order id with its #."
    And its lessons input reads "1. Order ids start with #."

  Scenario: B020.10 Without lessons the lessons input says so
    Given an agent with the modules "triage" and "resolve"
    And a context with instructions for "triage" and "resolve"
    When the resolve module is built
    Then its lessons input reads "none"

  Scenario: B020.9 The harness publishes its default instructions as the seed
    When the harness "habitat.dspy_react" is described
    Then it lists the modules "triage" and "resolve" with their default instructions
