Feature: The control plane runs town days, builds score matrices and compares regimes
  `habitat town run` drives the engine with an executor into its own run; `habitat town matrix`
  records real attempts per configuration class; the allocation experiment replays each regime
  over the matrix. Design notes 031 and 032.

  Scenario: B031.4 A synthetic day is reproducible and replayable
    Given the reference workspace
    When a synthetic town day runs twice into two runs with the same seed
    Then the two logs are equal
    And each log loads without problems

  Scenario: B031.1 A live town day runs real episodes on train tasks
    Given the reference workspace with fake env, rollout and grader services
    When a live town day runs for two simulated hours
    Then every episode the services ran was a train task
    And every completed case was graded by the grader and has its trajectory archived

  Scenario: B032.9 A score matrix is built from real episodes, once per class
    Given the reference workspace with fake env, rollout and grader services
    When a score matrix is built with 2 tasks and 2 attempts per department
    Then the services ran 2 attempts of 2 train tasks per department for one configuration class
    And building it again runs no episode and gives the same matrix id

  Scenario: B032.9 The allocation experiment folds a report from its runs
    Given the reference workspace and a score matrix
    When the allocation experiment runs with the rule planner
    Then each arm and seed is a quarantined run that starts with ExperimentStarted
    And every measure in the report equals the value recomputed from the runs' logs
    And the report names the matrix and its class assumption
