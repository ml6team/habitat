Feature: The environment designer asks the meter before every call and stops on a spent budget
  The designer's model calls are admitted by the search's job API like a learner's
  reflection calls. A refusal, or a spent gateway budget, ends the search with what it found
  so far, never as a scored rollout. The job API is scripted and the designer's model a
  stand-in. Design note 103.

  Scenario: B103.4 A refused designer call is never made
    Given a scripted job API that refuses designer calls with 409 "meter" from the 2nd on
    When an environment search runs with 2 designs per target
    Then the designer's model answered 1 call
    And the search's result says it stopped for "meter"

  Scenario: B103.5 A spent gateway budget ends the search without a scored rollout
    Given a designer's model whose first call the gateway answers 429 with the budget marker
    When an environment search runs
    Then the call was not retried
    And no rollout was scored for it
    And the search's result says it stopped for "gateway_budget"
