Feature: The static check for version 2 hooks
  One standard-library rule set, shared by control, the learner, the rollout and the sandbox:
  version 2 hooks take (event, state), `run` takes (event, state, broker), `tools` takes
  nothing, and `broker` may only be called. Pure. Design note 108 §1.

  Scenario: B108.2 Storing the broker is refused
    Given version 2 source whose run() assigns broker to a module-level name
    When it is checked
    Then it is refused by the rule "broker" naming the line

  Scenario: B108.2 Returning or passing on the broker is refused
    Given version 2 source whose run() returns broker
    And version 2 source whose run() passes broker to a helper
    When they are checked
    Then both are refused by the rule "broker"

  Scenario: B108.2 A hook with the wrong parameters is refused
    Given version 2 source whose on_call takes one parameter
    When it is checked
    Then it is refused by the rule "hooks"

  Scenario: B108.2 Files and the environment stay out of reach
    Given version 2 source that imports "os" and calls "open"
    When it is checked
    Then it is refused by the rules "import" and "name"

  Scenario: B108.2 A well-formed composite tool passes
    Given version 2 source of a composite tool whose run() calls broker.call twice
    When it is checked
    Then it has no problems
