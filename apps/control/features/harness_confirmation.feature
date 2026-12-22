Feature: A claim is registered and confirmed once, at an experiment run's end
  Under a spec's `harness.confirm` an experiment run that ends with an adoption in effect
  registers one confirmation of the configuration in effect against its start, after the end
  check, and plays it on fresh held-out groups. The synthetic world's loops, through the
  runner. Design note 170.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a deciding spec for kai, dev with a check of 5 plays against 10 reference plays
    And the lab agent decides in 2 loops an experiment run
    And a context change for Kai that fixes its class on every task
    And the spec sets the evidence protocol 2

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B170.9 A spec without harness.confirm registers and plays no confirmation
    Given Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then no confirmation was registered
    And no replay was played for a confirmation

  Scenario: B170.1 No group the experiment measured on is in the split manifest
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then the confirmation's split manifest holds none of the tasks the held-out replays played
    And the confirmation's split manifest holds 12 groups

  Scenario: B170.3 Too few fresh groups end in insufficient evidence and play nothing
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 3 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then the confirmation reads "insufficient evidence"
    And it says "3 fresh groups: the calibrated line needs 5 even if every one is won"
    And no replay was played for a confirmation

  Scenario: B170.4 A resumed run plays the registered confirmation once
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops, each run twice
    Then one confirmation was registered and read once
    And the confirmation's replays played each group once an arm

  Scenario: B170.19 Without an adoption in effect nothing is confirmed
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; refuse
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then no confirmation was registered

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B170.19 An adoption in effect is confirmed after the end check
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then the confirmation was registered after the end check and before the experiment run's end
    And it registers Kai's configuration in effect against the experiment run's start
    And the confirmation reads "confirmed"
    And it says "12 won, 0 lost, 0 tied of 12 fresh groups"
    And it says "note 166's line on the same groups: would verify"
    And the confirmation read the end check's visits as slices

  Scenario: B170.20 The confirmation's plays are uses in the register
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then the confirmation's replays have the purpose "confirmation"
    And the register over the experiment's replays shows every group of the manifest used

  Scenario: B170.21 The report gives the confirmation beside the claims
    Given the spec confirms the experiment runs with at most 12 groups
    And Kai holds 12 fresh held-out tasks beyond its survey, each failing by a transfer
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: end_experiment_run
    When the experiment plays its deciding loops
    Then the experiment run's report gives "registered confirmation: 12 won, 0 lost, 0 tied of 12 fresh groups" under its claims
    And the experiment run's report says "per-loop gains are not added into a claim"
