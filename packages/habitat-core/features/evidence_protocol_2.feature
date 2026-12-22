Feature: Version 2 of the evidence protocol: candidates ranked on the source, evidence bought once
  Under `harness.evidence: 2` a class is counted, made eligible and ranked on the source
  snapshot; a measurement is its assignments; the screen is read against itself; the check
  keeps its reserve; a new experiment names its start. Pure rules. Design note 169.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B169.1 Replays of a class change neither its failed work nor its rank
    Given source candidates "dev-transfers" failing 6 work keys of Dev and "dev-writes" failing 8
    And the experiment history replays one "dev-transfers" failure 100 times
    When the source candidates are ranked
    Then "dev-writes" ranks first
    And "dev-transfers" fails 6 work keys

  Scenario: B169.2 A survey case is in a class only when the query selects that case
    Given Dev's survey played task "t1" in runs "s0" and "s1", and only the case of run "s1" failed
    And the class query selects the case of task "t1" in run "s0" only
    When the class is counted on the survey
    Then it selects 1 case of which 0 failed
    And it fails 0 work keys

  Scenario: B169.3 Candidates whose ranges overlap are not ordered without saying so
    Given source candidates "dev-transfers" failing 7 work keys of Dev and "dev-writes" failing 7
    And a source candidate "kai-toggle" failing 7 work keys of Kai with 4 held-out groups
    When the source candidates are ranked
    Then the order of the three is not decided
    And the next observation names an observe of "dev, kai"

  Scenario: B169.4 A candidate that repeats a reverted result is not ranked
    Given source candidates "dev-transfers" failing 6 work keys of Dev and "kai-toggle" failing 4
    And a reverted result of Dev's context on the same 6 work keys as "dev-transfers"
    When the source candidates are ranked
    Then "dev-transfers" is left out, saying "reverted"
    And "kai-toggle" ranks first

  Scenario: B169.4 The same failed work twice is one opportunity
    Given source candidates "dev-transfers" failing 6 work keys of Dev and "dev-handoffs" failing the same 6
    When the source candidates are ranked
    Then "dev-handoffs" is left out, saying "the same failed work as dev-transfers"

  Scenario: B169.5 A larger ask than the class holds is sized to what it holds
    Given a class with 9 held-out targets
    When 12 tasks at 1 replay are assigned
    Then 9 targets are assigned, and the sizing says "of 12 asked: 9 are available"

  Scenario: B169.6 An ask that adds no assignment adds nothing
    Given a class with 9 held-out targets
    And 9 tasks at 1 replay were assigned and played
    When 9 tasks at 1 replay are assigned
    Then the measurement adds nothing

  Scenario: B169.7 Growing one replicate to three plays replicates 2 and 3 only
    Given a class with 4 held-out targets
    And 4 tasks at 1 replay were assigned and played
    When 4 tasks at 3 replays are assigned
    Then the missing assignments are replicates 2 and 3 of each target, on both arms
    And each missing replicate is played under its own work name, the same on a resume

  Scenario: B169.8 A recorded play stands in only when its whole identity is known and equal
    Given 8 targets held in the record with a known identity, and 1 target the record lacks
    When the arm without the change is read per assignment
    Then 8 assignments are read from the record and 1 is played
    And when the tool schema's digest changes, all 9 are played, saying "tools differs"
    And when the grader's version is unknown, all 9 are played, saying "grader is unknown"

  Scenario: B169.9 Two cohorts never pool
    Given 4 targets held in the record for one cohort
    When the same artefacts are read per assignment for another cohort
    Then all 4 are played, saying "cohort differs"

  Scenario: B169.11 A move that would leave no room for the check is refused
    Given 50 minutes left before the deadline and an adoption no check covered
    When a screen of about 20 minutes is weighed against a check of about 45
    Then the move is refused, saying "the check's reserve"
    And with 70 minutes left it is admitted

  Scenario: B169.13 An ambiguous screen needs a trial before a held-out reading
    Given an evidence spec of version 2 whose lab agent decides
    And a change set whose screen was ambiguous and which has no trial
    Then "run_loop" of it is refused, saying "trial it first"
    And after its trial "run_loop" of it is legal

  Scenario: B169.14 A version 2 spec names its start
    When a spec sets the evidence protocol 2 without a start
    Then it is refused, saying "harness.start"
    And with the start "baseline" it is accepted

  Scenario: B169.14 A checkpoint whose adoption is not verified cannot be a start
    Given an experiment whose last loop adopted a change no check covered
    When it is weighed as a checkpoint
    Then it is refused, saying "not verified"

  Scenario: B169.15 Version 1 keeps its digest
    Then a spec of evidence protocol 1 has the digest it had before version 2

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B169.18 Each candidate says its held-out groups and both lines
    Given a source candidate "kai-toggle" failing 7 work keys of Kai with 4 held-out groups
    When the source candidates are ranked
    Then the line of "kai-toggle" says "4 held-out groups"
    And the line of "kai-toggle" says "note 166's line can be reached"
    And the line of "kai-toggle" says "the calibrated line needs 5"

  Scenario: B169.19 A class too small for a verified claim is a candidate for exploration
    Given a source candidate "kai-toggle" failing 7 work keys of Kai with 3 held-out groups
    When the source candidates are ranked
    Then "kai-toggle" is a candidate for exploration, saying "cannot reach a verified claim with 3 held-out groups"

  Scenario: B169.19 One loop an experiment run takes an exploration candidate
    Given an evidence spec of version 2 whose lab agent decides
    And a diagnosis that is a candidate for exploration, and one loop of the experiment run took one
    Then "plan" of it is refused, saying "exploration"

  Scenario: B169.26 The screen reads the start against itself by the same rule
    Given a failure point where the start was right 3 of 10 times, and 5 of 10 when asked again
    And a guard point where the start was right 9 of 10 times, and 9 of 10 when asked again
    When the start is read against itself
    Then 1 of 1 failure points reads fixed, and 0 of 1 guard points broken
    And a change that fixes 1 failure point is ambiguous
