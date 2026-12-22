Feature: A harness names only agents seated alone at a store, and says so before anything is played
  A harness or classes spec changes one agent at a time, so every agent it names serves a store
  of the environment alone. The check is made when the spec is checked against the
  environment's seating (`--plan`, and a run's start), before a baseline condition or a
  starting checkpoint is played. Design note 174.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B174.1 A harness spec that names an agent of a team is refused when it is checked
    Given the overnight harness spec naming kai and gus
    And an environment where kai serves telecom alone and gus, jun and lena serve retail
    When the spec is checked against the environment's seating
    Then it is refused naming "harness.agents" with "gus serves retail with jun and lena"

  Scenario: B174.1 A harness spec that names an agent the environment seats nowhere is refused
    Given the overnight harness spec naming kai and nadia
    And an environment where kai serves telecom alone and gus, jun and lena serve retail
    When the spec is checked against the environment's seating
    Then it is refused naming "harness.agents" with "the environment seats nadia at no store"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B174.1 Agents seated alone are accepted
    Given the overnight harness spec naming kai and fatima
    And an environment where kai serves telecom alone, fatima banking_knowledge alone and gus, jun and lena serve retail
    When the spec is checked against the environment's seating
    Then it is accepted

  Scenario: B174.1 A check made without the seating refuses nothing for it
    Given the overnight harness spec naming kai and gus
    When the spec is checked with no seating
    Then it is accepted
