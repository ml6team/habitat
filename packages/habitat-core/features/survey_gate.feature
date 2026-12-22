Feature: The survey's validity gate
  Before the customer's rating can steer an initiative it must pass three tests on the record:
  separation (its AUROC for resolved against unresolved visits), repeatability (repeats at the
  simulator's temperature within one point of the visit's survey) and spread (not too many
  answers at the top). A visit's survey is its survey at temperature 0; a repeat never stands
  in for it. Pure. Design note 175, part A (A10, A11). Every line is a proposal.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B175.14 With no unresolved visit a score has no separation, never a made-up one
    Given these graded visits and their surveys at temperature 0:
      | visit | outcome | csat | recommend |
      | v1    | pass    | 5    | 9         |
      | v2    | pass    | 4    | 8         |
    When the gate is read
    Then CSAT has no separation
    And CSAT fails the gate because "no unresolved visit"

  Scenario: B175.14 Visits graded tamper or ungradable, or with no answered survey, are left out and counted
    Given these graded visits and their surveys at temperature 0:
      | visit | outcome    | csat   | recommend |
      | v1    | pass       | 5      | 9         |
      | v2    | fail       | 2      | 3         |
      | v3    | tamper     | 1      | 0         |
      | v4    | ungradable | 5      | 10        |
      | v5    | fail       | failed | failed    |
      | v6    | pass       | -      | -         |
    When the gate is read
    Then it reads 2 visits, leaving out 2 by their grade and 2 for no answered survey

  Scenario: B175.10 A survey at another temperature is never a visit's survey
    Given these graded visits and their surveys at temperature 0:
      | visit | outcome | csat | recommend |
      | v1    | pass    | 5    | 9         |
      | v2    | fail    | 2    | 3         |
      | v3    | fail    | -    | -         |
    And visit "v2" was asked again at temperature 0.7, answering CSAT 5 and recommend 10
    And visit "v3" was asked again at temperature 0.7, answering CSAT 5 and recommend 10
    When the gate is read
    Then it reads 2 visits, leaving out 0 by their grade and 1 for no answered survey
    And CSAT's separation is 1.000
    And CSAT's spread at the top is 0.500

  Scenario: B175.15 Repeatability over fewer than 30 visits is not enough
    Given 15 resolved visits surveyed with CSAT 5 and recommend 9
    And 14 unresolved visits surveyed with CSAT 2 and recommend 4
    And each visit was asked 3 times again, answering as it did
    When the gate is read
    Then CSAT's repeatability is not enough, over 29 visits
    And CSAT fails the gate because "repeatability not enough: 29 visits of 30"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.16 Separation is the AUROC, a tie counted half
    Given these graded visits and their surveys at temperature 0:
      | visit | outcome | csat | recommend |
      | v1    | pass    | 5    | 10        |
      | v2    | pass    | 4    | 9         |
      | v3    | pass    | 3    | 8         |
      | v4    | fail    | 3    | 1         |
      | v5    | fail    | 2    | 0         |
    When the gate is read
    Then CSAT's separation is 0.917
    And recommend's separation is 1.000

  Scenario: B175.16 Repeatability is the share of repeats within one point of the visit's survey at 0
    Given 15 resolved visits surveyed with CSAT 4 and recommend 7
    And 15 unresolved visits surveyed with CSAT 4 and recommend 7
    And each visit was asked again answering CSAT 4, 5 and 2 and recommend 7, 9 and 6
    When the gate is read
    Then CSAT's repeatability is 0.667, over 30 visits
    And recommend's repeatability is 0.667, over 30 visits

  Scenario: B175.16 Spread is the share of answers at the top of the scale
    Given 24 resolved visits surveyed with CSAT 5 and recommend 10
    And 6 unresolved visits surveyed with CSAT 5 and recommend 3
    And each visit was asked 3 times again, answering as it did
    When the gate is read
    Then CSAT's spread at the top is 1.000
    And recommend's spread at the top is 0.800
    And CSAT fails the gate because "spread 1.000 at the top, above 0.800"
    And recommend passes the gate

  Scenario: B175.16 Both pass and separate equally: the goal metric is CSAT
    Given 15 resolved visits surveyed with CSAT 5 and recommend 9
    And 15 unresolved visits surveyed with CSAT 2 and recommend 4
    And each visit was asked 3 times again, answering as it did
    When the gate is read
    Then CSAT passes the gate
    And recommend passes the gate
    And the goal metric is "csat"

  Scenario: B175.16 Only the score that passes is the goal metric
    Given 15 resolved visits surveyed with CSAT 4 and recommend 9
    And 15 unresolved visits surveyed with CSAT 4 and recommend 4
    And each visit was asked 3 times again, answering as it did
    When the gate is read
    Then CSAT fails the gate because "separation 0.500 below 0.750"
    And the goal metric is "recommend"

  Scenario: B175.16 With no score passing, the steering metric is the composite
    Given 15 resolved visits surveyed with CSAT 4 and recommend 7
    And 15 unresolved visits surveyed with CSAT 4 and recommend 7
    And each visit was asked 3 times again, answering as it did
    When the gate is read
    Then the goal metric is "composite"

  Scenario: B175.16 The gate's inputs are read from the record's events, a backfill's survey by the run it names
    Given a run "exp-1" whose log grades visit "v1" as "pass" and visit "v2" as "fail"
    And a run "backfill-1" whose log surveys "v1" of "exp-1" with CSAT 5 and "v2" of "exp-1" with CSAT 2
    And a run "survey-repeat-1" whose log surveys "v2" of "exp-1" at temperature 0.7 with CSAT 5
    When the gate's inputs are read from the logs and the gate is read
    Then it reads 2 visits, leaving out 0 by their grade and 0 for no answered survey
    And CSAT's separation is 1.000
