Feature: The runtime lists a pool and opens sessions on its tasks
  The environment runtime serves a pool's listing (task ids with case types, never content)
  and opens a session on a pool task by its id. Design note 104.

  Scenario: B104.3 A pool on a task set the department's pack does not have is refused
    Given the runtime with the τ pack's telecom department
    When the pool listing of the task set "enormous" is asked for
    Then it answers 404 naming the set

  Scenario: B104.7 The runtime lists telecom's full set outside the catalogue
    Given the runtime with the τ pack's telecom department
    When the pool listing of the task set "full" is asked for
    Then it lists 2171 tasks, each with its case type and no content

  Scenario: B104.7 A session opens on a pool task
    Given the runtime with the τ pack's telecom department
    And a task of the "full" set outside the catalogue
    When a session is opened on it with the scripted customer
    Then the session opens with the task's policy and tools
