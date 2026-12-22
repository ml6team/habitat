Feature: The agents say what would show them wrong, through the loop
  Under version 2 of the evidence protocol control checks what the diagnostic and performance
  agents claim against the source and the agent's tools, the retry rule reads a reverted
  result's hypothesis, and the lab agent's state holds the tracked interventions its
  candidates' keys retrieve. The synthetic world's loops, through the runner. Design note 171.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a deciding spec for kai, dev with a check of 5 plays against 10 reference plays
    And the lab agent decides in 2 loops an experiment run
    And a context change for Kai that fixes its class on every task
    And the spec sets the evidence protocol 2

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B171.1 A diagnosis that claims every transfer is no candidate when a passing case hands over
    Given Kai's passing tasks "t7, t8" hand the customer over
    And Kai's diagnosis claims every case of its symptom is a mistake
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 1's move "plan" was refused, saying "is a mistake, and 2 passing cases of the source hand over: a required handoff that succeeded"
    And no plan was recorded

  Scenario: B171.2 A tooling diagnosis is no candidate, and the experiment run leaves it for the platform
    Given Kai's diagnosis names the lever tooling
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 1's move "plan" was refused, saying "a tooling recommendation: no change of an agent is planned"
    And no plan was recorded
    And the experiment run's report says "a tooling recommendation for kai"

  Scenario: B171.3 A plan that hides a tool without its slice and test is not recorded
    Given Kai's plan hides "cancel_reservation"
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 1's move "plan" failed, saying "hiding cancel_reservation needs the work that requires it as a slice and a test that it is preserved"
    And no plan was recorded

  Scenario: B171.4 A plan that needs a tool Kai lacks is a capability request, and implementing it is refused
    Given Kai's tools are "get_customer, transfer_to_human"
    And Kai's plan needs "book_flight"
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 1's move "implement" was refused, saying "an absent tool is a capability request, never an experiment: book_flight"
    And no change set was recorded
    And the experiment run's report says "a capability request for kai: book_flight"

  Scenario: B171.5 B171.6 A reverted intervention's retry is left out, and another agent's candidate leads
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 3 loops an experiment run
    And the diagnoses are worded anew from loop 3
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: revert
    And the lab agent chooses in loop 3: observe; diagnose; plan diagnoses=$diagnosis:kai; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 3's move "plan" was refused, saying "a retry needs a changed hypothesis"
    And loop 3's candidates lead with Dev's and leave Kai's out, saying "was reverted"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B171.1 A diagnosis that claims most transfers keeps its candidacy, its counterexamples counted
    Given Kai's passing tasks "t7, t8" hand the customer over
    And Kai's diagnosis claims most cases of its symptom are mistakes
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then a plan was recorded for Kai
    And the lab agent's state in loop 1 says "its symptom: 2 counterexamples on the source"

  Scenario: B171.3 A plan that hides a tool with its slice and test is recorded
    Given Kai's plan hides "cancel_reservation" with a slice about it and a test naming it
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then a plan was recorded for Kai

  Scenario: B171.4 With Kai's tools unknown, a plan that needs a tool is recorded and says so
    Given Kai's plan needs "book_flight"
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then a plan was recorded for Kai
    And the lab agent's state in loop 1 says "needs book_flight"

  Scenario: B171.8 After a revert the lab agent's state retrieves the reverted intervention by its keys
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 3 loops an experiment run
    And the diagnoses are worded anew from loop 3
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: revert
    And the lab agent chooses in loop 3: observe; diagnose; end_experiment_run
    When the experiment plays its deciding loops
    Then the lab agent's state in loop 3 says "learning loop 1: context of kai: reverted"

  Scenario: B171.10 Under version 1 a claim of every case refuses nothing
    Given the spec sets the evidence protocol 1
    And Kai's passing tasks "t7, t8" hand the customer over
    And Kai's diagnosis claims every case of its symptom is a mistake
    And Kai's plan hides "cancel_reservation"
    And the lab agent chooses in loop 1: observe; diagnose; plan; end_experiment_run
    When the experiment plays its deciding loops
    Then a plan was recorded for Kai
