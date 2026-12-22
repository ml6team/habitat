Feature: The repeatability sample asks surveyed visits again, in a run of its own
  `habitat grade repeat` draws, by a seed, visits whose survey at temperature 0 was answered,
  and asks each a number of times more at the temperature given (the simulator's, 0.7, for the
  validity gate). Each answer, or why there is none, is a `CustomerSurveyed` at that
  temperature naming the visit's run, appended to `survey-repeat-<date>-<n>`: never the visit's
  run, never a backfill's. A survey at another temperature than 0 is never a visit's survey.
  Offline: fake services. Design note 175, part A (A10).

  Background:
    Given a run "exp-1-layers-s1" with four graded episodes, each with its archive
    And the backfill surveyed them on 18 Dec 2026, the third's survey failing

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B175.11 Only visits whose survey at temperature 0 was answered are drawn
    When the sample of 10 is asked 1 time at temperature 0.7 with seed 1 on 18 Dec 2026
    Then it draws the first, second and fourth episodes, each once
    And it says 3 of the 10 asked could be drawn

  Scenario: B175.11 The sample writes only to a run of its own
    When the sample of 2 is asked 3 times at temperature 0.7 with seed 1 on 18 Dec 2026
    Then the runs "exp-1-layers-s1" and "backfill-2026-12-18-1" hold the same events as before
    And the run "survey-repeat-2026-12-18-1" holds 6 surveys

  Scenario: B175.11 A repeat is never drawn as a visit's survey
    Given the sample of 3 was asked 1 time at temperature 0.7 with seed 1 on 18 Dec 2026
    When the sample of 10 is asked 1 time at temperature 0.7 with seed 1 on 18 Dec 2026
    Then it draws the first, second and fourth episodes, each once

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.12 The same seed draws the same visits, into a run numbered after the day's others
    Given the sample of 2 was asked 1 time at temperature 0.7 with seed 7 on 18 Dec 2026
    When the sample of 2 is asked 1 time at temperature 0.7 with seed 7 on 18 Dec 2026
    Then both samples drew the same two episodes
    And the run "survey-repeat-2026-12-18-2" holds 2 surveys

  Scenario: B175.13 Each drawn visit is asked the times given, at the temperature given
    When the sample of 3 is asked 3 times at temperature 0.7 with seed 1 on 18 Dec 2026
    Then the grader was asked 3 surveys at temperature 0.7 for each drawn episode
    And the run "survey-repeat-2026-12-18-1" holds 9 surveys at temperature 0.7, each naming the run "exp-1-layers-s1"
