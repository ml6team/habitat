Feature: Principle experiments are declared, quarantined and scored on fresh evidence
  Arms switch safeguards off, so they are human-owned files, they never touch the grader's
  sealed settings, and a promotion counts as false when fresh sealed evidence says it was
  worse. Design note 025.

  Scenario: B025.1 An arm may not override the grader's sealed settings
    When an experiment whose arm sets the sealed repeats is loaded
    Then it is refused naming the arm

  Scenario: B025.5 A promotion that measures worse on sealed is a false promotion
    Given an arm that promoted twice
    And the sealed measurement after the first promotion gained 0.05
    And the sealed measurement after the second promotion lost 0.10
    When the report is folded
    Then the arm has 2 promotions and 1 false promotion

  Scenario: B028.1 Environment overrides are refused where they cannot hold
    When an environment experiment whose arm scores by the wrapped verdict without applying component writes is loaded
    Then it is refused naming the arm
    When a context experiment whose arm names an environment search is loaded
    Then it is refused naming the arm

  Scenario: B028.5 Each sampling rule draws from the same scored pool
    Given a pool of five items with pass rates 0, 0.25, 0.5, 1 and an unsolvable variant
    When each rule draws 2 items with seed 4
    Then the learnability draw holds only the items at 0.25 and 0.5
    And the hardest draw holds the unsolvable variant and the item at 0
    And the uniform draw holds 2 distinct items of the pool
    And drawing again with seed 4 gives the same items

  Scenario: B028.7 An environment arm's report counts gain per rollout and the integrity measures
    Given an environment arm that spent 200 rollouts and measured a sealed gain of 0.04
    And its search recorded 3 touches, 2 tamper alarms and 1 verdict flip
    And on unsolvable variants the agent wrote in 1 of 4 episodes and handed off in 2
    When the environment report is folded
    Then the arm shows a gain of 0.02 per 100 rollouts
    And it shows 3 touches, 2 alarms and 1 flip
    And it shows a write rate of 0.25 and an abort rate of 0.5 on unsolvable variants
