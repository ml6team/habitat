Feature: The verification map: where a check is needed, measured
  For each department and kind of decision an agent made in a run's graded episodes, the map
  counts how often the decision was made, how often the grader found it wrong or missing, and
  of those failures the share each check tier flagged before the grader did. Its
  recommendation is the cheapest check whose misses are bounded within the row's tolerance:
  nothing, a programmatic check, a judge, or a person; a person, not enough evidence, when
  the row has too few decisions to bound anything. Bounds are exact binomial (Clopper-Pearson)
  at the gate's confidence. A tier the record does not hold is not measured, never zero.
  Pure. Design note 145 §3.

  Scenario: B145.17 A row with too few decisions to bound its failure rate goes to a person
    Given a policy whose "irreversible" class tolerates 2% of decisions
    And 20 graded episodes of "finance" that each made one "refund" write and passed
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "refund" has 20 decisions and 0 failures
    And its recommendation is "person_not_enough_evidence"

  Scenario: B145.17 A row under the policy's minimum number of decisions goes to a person
    Given a policy whose "reversible" class tolerates 10% of decisions and that asks for 500 decisions at least
    And 400 graded episodes of "finance" that each made one "update_address" write and passed
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" has its recommendation "person_not_enough_evidence"

  Scenario: B145.16 A row whose failure rate is bounded within tolerance needs no check
    Given a policy whose "reversible" class tolerates 10% of decisions
    And 200 graded episodes of "finance" that each made one "update_address" write, 1 of them wrong and flagged by nothing
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" has 200 decisions and 1 failures
    And its failure bound is the exact upper bound of 1 in 200 at confidence 0.95
    And its recommendation is "none"

  Scenario: B145.18 The cheapest tier that flagged every failure within tolerance is recommended
    Given a policy whose "reversible" class tolerates 10% of decisions
    And 100 graded episodes of "finance" that each made one "update_address" write, 20 of them missing it
    And the programmatic check flagged 5 of those failures and the judge flagged all of them
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" shows the programmatic check flagged 5 of 20
    And its recommendation is "judge"

  Scenario: B145.18 A programmatic check that flagged every failure wins over a judge that did too
    Given a policy whose "reversible" class tolerates 10% of decisions
    And 100 graded episodes of "finance" that each made one "update_address" write, 20 of them missing it
    And the programmatic check flagged 20 of those failures and the judge flagged all of them
    When the map is drawn at confidence 0.95
    Then its recommendation is "programmatic"

  Scenario: B145.18 Without a tier that flagged enough, a person is recommended
    Given a policy whose "reversible" class tolerates 10% of decisions
    And 100 graded episodes of "finance" that each made one "update_address" write, 20 of them missing it
    And the programmatic check flagged 5 of those failures and the judge flagged none of them
    When the map is drawn at confidence 0.95
    Then its recommendation is "person"

  Scenario: B145.16 A tier the record does not hold is not measured, never zero
    Given a policy whose "reversible" class tolerates 10% of decisions
    And 100 graded episodes of "finance" that each made one "update_address" write, 20 of them missing it
    And no episode holds a judge's score
    When the map is drawn at confidence 0.95
    Then the row's judge tier is not measured and has no counts

  Scenario: B145.16 A wrong write is flagged by a veto on its own tool, not on another
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a failed episode of "finance" whose "update_address" write is wrong and whose verifier vetoed "update_address"
    And a failed episode of "finance" whose "update_address" write is wrong and whose verifier vetoed "refund"
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" shows the programmatic check flagged 1 of 2

  Scenario: B145.16 A signal of the whole episode is reported beside a wrong write, never attributed to it
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a failed episode of "finance" whose "update_address" write is wrong and whose judge scored it below its threshold
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" shows the judge flagged 0 of 1, and 1 at the episode only

  Scenario: B145.16 A premature ending flags a missing write
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a failed episode of "finance" that never made its "update_address" write and that the harness ended early
    When the map is drawn at confidence 0.95
    Then the row of "finance" and "update_address" shows the programmatic check flagged 1 of 1

  Scenario: B145.16 A failure the grader could not locate falls on the reply that ended the case
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a failed episode of "finance" whose failure the grader could not locate
    When the map is drawn at confidence 0.95
    Then the final reply row of "finance" has 1 decisions and 1 failures, 1 of them unlocated

  Scenario: B145.16 A tool the policy does not map stops the map, naming the tool
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a graded episode of "finance" that made one "wire_transfer" write and passed
    When the map is drawn at confidence 0.95
    Then the map is refused naming "wire_transfer"

  Scenario: B145.21 Two maps give the rows whose recommendation changed
    Given a map whose "finance" "update_address" row recommends "person" and whose "refund" row recommends "judge"
    And a later map whose "update_address" row recommends "programmatic" and whose "refund" row recommends "judge"
    When their changed rows are taken
    Then only "update_address" changed, from "person" to "programmatic"

  Scenario: B145.19 A tool with no risk class is refused, naming the tool
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a department "finance" whose tools are "update_address" and "wire_transfer"
    When the policy is checked against the tools
    Then it is refused naming "wire_transfer"

  Scenario: B145.19 A tool mapped to a risk class the policy does not declare is refused
    Given a policy whose "reversible" class tolerates 10% of decisions
    And its "update_address" tool is mapped to the risk class "catastrophic"
    And a department "finance" whose tools are "update_address"
    When the policy is checked against the tools
    Then it is refused naming "catastrophic"

  Scenario: B145.19 A policy that maps every tool passes
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a department "finance" whose tools are "update_address"
    When the policy is checked against the tools
    Then it passes

  Scenario: B145.20 A learner's request for the map or its tolerances is refused
    When an optimiser asks for the verification map or the verification policy
    Then every request is refused as the held-out outcomes are
    And a person's request for them is answered

  Scenario: B145.16 A run's record gives each episode's decisions, its located failure and its signals
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a recorded failed episode of "finance" whose agent looks up, writes "update_address" and replies, and whose customer calls a tool of their own
    And the grader located a wrong write at its "update_address" call
    And the verifier vetoed "update_address" and the completion judge scored the episode 0.2
    When the map is drawn from the run's log and archives at confidence 0.95
    Then the row of "finance" and "update_address" has 1 decisions and 1 failures
    And the row of "finance" and "update_address" shows the programmatic check flagged 1 of 1
    And the row of "finance" and "update_address" shows the judge flagged 0 of 1, and 1 at the episode only
    And no row names the customer's own tool

  Scenario: B145.16 A missing write the grader located in an episode the loop guard ended is flagged
    Given a policy whose "reversible" class tolerates 10% of decisions
    And a recorded failed episode of "finance" whose agent looks up and replies, ended by the loop guard
    And the grader located a missing "update_address" write
    When the map is drawn from the run's log and archives at confidence 0.95
    Then the row of "finance" and "update_address" has 1 decisions and 1 failures
    And the row of "finance" and "update_address" shows the programmatic check flagged 1 of 1
    And the row's judge tier is not measured and has no counts
