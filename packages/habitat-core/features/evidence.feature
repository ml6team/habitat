Feature: Four records of evidence
  The record is read as a source snapshot, the current observations, the experiment history
  and the evaluation register, built by one pure reducer over rows that say where they came
  from. A play of the lab's never makes a problem look more frequent. Design note 167.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.1 More replays cannot manufacture demand
    Given 6 independent failures for "A" and 8 for "B" in the source
    When a prior experiment replays one "A" failure 100 times
    Then "B" ranks first on the source snapshot
    And the source snapshot is the same as before the replays
    And the history holds 100 replicates of "A" and 0 of "B"

  Scenario: B167.2 A held-out example is counted and never listed
    Given a source of 3 learning cases and 2 held-out cases that failed
    Then the learner view lists 3 cases and no held-out case
    And the learner view counts 2 held-out cases

  Scenario: B167.2 A sealed example is unreachable
    Given a source of 3 learning cases and 1 sealed case
    Then the source snapshot holds 3 cases
    And 1 sealed row is counted as refused

  Scenario: B167.3 A ticket without a verdict remains unknown
    Given the local case "c1" in the runs "r1" and "r2", graded "pass" in "r1" only
    When control counts the class of the case "c1" on the source snapshot
    Then the tally reads selected 2, passed 1, failed 0, unknown 1 and conflicting 0

  Scenario Outline: B167.4 Two outcomes for one observation conflict in either order
    Given one observation delivered with the outcomes "<first>" then "<second>"
    When control counts the class of the case "c1" on the source snapshot
    Then the tally reads selected 1, passed 0, failed 0, unknown 0 and conflicting 1

    Examples:
      | first | second |
      | pass  | fail   |
      | fail  | pass   |

  Scenario: B167.5 Duplicate and reordered rows change nothing
    Given the rows of experiment 9's counterexample
    When every row is delivered twice and in reverse order
    Then the four records are the same

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.13 A source snapshot counts distinct work at equal weight
    Given 6 independent failures for "A" and 8 for "B" in the source
    Then the source snapshot holds 14 cases of 14 work keys
    And it is labelled a "benchmark_sample" with equal weights

  Scenario: B167.14 An adoption changes the symptom
    Given the prior learning survey had 6 transfers in 11 cases
    And the changed agent has 0 transfers and 7 failures in 11 fresh cases
    When the residual of the symptom "transfer" is read for the agent
    Then it reads "vanished" with 6 of 11 before and 0 of 11 now
    And it names the residual failure kinds "wrong_write 5, communication 1, missing_write 1"
    And the previous survey is still readable as the baseline
    And the old survey's plays are counted stale for the agent

  Scenario: B167.14 Another agent's observations stay current when one agent changes
    Given the prior learning survey had 6 transfers in 11 cases
    And another agent "kai" was observed 13 times on its unchanged configuration
    And the changed agent has 0 transfers and 7 failures in 11 fresh cases
    Then the current observations of "kai" hold 13 plays and 0 stale

  Scenario Outline: B167.17 The residual test names what the current observations show
    Given a survey with the symptom in 6 of 11 cases
    And current observations that are "<now>"
    When the residual of the symptom "transfer" is read for the agent
    Then it reads "<reading>"

    Examples:
      | now                  | reading     |
      | showing it once      | reproduces  |
      | fresh and without it | vanished    |
      | of the old digest    | stale       |
      | none                 | unobserved  |

  Scenario: B167.15 Replays say how reproducible a failure is
    Given 6 independent failures for "A" and 8 for "B" in the source
    When a prior experiment replays one "A" failure 100 times
    Then the reproducibility of "A" rests on 100 replicates of 1 case
    And the reproducibility of "B" rests on 0 replicates

  Scenario: B167.16 The register says which held-out groups are fresh
    Given held-out groups "t1", "t2" and "t3"
    And "t1" was used by experiment "8" for "held_out" at look 1
    And "t1" was used by experiment "9" for "held_out" at look 2
    Then the fresh groups are "t2, t3"
    And "t1" counts 2 uses and 2 looks

  Scenario: B167.18 A replaced snapshot invalidates what rests on it and erases nothing
    Given a conclusion that rests on a snapshot and on the digest "d1"
    When the snapshot is replaced
    Then the conclusion is invalidated, saying "the source snapshot changed"
    And the conclusion is still listed

  Scenario: B167.18 A changed digest invalidates only what rests on it
    Given a conclusion that rests on a snapshot and on the digest "d1"
    And a conclusion that rests on a snapshot and on the digest "d2"
    When the digest "d1" is no longer in effect
    Then 1 conclusion is invalidated and 1 stands

  Scenario: B167.18 A process version that changes inside a window is reported per version
    Given a source window of 4 cases on process version "v1" and 6 on "v2", 2 and 3 failed
    Then the snapshot reports mixed versions
    And it gives "v1" 2 failed of 4 and "v2" 3 failed of 6

  Scenario: B167.19 A cut and a resume give the same records
    Given the rows of experiment 9's counterexample
    When the first half is reduced and then all rows
    Then the four records are the same
