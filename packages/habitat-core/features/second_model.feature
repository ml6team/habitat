Feature: The reading roles of the harness's agents in the workspace and the gateway's plan
  The second model of the harness's agents is the route of a role of its own, `read.<agent>`.
  A role's name may start with `read`, the gateway's plan serves the route to that role's key
  alone, and a move's record and an agent's use hold what the second model cost. Pure: no
  gateway and no model. Design note 164.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B164.7 Another role's key may not call a reading route
    Given the gateway's plan for the commerce demo on the profile "workstation_fast"
    Then the key of "reflect.gepa" may not call "read.diagnostic"
    And the key of "agent.kai.resolve" may not call "read.diagnostic"

  Scenario: B164.1 A lab runner never serves a reading role
    Then "read.diagnostic" is none of the lab runner's roles

  # --- What happens ---------------------------------------------------------------------------

  Scenario: B164.1 A role's name may start with read
    Then "read.diagnostic" is a role's name
    And "read.*" is a route pattern

  Scenario: B164.7 The plan serves each reading route to its own key
    Given the gateway's plan for the commerce demo on the profile "workstation_fast"
    Then the plan has a route for "read.diagnostic", "read.performance", "read.tracker" and "read.lab"
    And the key of "read.diagnostic" may call "read.diagnostic" and nothing else

  Scenario: B164.6 A move's record omits the second model's fields when they are zero
    Given a move that asked the second model nothing
    Then its record holds no field of the second model
    And read back it holds 0 asks, 0 seconds and 0 cut off

  Scenario: B164.6 A move's record holds the second model's asks, seconds and cut-off answers
    Given a move that asked the second model 11 times in 42.5 seconds with 3 cut off
    Then read back it holds 11 asks, 42.5 seconds and 3 cut off

  Scenario: B164.6 An agent's use holds the second model's seconds and cut-off answers
    Given an agent's use of 19 calls to the second model in 575.0 seconds with 6 cut off
    Then read back it holds 575.0 seconds and 6 cut off
