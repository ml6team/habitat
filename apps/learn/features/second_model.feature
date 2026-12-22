Feature: A cut-off answer of the second model is said to the agent's code
  The second model of an agent answers within an output cap. An answer that ends at the cap
  used to reach the agent's code as if it were whole. It now starts with a line that says it
  was cut off and at how many tokens, the run's use counts it, and the use holds how long the
  second model's asks took. Nothing is asked again. The models are scripted: no model and no
  network is called. Design note 164.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B164.5 An answer that ends before the cap is returned unchanged
    Given a second model capped at 1024 output tokens that answers "Yes: the agent transferred."
    When the agent's code asks the second model once
    Then the code reads "Yes: the agent transferred."
    And the run's use counts 1 call to the second model and 0 cut off

  Scenario: B164.4 A cut-off answer is not asked for again
    Given a second model capped at 1024 output tokens whose answers end at the cap
    When the agent's code asks the second model once
    Then the second model was called 1 time

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B164.4 An answer that ends at the cap starts with a line that says so
    Given a second model capped at 1024 output tokens whose answers end at the cap
    When the agent's code asks the second model once
    Then the code reads a first line "[cut off at 1,024 tokens]" and then the answer's text
    And the run's use counts 1 call to the second model and 1 cut off

  Scenario: B164.4 A cut-off answer of a route with no cap names the model's limit
    Given a second model with no output cap whose answers end at the cap
    When the agent's code asks the second model once
    Then the code reads a first line "[cut off at the model's limit]" and then the answer's text

  Scenario: B164.6 The seconds run from the first ask sent to the last answered
    Given a second model capped at 1024 output tokens that answers "Yes: the agent transferred."
    And a clock that reads 100.0, 104.0, 110.0 and 131.5 as two asks are sent and answered
    When the second model is asked twice
    Then the second model's asks took 31.5 seconds

  Scenario: B164.6 A run that asked the second model nothing holds zeros
    Given a second model capped at 1024 output tokens that answers "Yes: the agent transferred."
    When the agent's code asks the second model nothing
    Then the run's use counts 0 calls to the second model and 0 cut off
    And the run's use holds 0.0 seconds of the second model

  Scenario: B164.6 A run that asked the second model holds the seconds its asks took
    Given a second model capped at 1024 output tokens that answers "Yes: the agent transferred."
    When the agent's code asks the second model once
    Then the run's use holds more than 0.0 seconds of the second model

  Scenario: B164.4 Every agent's ask says what the line means
    Given a second model capped at 1024 output tokens that answers "Yes: the agent transferred."
    When the agent's code asks the second model once
    Then the main model's first ask says what a first line "[cut off at" means
