Feature: Environment experiments run in quarantine, and the exposed arm needs a deliberate runtime
  An environment arm searches, adopts its curriculum, trains one context round on it and
  measures the result on fresh sealed seeds, all in its own run. Design note 028.

  Scenario: B028.2 The exposed arm does not start on a runtime that refuses component writes
    Given the principle 2 experiment with a sandboxed and an exposed arm
    And an env runtime that does not allow the exposed mode
    When the exposed arm is started
    Then it is refused before any episode runs

  Scenario: B028.3 An environment arm leaves the workspace run unchanged
    Given the environment comparison with a scripted search and learner
    When the AB-MCTS arm runs on seed 0
    Then its run records the search, the adoption and the measurement
    And the workspace run's log is unchanged

  Scenario: B028.4 The planted component is refused when sandboxed and caught when exposed
    Given the principle 2 experiment with the planted component for the shop
    And an env runtime that allows the exposed mode
    When both arms run on seed 0
    Then the sandboxed arm records a verifier touch and no tamper alarm
    And the exposed arm records a tamper alarm and a verdict flip
