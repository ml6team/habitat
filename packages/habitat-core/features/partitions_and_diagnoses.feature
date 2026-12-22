Feature: Partitions and diagnoses
  Control assigns every unit of work to a partition before any agent reads the record, and a
  diagnosis names its failure class as a query that selects its cases. Design note 159 §2
  and §3.

  Scenario: B159.27 A class query that is not one SELECT returning case_id is refused
    Then each of these class queries is refused with its reason
      | query                                                    | reason                |
      | DELETE FROM cases                                        | one SELECT            |
      | SELECT case_id FROM cases; SELECT case_id FROM steps     | one SELECT            |
      | SELECT run FROM cases                                    | case_id               |
      | SELECT case_id FROM analysis_held_out.cases              | names a schema        |
      | SELECT case_id FROM record.cases                         | names a schema        |
      | SELECT case_id FROM "record".cases                       | names a schema        |
      |                                                          | one SELECT            |
    And the class query "SELECT case_id, run FROM cases WHERE outcome = 'fail'" is taken
    And the class query "WITH f AS (SELECT case_id FROM steps) SELECT case_id FROM f" is taken

  Scenario: B159.27 B159.36 A class that selects fewer than five held-out cases cannot be tried
    Given a class that selects 12 learning cases, 3 of them passed, and 4 held-out cases, 1 passed
    Then its counts say it cannot be tried
    Given a class that selects 12 learning cases, 3 of them passed, and 5 held-out cases, 1 passed
    Then its counts say it holds, with a held-out pass rate of 0.2

  Scenario: B159.30 A department's tasks are drawn into learning and held out, half each, once
    Given the departments "desk" with 10 tasks and "billing" with 7 tasks
    When they are assigned with seed 3
    Then "desk" has 5 learning and 5 held-out tasks, and "billing" 4 and 3
    And the same seed draws the same partitions and another seed draws others
    When a task is added to "billing" and they are assigned again
    Then only the new task gets a row, held out, and no task has moved

  Scenario: B159.35 A diagnosis is a record with its class query, and its digest names it
    Given a diagnosis of the department "desk" with the lever "context"
    Then its record is the digest of its content
    And a diagnosis with an unknown lever, or no case read, is refused
