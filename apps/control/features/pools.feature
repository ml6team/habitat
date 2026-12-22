Feature: Learners never see a held-out task
  The job API runs train and selection tasks only and lists nothing else: a department's
  evaluation tasks and a pool's tasks are refused like sealed ones. The services are fakes.
  Design note 104.

  Scenario: B104.1 A learner's job on a department's evaluation task is refused
    Given a workspace whose retail split holds the task "3" for evaluation
    When a round's learner asks for an episode on retail task "3"
    Then the job API answers 403
    And no session was opened

  Scenario: B104.1 A learner's job on a pool task is refused
    Given a workspace with the pool "telecom-full"
    When a round's learner asks for an episode on a task of the pool
    Then the job API answers 403
    And no session was opened

  Scenario: B104.2 The job API lists train and selection tasks only
    Given a workspace whose retail split holds the task "3" for evaluation
    When a round's learner lists its tasks
    Then the list holds train and selection tasks and not "3"
