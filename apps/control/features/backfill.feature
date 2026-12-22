Feature: The backfill counts and surveys archived episodes, in a run of its own
  `habitat grade backfill --counts --survey` re-grades each archived episode whose grade holds
  no counts, and asks the survey of each surveyable one that has none. It appends
  `EpisodeRecounted` and `CustomerSurveyed` to a run of its own, `backfill-<date>-<n>`, never
  to the episode's run, whose clock is read from its events' times. The re-grade must
  reproduce every recorded verdict: the first that differs stops it and appends nothing for
  that episode. Offline: fake services. Design note 175, part A (A7).

  Background:
    Given a run "exp-1-layers-s1" with three graded episodes, each with its archive
    And the grader re-grades with counts and answers the survey with CSAT 4 and recommend 8

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B175.6 A re-grade whose verdict differs stops the backfill and appends nothing for it
    Given the grader re-grades the second episode as "pass" where its run recorded "fail"
    When the backfill runs with counts and survey on 18 Dec 2026
    Then it stops at the second episode, naming its run, its id, "fail" and "pass"
    And the backfill run holds the first episode's counts and survey only

  Scenario: B175.6 An episode with no archive is skipped and reported
    Given the second episode's archive is missing
    When the backfill runs with counts and survey on 18 Dec 2026
    Then it reports the second episode as skipped for no archive
    And the backfill run holds the first and third episodes' counts and surveys

  Scenario: B175.6 The episode's run is never written to
    When the backfill runs with counts and survey on 18 Dec 2026
    Then the run "exp-1-layers-s1" holds the same events as before, byte for byte

  Scenario: B175.6 A backfill run again appends nothing and opens no run
    Given the backfill ran with counts and survey on 18 Dec 2026
    When the backfill runs with counts and survey on 18 Dec 2026
    Then it reports nothing to backfill
    And the record holds one backfill run

  Scenario: B175.6 A re-grade whose gated check differs stops the backfill, even with the same outcome
    Given the grader re-grades the second episode with its DB check passed where its run recorded it failed
    When the backfill runs with counts and survey on 18 Dec 2026
    Then it stops at the second episode, naming its run, its id, "DB" and "passed"
    And the backfill run holds the first episode's counts and survey only

  Scenario: B175.10 A survey at another temperature is not the visit's survey: the backfill still asks it
    Given the backfill ran with counts only on 18 Dec 2026
    And the first episode was asked again at temperature 0.7 in the run "survey-repeat-2026-12-18-1"
    When the backfill runs with survey only on 18 Dec 2026
    Then the run "backfill-2026-12-18-2" holds three surveys and no recounts

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.7 The backfill appends counts and surveys, each naming the episode's run
    When the backfill runs with counts and survey on 18 Dec 2026
    Then the run "backfill-2026-12-18-1" holds three recounts and three surveys
    And each names the run "exp-1-layers-s1" and its episode
    And each recount holds the re-grade's counts

  Scenario: B175.7 A second backfill on one day numbers its run after the first
    Given the backfill ran with counts only on 18 Dec 2026
    When the backfill runs with survey only on 18 Dec 2026
    Then the run "backfill-2026-12-18-2" holds three surveys and no recounts
