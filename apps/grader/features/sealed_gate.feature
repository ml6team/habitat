Feature: Sealed evidence is run by the grader and answered in aggregates
  Only the grader holds the sealed token. It runs both arms on the sealed tasks with its
  own settings, keeps the archives to itself, and answers without a task id, a digest or
  a transcript. Design note 021.

  Scenario: B021.8 The answer holds aggregates only
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then the answer reports 3 tasks with a candidate rate of 1.0 and an incumbent rate of 0.0
    And no sealed task id, digest or transcript appears in the answer

  Scenario: B021.9 Sealed archives stay in the grader's own directory
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then every sealed episode's archive is in the grader's sealed directory

  Scenario: B021.10 The grader's own gate settings decide the runs
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a gate policy with 2 repeats
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then every sealed task ran 2 times per arm

  Scenario: B040.7 A request with neither arms nor both contexts is refused
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    When a request without arms or an incumbent context reaches the grader
    Then it is refused naming "arms"
    And no session was opened

  Scenario: B021.10 A request cannot set the runs
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    When a request that asks for 1 repeat reaches the grader
    Then it is refused naming "repeats"
    And no session was opened

  Scenario: B025.6 A measurement uses seeds the gate does not
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a gate policy with 2 repeats
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs a sealed measurement
    Then the sessions used the seeds 2 and 3

  Scenario: B021.10 Without the sealed token nothing runs
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a grader that holds no sealed token
    When the grader runs the sealed evidence
    Then it is refused saying the grader holds no sealed token

  Scenario: B040.7 A request with only the old fields runs both arms on the harness's defaults
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then the answer reports 3 tasks with a candidate rate of 1.0 and an incumbent rate of 0.0
    And no rollout request carried a harness profile

  Scenario: B040.5 Arms that differ only in the harness run their own profiles
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And arms with the same context whose candidate profile turns on "argument_repair"
    When the grader runs the sealed evidence
    Then the answer reports 3 tasks with a candidate rate of 1.0 and an incumbent rate of 0.0
    And every rollout request carried the same context and its arm's profile
    And the candidate's sessions opened on its profile's retrieval variant

  Scenario: B053.7 A candidate arm's plugins reach the rollout unchanged
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And arms with the same context whose candidate profile names a plugin carried in its arm
    When the grader runs the sealed evidence
    Then every candidate rollout request carried the arm's plugin and no incumbent request carried one

  Scenario: B059.4 The answer carries cost, closure and rework per arm, and still no task id
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    And every sealed episode reports 1200 input tokens, 200 of them cached, and 300 output tokens, and takes 5 seconds
    When the grader runs the sealed evidence
    Then the candidate arm reports 9 passes, 10800 input, 1800 cached and 2700 output tokens, 45 seconds, 1500 tokens and 5 seconds per resolved task
    And the incumbent arm reports 0 passes and no cost per resolved task
    And both arms report closure 1.0 and the candidate a rework rate of 0.0 against 1.0
    And no sealed task id, digest or transcript appears in the answer
    And no per-task handoff appears in the answer

  Scenario: B059.5 A handoff on a task whose gold has one is warranted; anywhere else it is rework
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk", where the gold of "s3" also hands the customer to a person
    And a candidate that resolves every sealed task and hands the customer to a person on each
    When the grader runs the sealed evidence
    Then the candidate arm's unwarranted handoff rate is 2 of 3 and its rework rate is 2 of 3

  Scenario: B059.5 The grade of an open episode says whether its task's gold hands off
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk", where the gold of "v1" also hands the customer to a person
    When the grader grades an episode of train task "v1" and one of "v2"
    Then the grade of "v1" says a handoff is warranted and the grade of "v2" says it is not

  Scenario: B069.9 Sealed evidence does not depend on the order episodes finish in
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence with 4 slots, twice, with episodes finishing in opposite orders
    Then both answers are byte-identical

  Scenario: B069.14 The grader runs sealed episodes in its slots
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence with 6 slots
    Then up to 6 sealed episodes were in flight at once

  Scenario: B069.11 An interrupted sealed request resumes
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    And a sealed request that was interrupted after 4 episodes
    When the identical request reaches the grader again
    Then only the missing sealed episodes run
    And after its answer the same request runs fresh episodes

  Scenario: B071.4 Sealed archives carry their seconds and cost
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then every sealed archive carries its seconds
