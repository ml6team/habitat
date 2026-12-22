Feature: A session's opening carries the department's processes
  Agents choose a triage label from what the pack declares; the env runtime serves the
  catalogue, never a task's process. Design note 044.

  Scenario: B044.13 A pack with processes opens sessions that carry them
    Given a runtime whose pack declares the processes "cancel" and "inform"
    When a session opens on a train task
    Then the opening carries the processes "cancel" and "inform"
    And the department listing carries them too

  Scenario: B044.3 A pack without processes opens sessions with none
    Given a runtime whose pack declares no processes
    When a session opens on a train task
    Then the opening carries no processes
