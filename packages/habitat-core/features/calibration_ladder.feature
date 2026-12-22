Feature: The calibration ladder
  Before a proof run registers, the agent's model is chosen by measurement: each rung, a profile
  of the workspace, plays the department's validation tasks at a few seeds, smallest model
  first. The smallest rung that passes 30 to 70% overall and at least one task whose gold makes
  a write is picked; tasks that need a write are reported apart from the others. Design note
  145 §1.

  Scenario: B145.3 When no rung passes 30 to 70% with a write-required pass, nothing is picked and the report says which came nearest
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 3 of 30, 0 of them on write-required tasks
    And rung "medium" passed 7 of 30, 2 of them on write-required tasks
    And rung "large" passed 26 of 30, 12 of them on write-required tasks
    When the ladder is judged
    Then no rung is picked
    And the report's first line says no rung was picked and "medium" came nearest
    And the report gives each rung's write-required tasks and the others apart

  Scenario: B145.3 A rung inside the band that passed no write-required task is not picked
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 12 of 30, 0 of them on write-required tasks
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    And rung "large" passed 20 of 30, 9 of them on write-required tasks
    When the ladder is judged
    Then the rung "medium" is picked
    And the report says "small" is inside the band and passed no write-required task

  Scenario: B145.3 A smaller rung not played in full blocks the pick
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" played only 20 of its 30 episodes
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    When the ladder is judged
    Then no rung is picked
    And the reason names "small" as not played in full

  Scenario: B145.3 A rung inside the band whose record does not say which tasks need a write blocks the pick
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 12 of 30, and its record does not say which tasks need a write
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    When the ladder is judged
    Then no rung is picked
    And the reason names "small" as inside the band with its write-required tasks not known
    And the report says the write-required tasks of "small" are not known

  Scenario: B145.3 Outside the band, a rung whose write split is not known blocks nothing
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 3 of 30, and its record does not say which tasks need a write
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    When the ladder is judged
    Then the rung "medium" is picked

  Scenario: B145.3 The smallest rung inside the band with a write-required pass is picked, the band's low end included
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 9 of 30, 2 of them on write-required tasks
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    And rung "large" passed 20 of 30, 9 of them on write-required tasks
    When the ladder is judged
    Then the rung "small" is picked
    And the report's first line names the rung picked

  Scenario: B145.3 The band's high end is inside it, and one point above is not
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 22 of 30, 8 of them on write-required tasks
    And rung "medium" passed 21 of 30, 8 of them on write-required tasks
    When the ladder is judged
    Then the rung "medium" is picked
    And the report says "small" is above the band

  Scenario: B145.3 An ungradable episode is a played episode that did not pass
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 12 of 30, 4 of them on write-required tasks, and 2 more were ungradable
    When the ladder is judged
    Then the rung "small" is picked
    And the report counts "small" as "12 of 30 (40.0%) overall" and says 2 were ungradable

  Scenario: B145.3 A rung is never picked on a handful of graded episodes
    Given a ladder of the rungs "small", "medium" and "large"
    And rung "small" passed 2 of 30, 1 of them on write-required tasks, and 24 more were ungradable
    And rung "medium" passed 15 of 30, 4 of them on write-required tasks
    When the ladder is judged
    Then the rung "medium" is picked
    And the report counts "small" as "2 of 30 (6.7%) overall" and says 24 were ungradable
    And the report says "small" is below the band

  Scenario: B145.3 A ladder spec whose rung is no profile of the workspace is refused naming it
    Given a ladder spec naming the rung "nowhere"
    When it is loaded against the profiles "small" and "medium"
    Then it is refused at "rungs" naming "nowhere"
