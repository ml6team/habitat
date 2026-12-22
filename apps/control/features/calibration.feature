Feature: habitat experiment principle-3 reports the simulation gap across the runs
  The calibration reads every run that is not a quarantined experiment arm, takes the
  counterpart of each graded episode from its archive or its visit, and prints one row per
  department and what to collect. Design note 058.

  Scenario: B058.7 The report reads every non-quarantined run and the archives' counterparts
    Given a data directory with a workspace run of 2 simulated retail episodes
    And a visit run with 1 human-played retail episode on the same task
    And a quarantined experiment arm with 1 simulated retail episode
    When habitat experiment principle-3 runs with the report only
    Then it prints a retail row with 2 simulated and 1 human episodes
    And it prints the advice for the departments without human episodes
