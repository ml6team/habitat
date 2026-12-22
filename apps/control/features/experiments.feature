Feature: Experiment arms run quarantined and are measured on fresh sealed seeds
  Each arm and seed is its own run with its own registry, started from the harness seed;
  arms that remove a safeguard cannot reach the workspace's agents. Design note 025.

  Scenario: B025.2 B025.3 An arm's promotion stays in its quarantined run
    Given the workspace run in which "ava" has the seed context active
    And an experiment with one arm and a learner whose candidate the gate promotes
    When the experiment runs for seed 0
    Then the arm's run starts with ExperimentStarted naming the spec's digest and the arm
    And the candidate is active in the arm's run
    And the workspace run's registry is unchanged

  Scenario: B025.4 A validation-only arm never asks for sealed evidence at the gate
    Given an experiment whose arm promotes on validation gain alone
    And a learner whose candidate passes one more validation task
    When the experiment runs for seed 0
    Then the grader was asked for sealed evidence only to measure

  Scenario: B025.6 Measurements use seeds the gate did not use
    Given an experiment with one arm and a learner whose candidate the gate promotes
    When the experiment runs for seed 0
    Then every measurement asked the grader for the measurement seeds
    And every gate decision asked the grader for the gate seeds
