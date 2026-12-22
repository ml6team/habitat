Feature: The baseline condition is pinned for an experiment's life
  Once an experiment's first loop has recorded its start, the experiment keeps the baseline
  condition that start copied: a later submission under its name generates no version and
  measures nothing, its loops read only that run, and a loop that finds the workspace changed
  records it for the page. Design note 154 §7, amending note 134 §2; offline.

  Scenario: B154.16 An experiment whose first loop has not recorded its start brings its baseline up to date
    Given an experiment naming the baseline "commerce-demo", whose versions 1 and 2 were measured
    And its first loop has not recorded its start
    When the experiment is submitted
    Then its baseline is brought up to date as note 134 says

  Scenario: B154.13 A later submission keeps the version the first loop started from
    Given an experiment naming the baseline "commerce-demo", whose versions 1 and 2 were measured
    And its first loop started from version 1's run
    When the experiment is submitted again under the same name
    Then its baseline is not brought up to date, and the submission says it is pinned at version 1

  Scenario: B154.13 The loops read only the pinned version's run, never a newer one
    Given an experiment naming the baseline "commerce-demo", whose versions 1 and 2 were measured
    And its first loop started from version 1's run
    When the second loop's earlier runs are read
    Then they are the first loop's run and version 1's run, not version 2's

  Scenario: B154.13 A loop that finds the workspace changed records the version it keeps
    Given a version 1 of the baseline "commerce-demo" scanned with the rollout's code
    When the rollout is rebuilt and a loop pinned to version 1 reads its baseline
    Then it records that it keeps version 1 of "commerce-demo", naming the episode code as changed
    And a loop on an unchanged workspace records nothing

  Scenario: B156.25 A spec that names a start run reads its start from that run alone
    Given an experiment naming the baseline "commerce-demo", whose versions 1 and 2 were measured
    And its spec names the start run "exp-other-layers-s7", which exists
    When the first loop's earlier runs are read
    Then they are "exp-other-layers-s7" alone
