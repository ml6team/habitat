Feature: Grading in worker processes
  A replay is CPU work in Python, so one grading process bounds how many episodes a gate
  finishes per second. Worker processes, each with its own copy of the grader's context,
  grade with the same code in parallel. Design note 069.

  Scenario: B069.15 Without workers the grader grades in its own process
    When the grader's workers are read from an environment that names none
    Then there are no workers

  @tau
  Scenario: B069.15 A worker grades a record as the grader does
    Given the reference workspace's grader context
    When a scripted retail record is graded in a worker and in the grader
    Then the two reports are equal
