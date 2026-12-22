Feature: Under the evidence protocol a plan is continued only on current evidence
  A spec that sets `harness.evidence` reads the record as four records. A plan is continued
  only when its symptom is in the agent's current observations, a continued plan plays
  nothing without an ask, and a plan is in effect by the check ledger. Design note 167.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.9 The evidence protocol without a screen is refused
    Given a harness spec with the evidence protocol, a lab agent and no screen
    When it is loaded
    Then it is refused at "evidence", saying "harness.screen"

  Scenario: B167.9 The evidence protocol without a lab agent is refused
    Given a harness spec with the evidence protocol, a screen and no lab agent
    When it is loaded
    Then it is refused at "evidence", saying "harness.lab"

  Scenario: B167.9 A protocol version that does not exist is refused
    Given a harness spec with the evidence protocol at version 2
    When it is loaded
    Then it is refused at "evidence", saying ""

  Scenario: B167.9 A spec without the protocol is recorded without the field
    Given a harness spec with a screen, a lab agent and no evidence protocol
    When it is loaded
    Then it loads, and its record names no evidence

  Scenario: B167.9 The protocol beside a screen and a lab agent loads
    Given a harness spec with the evidence protocol, a screen and a lab agent
    When it is loaded
    Then it loads with the evidence protocol at version 1

  Scenario: B167.9 Without the protocol a plan is continued as before
    Given a loop's state without the protocol whose adopted plan's symptom vanished
    Then the legal moves hold "continue_plan"
    And a continue_plan of that plan is made

  Scenario Outline: B167.6 A plan is not continued when its symptom is not in the current observations
    Given a loop's state under the protocol whose adopted plan's symptom "<reading>"
    Then the legal moves hold no "continue_plan"
    And a continue_plan of that plan is refused, saying "<reading>"
    And the refusal says "ask for a different diagnosis"

    Examples:
      | reading    |
      | vanished   |
      | stale      |
      | unobserved |

  Scenario: B167.6 The refusal names the failure kinds that remain
    Given a loop's state under the protocol whose adopted plan's symptom "vanished"
    Then a continue_plan of that plan is refused, saying "wrong_write 5"

  Scenario: B167.6 A plan with no residual reading is not continued under the protocol
    Given a loop's state under the protocol whose adopted plan has no residual reading
    Then the legal moves hold no "continue_plan"
    And a continue_plan of that plan is refused, saying "no residual reading"

  Scenario: B167.7 A continued plan plays nothing without an ask
    Given a loop's state under the protocol whose adopted plan's symptom "reproduces"
    Then the legal move "continue_plan" says "you choose each move"
    And the legal move "continue_plan" says no "without asking you"

  Scenario: B167.8 A plan whose adopting loop was reverted is not in effect
    Given loop 1 adopted the plan "p1" and loop 2 adopted the plan "p2"
    And a check reverted loop 2
    Then the plans in effect are "p1"

  Scenario: B167.8 An older result cannot make a reverted plan active
    Given loop 1 adopted the plan "p1" and loop 2 adopted the plan "p2"
    And a check reverted loop 2
    And loop 2's result is read again after the check
    Then the plans in effect are "p1"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.6 A plan whose symptom reproduces is continued
    Given a loop's state under the protocol whose adopted plan's symptom "reproduces"
    Then the legal moves hold "continue_plan"
    And a continue_plan of that plan is made

  Scenario: B167.7 A continued plan's change set is the lab agent's to ask for
    Given a loop's state under the protocol whose adopted plan was continued in this loop
    Then the legal moves hold "implement"
    And an implement of that plan is made

  Scenario: B167.14 The lab agent is shown each residual reading
    Given a loop's state under the protocol whose adopted plan's symptom "vanished"
    Then the state's residual of that plan says "in 0 of 11 current plays"
