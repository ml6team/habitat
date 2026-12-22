Feature: A person answers a waiting gate decision, in the terminal or in the Gate view
  `habitat approve` and `habitat decline` record the person's answer to a decision that
  waits; the Gate view's buttons do the same through a control route that exists only on a
  live control with a decisions token. Design note 054.

  Scenario: B054.13 A replay refuses every answer
    Given a workspace run with a supervised recommendation for "ava" on the context layer
    When a client posts an approval to a replay of it
    Then the answer is 405
    And the run's log is unchanged

  Scenario: B054.13 A live control refuses an answer without the person's token or for another run
    Given a workspace run with a supervised recommendation for "ava" on the context layer
    And control serves it live with a decisions token
    When a client posts an approval without the token
    Then the answer is 401
    When a client posts an approval with another token
    Then the answer is 401
    When a client posts an approval with the token for another run
    Then the answer is 409
    And the run's log is unchanged

  Scenario: B054.14 The Gate view's approval promotes the candidate, by the person
    Given a workspace run with a supervised recommendation for "ava" on the context layer
    And control serves it live with a decisions token
    When a client posts an approval with the token
    Then the answer is 200
    And the run's log gains ArtefactPromoted by a person and checks clean

  Scenario: B054.14 habitat approve promotes the latest waiting decision
    Given a workspace run with a supervised recommendation for "ava" on the context layer
    When habitat approve runs for "ava" on the context layer
    Then it exits 0
    And the run's log gains ArtefactPromoted by a person and checks clean

  Scenario: B054.14 habitat decline records the reason
    Given a workspace run with a supervised recommendation for "ava" on the harness layer
    When habitat decline runs for "ava" on the harness layer with the reason "not this week"
    Then it exits 0
    And the run's log gains PromotionDeclined by a person and checks clean

  Scenario: B054.12 habitat approve refuses a rejected candidate
    Given a workspace run with a gate rejection for "ava" on the context layer
    When habitat approve runs for "ava" on the context layer naming that decision
    Then it exits 1 saying the gate rejected it
    And the run's log is unchanged
