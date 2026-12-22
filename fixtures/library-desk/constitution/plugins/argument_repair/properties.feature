Feature: argument_repair's properties hold for every generated call
  Human-owned (design note 052). Each scenario draws calls from the suite runner's seeded
  generator: tool schemas of every JSON type, with plain, mistyped, schema-wrapped, garbled,
  copied-schema and undeclared arguments.

  Scenario: Repair answers every call with a valid decision
    When 200 generated calls are made with seed 7
    Then every generated decision is valid

  Scenario: Repair never refuses a call
    When 200 generated calls are made with seed 11
    Then no generated call is refused

  Scenario: Repair never invents a value
    When 200 generated calls are made with seed 13
    Then no generated argument is invented

  Scenario: Repair is idempotent
    When 200 generated calls are made with seed 17
    Then repairing a repaired call changes nothing

  Scenario: Repair is deterministic
    When 100 generated calls are made with seed 19
    Then the same call gets the same decision
