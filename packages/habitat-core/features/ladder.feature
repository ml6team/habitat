Feature: The testing ladder's rules
  A code candidate climbs static checks, the people's suite, sealed properties, a replay with a
  differential diff, and canaries, cheapest first; a failed rung ends the climb. Pure. Design
  note 109 §6.

  Scenario: B109.2 A failed rung ends the climb
    Given a candidate whose suite failed
    When the next rung is chosen
    Then there is none, and the climb's outcome names the suite and its failing case

  Scenario: B109.5 A divergence on a passing episode that the manifest does not predict fails
    Given a replay in which the candidate refused a call of the train episode "t3", which passed under the parent
    And a manifest that predicts fixes for "t1" only
    When the replay is judged
    Then it fails naming "t3" and the refused call

  Scenario: B109.5 A divergence on a predicted episode passes
    Given a replay in which the candidate changed a call of the train episode "t1", which failed under the parent
    And a manifest that predicts fixes for "t1"
    When the replay is judged
    Then it passes

  Scenario: B109.6 A guard that refuses an allow-case is a phantom guardrail
    Given a canary call from the passing train episode "t2" that the candidate refuses
    When the canaries are judged
    Then they fail as a phantom guardrail naming the call
