Feature: Under the evidence protocol the lab continues a plan only on current evidence
  A spec that sets `harness.evidence` records a later observe as a batch of its own, reads a
  plan's symptom on the agent's current observations before the plan is continued, and plays
  nothing for a continued plan without an ask. The synthetic world's loops, through the
  runner. Design note 167.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a deciding spec for kai, dev with a check of 5 plays against 10 reference plays
    And the lab agent decides in 2 loops an experiment run
    And a context change for Kai that fixes its class on every task
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.6 After an adoption a plan is not continued on the plays of the old configuration
    Given the spec sets the evidence protocol
    And the lab agent chooses in loop 2: continue_plan plan=$plan:adopted
    When the experiment plays its deciding loops
    Then loop 2's move "continue_plan" was refused, saying "stale"
    And loop 2's move "continue_plan" was refused, saying "ask for a different diagnosis"
    And no held-out replay was played in loop 2

  Scenario: B167.6 After a fresh observe the symptom has vanished and the plan is not continued
    Given the spec sets the evidence protocol
    And the lab agent chooses in loop 2: observe agents=kai; continue_plan plan=$plan:adopted; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 2's move "continue_plan" was refused, saying "vanished"
    And loop 2's move "continue_plan" was refused, saying "in 0 of"
    And no held-out replay was played in loop 2
    And loop 2 made no implement

  Scenario: B167.9 Without the protocol a later observe records no batch and a plan is continued as before
    Given the lab agent chooses in loop 2: observe agents=kai; continue_plan plan=$plan:adopted
    When the experiment plays its deciding loops
    Then loop 2 recorded no observation batch
    And loop 2's moves hold "continue_plan" and then "implement"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.23 A later observe is recorded as a batch on the configuration in effect
    Given the spec sets the evidence protocol
    And the lab agent chooses in loop 2: observe agents=kai
    When the experiment plays its deciding loops
    Then loop 2 recorded an observation batch of Kai on the configuration loop 1 adopted
    And Kai's survey of loop 1 is recorded as it was

  Scenario: B167.14 The lab agent's ask holds the residual reading of the plan in effect
    Given the spec sets the evidence protocol
    And the lab agent chooses in loop 2: observe agents=kai; continue_plan plan=$plan:adopted
    When the experiment plays its deciding loops
    Then an ask of the lab agent in loop 2 holds a residual that reads "vanished"

  Scenario: B167.7 A plan whose symptom still occurs is continued, and its change set is asked for
    Given the spec sets the evidence protocol
    And the context change for Kai fixes nothing after all
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: observe agents=kai; continue_plan plan=$plan:adopted; implement plan=$plan:adopted; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 2's moves hold "continue_plan" and then "implement"
    And the lab agent was asked for loop 2's implement
    And no held-out replay was played in loop 2
