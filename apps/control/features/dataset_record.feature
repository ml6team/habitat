@docker
Feature: Partitions and diagnoses in the environment's record
  Control assigns partitions once, by an event, and counts a diagnosis's class query on the
  learning and the held-out partition before it records it. Design note 159 §2 and §3.

  Scenario: B159.27 A class query the database refuses is not recorded
    Given the department "desk" with 12 train tasks, assigned with seed 1
    And a graded step for every task, the odd ones failed
    When a diagnosis whose class query selects a column the views do not have is recorded
    Then it is refused, the reason naming the column
    And the record holds no diagnosis

  Scenario: B159.30 Tasks are assigned once, by an event, and assigning again moves none
    Given the department "desk" with 12 train tasks, assigned with seed 1
    Then the record holds 6 learning and 6 held-out tasks and one "PartitionsAssigned" event
    When they are assigned again with seed 2 and one more task
    Then only that task is added and every other task is where it was
    And the derived rows rebuilt from the log are the same

  Scenario: B159.36 A diagnosis is recorded with its class's counts on both partitions
    Given the department "desk" with 12 train tasks, assigned with seed 1
    And a graded step for every task, the odd ones failed
    When a diagnosis whose class query selects the failed steps' cases is recorded
    Then its counts are the failed tasks of each partition, none passed, and it cannot be tried
    And "harness.records" holds it as a diagnosis with its class query and its counts
    And a step whose task carries a persona suffix is counted in its base task's partition
