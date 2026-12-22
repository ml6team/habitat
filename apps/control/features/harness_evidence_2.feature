Feature: Version 2 of the evidence protocol through the loop
  A spec of `harness.evidence: 2` gives the reducer every play of the lab, ranks candidates on
  the source snapshot, measures by assignments, reads every move from the current
  observations, keeps the check's reserve, reads the screen against itself and audits what it
  screens out. The synthetic world's loops, through the runner. Design note 169.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a deciding spec for kai, dev with a check of 5 plays against 10 reference plays
    And the lab agent decides in 2 loops an experiment run
    And a context change for Kai that fixes its class on every task
    And the spec sets the evidence protocol 2

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B169.1 Held-out replays change no candidate's failed source work
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4 replays=2; refuse
    When the experiment plays its deciding loops
    Then the evidence of loop 1 holds Kai's failed source work as it was before the replays
    And loop 1's candidates were ranked on the source

  Scenario: B169.6 A run_loop of the size in hand plays nothing and spends no move
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; run_loop tasks=4; refuse
    When the experiment plays its deciding loops
    Then loop 1's second "run_loop" is a memo that played nothing
    And loop 1's held-out replays hold 1 look
    And loop 1's memo counts against no ceiling

  Scenario: B169.7 A second look plays the next replicates, never the first again
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; run_loop tasks=4 replays=3; refuse
    When the experiment plays its deciding loops
    Then loop 1's held-out plays were asked with replicates 1, 2 and 3 of each task, each once an arm
    And loop 1's held-out replays record their assigned replicates

  Scenario: B169.10 After an adoption the adopted agent's class waits for an observe
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: diagnose; plan diagnoses=$diagnosis:kai; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 2's move "plan" was refused, saying "observe it first"
    And the diagnostic agent's question in loop 2 says Kai's observations are stale

  Scenario: B169.11 A screen that leaves no room for the check is refused
    Given the experiment's deadline leaves 50 minutes when loop 2 opens
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: observe agents=kai; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 2's move "observe" was refused, saying "the check's reserve"

  Scenario: B169.12 Three refusals of the lab runner's provider in one loop end the experiment
    Given the lab runner's provider refuses choices 1, 2 and 3 of loop 1
    When the experiment plays its deciding loops
    Then loop 1 counted 3 refusals of the provider
    And the experiment ended, saying "the lab runner's provider refused 3 times"
    And no refused choice was asked again

  Scenario: B169.13 An ambiguous screen needs a trial before run_loop
    Given the screen of Kai's change set is ambiguous
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; run_loop tasks=4; trial; run_loop tasks=4; refuse
    When the experiment plays its deciding loops
    Then loop 1's move "run_loop" was refused, saying "trial it first"
    And loop 1's moves hold "trial" and then "run_loop"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B169.17 Every held-out use is in the register, with its experiment, purpose, candidate and look
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; refuse
    When the experiment plays its deciding loops
    Then the register of loop 1 holds 3 held-out groups used once, by the experiment's held-out look 1
    And no held-out group of the class is fresh

  Scenario: B169.20 The candidates' record holds the ranking's factors and lines
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; refuse
    When the experiment plays its deciding loops
    Then loop 1's candidates record each candidate's score range, held-out groups and line
    And loop 1's candidates record the simple order

  Scenario: B169.21 A replay records its replicates and the identity it was played with
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; refuse
    When the experiment plays its deciding loops
    Then loop 1's held-out replay records the identity of its plays, every part known

  Scenario: B169.22 After an observe the adopted agent's class is read on the new batch
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: observe agents=kai; diagnose; end_experiment_run
    When the experiment plays its deciding loops
    Then the diagnostic agent's question in loop 2 names Kai's current plays
    And no candidate of loop 2 is left out as stale

  Scenario: B169.25 A check that started and did not finish is played first on resume
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=4; adopt
    And the lab agent chooses in loop 2: check; end_experiment_run
    And the run stops in the middle of loop 2's check
    When the experiment plays its deciding loops, each run twice
    Then on resume loop 2's check was played before the lab agent was asked again

  Scenario: B169.26 The screen's reading holds the start against itself
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; refuse
    When the experiment plays its deciding loops
    Then loop 1's screen holds the start against itself

  Scenario: B174.4 A screen that fixes a failure point says nothing of what it did not ask at
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; refuse
    When the experiment plays its deciding loops
    Then loop 1's screen move does not say what it did not ask at

  Scenario: B174.4 A screen that fixes nothing says it asked only at the located failures
    Given the screen of Kai's change set fixes nothing
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; refuse
    When the experiment plays its deciding loops
    Then loop 1's screen move says it asked only at the located failures

  Scenario: B169.27 A change set refused after a bad screen may be audited, and the audit decides nothing
    Given the screen of Kai's change set fixes nothing
    And the audit's draw selects Kai's change set
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; refuse
    When the experiment plays its deciding loops
    Then loop 1 played an audit trial of the refused change set
    And loop 1's result is "refused"

  Scenario: B169.29 An experiment run records what it ran with
    Given the lab agent chooses in loop 1: observe; end_experiment_run
    When the experiment plays its deciding loops
    Then the experiment run's start records the protocol 2, the start, the lab runner, the caps and each agent's digest
