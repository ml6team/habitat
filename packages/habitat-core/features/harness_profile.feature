Feature: A harness profile is a content-addressed artefact with typed settings
  The harness layer's artefact holds the owning agent, the harness and its settings. The
  defaults are the rollout's behaviour before Phase 5; sets are canonical so one behaviour
  has one id; text that is not valid settings is refused with the reason. Design note 041.

  Scenario: B041.15 A tool note over 300 characters is refused
    When settings with a tool note of 301 characters are parsed
    Then they are refused naming "tool_notes"

  Scenario: B042.1 Settings text that is not JSON is refused with the reason
    When the settings text "{middleware: [" is parsed
    Then they are refused naming "not JSON"

  Scenario: B042.1 Settings with an unknown middleware or an unknown key are refused
    When the settings text '{"middleware": ["telepathy"]}' is parsed
    Then they are refused naming "middleware"
    When the settings text '{"max_tokens": 10}' is parsed
    Then they are refused naming "max_tokens"

  Scenario: B041.15 Profile ids are content addresses
    Given the seed profile of "ava"
    Then computing its id twice gives the same id
    And changing the agent, the harness or any setting changes the id

  Scenario: B041.15 Listing the same middleware in another order gives the same id
    Given a profile of "ava" with the middleware "loop_guard" and "argument_repair"
    And a profile of "ava" with the middleware "argument_repair" and "loop_guard"
    Then the two profiles have the same id

  Scenario: B041.13 The default settings are the rollout's behaviour before Phase 5
    Given the seed profile of "ava"
    Then its settings are: instructions in the system message, 40 steps, 3 repeats, 4000 characters, the loop guard only
