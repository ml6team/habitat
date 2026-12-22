Feature: Allocation regimes decide who works which case
  Fixed keeps agents home, the dispatcher samples who is likely to verify, and self-organised
  agents follow their own plans. A score matrix of recorded attempts gives every regime the
  same skill to work with. Design note 032.

  Scenario: B032.1 Under the fixed regime nobody leaves home
    Given the reference floor with a flooded retail queue under the fixed regime
    When a day runs
    Then no agent ever moves

  Scenario: B032.2 No regime sends an agent without a badge or to a taken seat
    Given the reference floor with a flooded retail queue
    When a day runs under each regime
    Then no agent is sent to a department it lacks the badge for
    And no agent is sent to a seat that is taken or reserved

  Scenario: B032.3 A waiting visitor is served first
    Given a retail queue with two older cases and a visitor's case
    When an idle retail agent is allocated
    Then it takes the visitor's case

  Scenario: B032.4 The dispatcher is reproducible and prefers no walk
    Given two equal idle agents, one seated in retail and one in telecom, and a retail case
    When the dispatcher allocates twice with the same seed
    Then it chooses the same agent both times
    And it chooses the agent already seated in retail

  Scenario: B032.5 The dispatcher sends help to a flooded department
    Given the reference floor with a flooded retail queue and an idle badge holder elsewhere
    When the dispatcher allocates
    Then at least one agent from another room walks to retail
    When the fixed regime allocates the same world
    Then no agent walks

  Scenario: B032.6 Agents with the same context, harness and models share a class
    Given two agents with equal instructions, lessons, harness and model routes
    Then their configuration classes are equal
    When one of them gains a lesson
    Then their configuration classes differ

  Scenario: B032.7 The matrix executor answers with a recorded attempt
    Given a score matrix with two attempts for retail task 5
    When the matrix executor answers a case of retail task 5
    Then the outcome is one of the two recorded attempts
    And the same seed, case and agent always give the same attempt

  Scenario Outline: B032.8 An allocation spec that cannot run is refused
    Given an allocation spec with <problem>
    When it is loaded
    Then it is refused naming <named>

    Examples:
      | problem                          | named        |
      | an arm with an unknown regime    | the arm      |
      | no seeds                         | seeds        |
      | a department not in the workspace| departments  |
