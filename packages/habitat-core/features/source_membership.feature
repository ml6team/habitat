Feature: Under version 2 a class holds a task only through the survey's own case of it
  A class query runs over every case in the record, the lab's replays included. Under evidence
  protocol version 2 a task is one of a class's learning or held-out tasks only when the case
  the survey played of it is among the cases the query selects, so a replay adds no held-out
  group and no failed work (design note 169, B169.1 and B169.2). Version 1, and a reader that
  names no case, keep the task-level reading. Design note 174.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B174.2 A held-out task selected only through a replay is no held-out group
    Given Fatima's survey failed tasks 21, 22, 23, 24 and held-out tasks 89, 91, 95
    And a diagnosis "time" of fatima whose query selects learning tasks 21, 22 by their survey cases
    And its query selects held-out tasks 89, 95 by their survey cases and task 91 by a replay only
    When the candidates are chosen under version 2
    Then the first candidate has held-out tasks 89, 95
    And the first candidate has 2 held-out groups on the source

  Scenario: B174.2 A learning task selected only through a replay is no failed work
    Given Fatima's survey failed tasks 21, 22, 23, 24 and held-out tasks 89, 91, 95
    And a diagnosis "time" of fatima whose query selects learning tasks 21 by its survey case and task 23 by a replay only
    And its query selects held-out tasks 89, 91, 95 by their survey cases
    When the candidates are chosen under version 2
    Then the first candidate has failed learning tasks 21

  Scenario: B174.2 A class whose held-out tasks hold no survey case is left out under version 2
    Given Fatima's survey failed tasks 21, 22, 23, 24 and held-out tasks 89, 91, 95
    And a diagnosis "time" of fatima whose query selects learning tasks 21, 22 by their survey cases
    And its query selects held-out task 89 by its survey case and tasks 91, 95 by a replay only
    When the candidates are chosen under version 2
    Then "time" is left out because "of 1 tasks the survey played"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B174.2 Version 1 counts a task when any of its cases is selected
    Given Fatima's survey failed tasks 21, 22, 23, 24 and held-out tasks 89, 91, 95
    And a diagnosis "time" of fatima whose query selects learning tasks 21, 22 by their survey cases
    And its query selects held-out tasks 89, 95 by their survey cases and task 91 by a replay only
    When the candidates are chosen under version 1
    Then the first candidate has held-out tasks 89, 91, 95

  Scenario: B174.2 A reader that names no case counts a task as before
    Given Fatima's survey failed tasks 21, 22, 23, 24 and held-out tasks 89, 91, 95
    And a diagnosis "time" of fatima whose query selects learning tasks 21, 22 and held-out tasks 89, 91, 95, naming no case
    When the candidates are chosen under version 2
    Then the first candidate has held-out tasks 89, 91, 95

  Scenario: B174.2 The reader's rows fold into tasks with their cases, counts unchanged
    Given the rows "task_091~p1 s0 survey-21 fail", "task_091 s0 held-out-7 fail", "task_089 s0 survey-20 pass"
    When the rows are folded into tasks
    Then task "task_091" has 2 cases, 0 passed, cases "s0/survey-21", "s0/held-out-7"
    And task "task_089" has 1 cases, 1 passed, cases "s0/survey-20"
