Feature: The env runtime serves the customer's brief for train tasks
  A visitor playing the customer gets the task's persona and goal, never for a task the
  learners or the gate keep apart. Design note 034.

  Scenario: B034.4 Briefs are served for train tasks only
    Given the env runtime on a workspace with a briefed pack
    When the brief of a train task is requested
    Then it holds the persona and the goal
    When the brief of a validation task is requested
    Then it is refused
    When the brief of a sealed task is requested
    Then it is refused

  Scenario: B034.4 A pack without briefs says so
    Given the env runtime on a workspace with a pack that has no briefs
    When the brief of a train task is requested
    Then it is not found
