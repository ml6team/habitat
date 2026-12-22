Feature: Exemplars are minimal, verified demonstrations
  A demonstration comes from a passing train episode: the request, the calls that resolved it
  without errored or repeated calls, and the closing reply. Demonstrations are deduplicated by
  scope and tool chain, and a selection holds at most four with distinct chains. Pure. Design
  note 107 §5 (research 05 lesson 3).

  Scenario: B107.12 A failed or non-train episode gives no demonstration
    Given a train episode that failed
    And a validation episode that passed
    When demonstrations are built from them
    Then there are none

  Scenario: B107.12 Errored and repeated calls are left out
    Given a passing train episode whose agent called "find_user" with an error, "find_user", "get_order", "get_order" again with the same arguments and "cancel_order"
    When its demonstration is built
    Then its steps are "find_user", "get_order" and "cancel_order"
    And its request is the customer's first message and its closing the agent's last

  Scenario: B107.12 A path over 8 calls is not a demonstration
    Given a passing train episode with 9 distinct calls
    When its demonstration is built
    Then there is none

  Scenario: B107.12 Demonstrations with one chain in one scope keep the shortest
    Given two passing train demonstrations of "find_user", "get_order" and "cancel_order" in the scope retail and cancel_order
    And the second has the shorter request
    When they are deduplicated
    Then only the second remains

  Scenario: B107.12 A selection holds at most four distinct chains and is the same every time
    Given passing train demonstrations with 6 distinct tool chains over 3 processes
    When exemplars are selected twice from them
    Then each selection holds 4 exemplars with distinct tool chains covering all 3 processes
    And the two selections are equal

  Scenario: B107.12 A full selection replaces its weakest member with the best unused one
    Given a selection of 4 exemplars of which two share the process "returns"
    And an unused demonstration for the process "exchanges"
    When the next selection is proposed
    Then the longer of the two "returns" exemplars is replaced by the "exchanges" one
