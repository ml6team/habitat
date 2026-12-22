Feature: The model frontier: which options are worth playing, and which to drop
  Arms of one role (its options and the baseline's route) play the same selection tasks a
  batch at a time. After each batch each arm's probability of lying on the success and cost
  frontier is estimated from paired posterior samples, and anytime-valid e-processes say
  when one arm confidently dominates another. Pure functions on outcomes built in the test.
  Design note 106.

  Scenario: B106.5 An arm worse and costlier than another in every sample is off the frontier
    Given arm "small" resolved 30 of 30 tasks at $0.01 each
    And arm "large" resolved 0 of 30 tasks at $0.10 each
    When the frontier probabilities are estimated with seed 1
    Then "large" has frontier probability 0
    And "small" has frontier probability 1

  Scenario: B106.5 Two arms trading success against cost are both on the frontier
    Given arm "small" resolved 12 of 30 tasks at $0.01 each
    And arm "large" resolved 24 of 30 tasks at $0.10 each
    When the frontier probabilities are estimated with seed 1
    Then each arm has frontier probability above 0.9

  Scenario: B106.5 The same outcomes and seed give the same probabilities
    Given arm "small" resolved 15 of 30 tasks at $0.02 each
    And arm "large" resolved 17 of 30 tasks at $0.03 each
    When the frontier probabilities are estimated twice with seed 3
    Then both estimates are equal

  Scenario: B106.6 The success e-process seldom crosses 20 under the null
    Given two arms that each resolve a task with probability 0.6, independently
    When the success e-process runs over 300 tasks in 2000 simulated runs with seed 11
    Then it ever reaches 20 in at most 5% of the runs

  Scenario: B106.6 The success e-process finds a 20-point gap
    Given an arm resolving with probability 0.7 and another with probability 0.5
    When the success e-process runs over 300 tasks in 500 simulated runs with seed 12
    Then it reaches 20 in more than half of the runs

  Scenario: B106.7 An arm far off the frontier is dropped with its reason
    Given arm "small" resolved 30 of 30 tasks at $0.01 each
    And arm "large" resolved 0 of 30 tasks at $0.10 each
    When the batch's elimination runs
    Then "large" is dropped for its frontier probability
    And "small" plays on

  Scenario: B106.7 An arm dominated with confidence on both success and cost is dropped
    Given arms "small" and "large" played 60 paired tasks, "small" winning 25 discordant pairs and losing 2
    And "small" cost $0.01 and "large" $0.05 on every task
    When the batch's elimination runs
    Then "large" is dropped as dominated by "small", with both e-values at least 20

  Scenario: B106.8 The search stops when no arm is uncertain after a batch that dropped nothing
    Given surviving arms with frontier probabilities 0.97 and 0.95
    And the last batch dropped no arm
    When the stop rule is read
    Then the role's search stops

  Scenario: B106.8 An uncertain arm keeps the search going
    Given surviving arms with frontier probabilities 0.97 and 0.5
    And the last batch dropped no arm
    When the stop rule is read
    Then the role's search goes on
