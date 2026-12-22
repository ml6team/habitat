Feature: The envelope says what each layer may change, and a person decides strict layers
  `constitution/envelope.yaml` is a typed constitution file. A candidate may differ from
  the incumbent only in what its layer's section lists, a changed step limit stays within
  the cap, and a candidate on a strict layer is held for a person whatever the evidence.
  Design note 040.

  Scenario: B040.1 A harness candidate that changes a setting the envelope does not list is outside it
    Given an envelope whose harness section may change only "middleware"
    And the seed profile of "ava"
    When a candidate of "ava" turns on "argument_repair" and sets the step limit to 20
    Then the envelope names "max_steps"
    And the envelope does not name "middleware"

  Scenario: B040.1 A changed step limit above the cap is outside the envelope
    Given the default envelope
    And the seed profile of "ava"
    When a candidate of "ava" sets the step limit to 35
    Then the envelope names "cap of 30"

  Scenario: B040.1 Keeping the seed's step limit is not a change
    Given the default envelope
    And the seed profile of "ava"
    When a candidate of "ava" turns on "argument_repair" and keeps the step limit
    Then the envelope names nothing

  Scenario: B040.1 Another agent's profile is outside the envelope
    Given the default envelope
    And the seed profile of "ava"
    When a candidate of "ben" turns on "argument_repair" and keeps the step limit
    Then the envelope names "belongs to 'ben'"

  Scenario: B040.1 A context candidate may change only what the context section lists
    Given an envelope whose context section may change only "lessons"
    When a context candidate of "ava" changes its instructions
    Then the envelope names "instructions"

  Scenario: B040.2 A strict layer's candidate is held for a person, even in autonomous mode
    Given evidence within every bound of the gate policy
    When the gate decides in autonomous mode on a strict layer
    Then the outcome is "hold"
    And the envelope reason says a person decides

  Scenario: B040.2 The same evidence on a standard layer promotes
    Given evidence within every bound of the gate policy
    When the gate decides in autonomous mode on a standard layer
    Then the outcome is "promote"

  Scenario: B040.3 An envelope with an unknown layer or a misspelled invariant is refused
    When an envelope with the layer "weights" is loaded
    Then it is refused naming "weights"
    When an envelope whose harness may not "add_tool" is loaded
    Then it is refused naming "may_not"

  Scenario: B040.3 The environment layer is strict by default
    Given the default envelope
    Then the layer "environment" is strict
    And the layers "context" and "harness" are standard

  Scenario: B121.9 An envelope that still names the removed model layer is refused
    When an envelope with the layer "model" is loaded
    Then it is refused naming "model"

  Scenario: B040.10 Logs written before Phase 5 still verify
    Given the logs recorded before Phase 5
    When they are loaded
    Then every hash verifies
