Feature: The experiment shown when none is named has a learning loop
  A fixed-configuration experiment (`checkpoint: only`) plays one configuration and learns
  nothing, so it never becomes the workbench's default while an experiment with a learning
  loop is on record; it still opens by name, its agents with their departments. Design note
  156, D13 (amends B150.37).

  Scenario: D13 A fixed-configuration experiment that changed last is not the default
    Given an experiment with a learning loop, then one with only a baseline condition, then a fixed-configuration experiment that changed last
    When the default experiment is read
    Then it is the experiment with the learning loop

  Scenario: D13 With no learning loop on record, the default is the newest with a baseline condition
    Given an experiment with only a baseline condition, then a fixed-configuration experiment that changed last
    When the default experiment is read
    Then it is the experiment with the baseline condition

  Scenario: D13 With neither, the default is the experiment that changed last
    Given two fixed-configuration experiments
    When the default experiment is read
    Then it is the one that changed last

  Scenario: D13 A fixed-configuration experiment's agents carry their departments and titles
    Given a fixed-configuration experiment whose Shop visit was held by two seats
    When its agents are read by name
    Then both seats carry the Shop's department and a title
