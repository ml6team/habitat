Feature: Environment variants are scored by learnability and adopted by a person
  A variant's score is the expected learnability of its pass rate. A curriculum goes live only
  when a person adopts it, or the system inside a quarantined experiment run. Design note 027.

  Scenario: B027.6 The system may not adopt a curriculum outside an experiment run
    Given a run with a solvable variant scored for retail
    When the system adopts it in the workspace run
    Then the log refuses the adoption as needing a person

  Scenario: B027.6 A variant that was not scored solvable may not be adopted
    Given a run with a variant the grader found unsolvable
    When a person adopts it
    Then the log refuses the adoption naming the variant

  Scenario: B027.6 A person adopts a curriculum, and the system may in an experiment run
    Given a run with a solvable variant scored for retail
    When a person adopts it
    Then retail's curriculum holds that variant
    Given an experiment run with a solvable variant scored for retail
    When the system adopts it in the experiment run
    Then retail's curriculum holds that variant

  Scenario Outline: B027.7 Learnability peaks at half the rollouts passing
    When the score is computed for <passes> passes in <rollouts> rollouts
    Then it is <score>

    Examples:
      | passes | rollouts | score  |
      | 0      | 0        | 0.6667 |
      | 2      | 4        | 0.8571 |
      | 0      | 4        | 0.4762 |
      | 4      | 4        | 0.4762 |
      | 4      | 8        | 0.9091 |
