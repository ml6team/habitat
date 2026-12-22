Feature: A measurement is a list of assignments, and evidence is bought once
  A measurement is a list of (target, replicate, arm), built before any is played. The
  record is read per assignment and every miss has a reason. Design note 167, part 7.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.11 A request for tasks that do not exist is sized to those that do
    Given 9 available held-out targets
    And every target is measured once in both arms
    When a measurement of 12 tasks at 1 replicate is asked
    Then it is sized to 9 tasks
    And nothing is left to play
    And it is a request that adds nothing

  Scenario: B167.12 The same artefacts on another cohort share no play
    Given 9 available held-out targets
    And the record holds a play of every target for the cohort "class-a"
    When the unchanged arm is read from the record for the cohort "class-b"
    Then 0 assignments are read from the record
    And every miss says "cohort differs"

  Scenario: B167.22 An unknown part of a play's identity misses
    Given 9 available held-out targets
    And the record holds a play of every target for the cohort "class-a"
    When the unchanged arm is read from the record with no grader version
    Then 0 assignments are read from the record
    And every miss says "grader is unknown"

  Scenario: B167.22 A changed tool schema misses
    Given 9 available held-out targets
    And the record holds a play of every target for the cohort "class-a"
    When the unchanged arm is read from the record with the tools "sha256:changed"
    Then 0 assignments are read from the record
    And every miss says "tools differs"

  Scenario: B167.21 A resume repeats no assignment
    Given 9 available held-out targets
    When a measurement of 9 tasks at 2 replicates is asked
    And it is paused after 7 assignments and asked again
    Then the two lists together are the first list, with no assignment twice

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.21 Growing one replicate to three draws replicates two and three
    Given 9 available held-out targets
    And every target is measured once in both arms
    When a measurement of 9 tasks at 3 replicates is asked
    Then 36 assignments are left to play
    And they are of the replicates "2, 3" only

  Scenario: B167.22 Eight targets the record holds and one it lacks play one
    Given 9 available held-out targets
    And the record holds a play of 8 targets for the cohort "class-a"
    When the unchanged arm is read from the record for the cohort "class-a"
    Then 8 assignments are read from the record
    And 1 assignment is played, its miss saying "no recorded play"

  Scenario: B167.22 A play read from the record costs nothing new and times nothing
    Given 9 available held-out targets
    And the record holds a play of 8 targets for the cohort "class-a"
    When the unchanged arm is read from the record for the cohort "class-a"
    Then the plays read from the record charge 0 new tokens
    And none of them is a latency control
