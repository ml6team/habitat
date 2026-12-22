Feature: A job waits for its models
  A job whose models stayed away is waiting, not failed: it uses no attempt, holds its run and
  its slots, is probed at a growing interval, and resumes when a probe answers. Its deadline
  still ends it. Design note 161.

  Scenario: B161.3 The deadline ends a wait, and nothing starts it again
    Given a layer experiment's job with a deadline, waiting for its models
    When its wait expires at the deadline
    Then it has failed with "its models never came back before its deadline" and no failed attempt
    When a probe answers afterwards
    Then it is still failed and not runnable

  Scenario: B161.4 A waiting job holds its run and its slot
    Given Ollama with one slot and a live town day waiting for its models
    And a score matrix on Ollama and a second job on the town day's run, both queued
    When the runnable jobs are chosen
    Then nothing is runnable

  Scenario: B161.5 A probe that fails doubles the interval, to ten minutes at most
    Given a job waiting for its models
    Then its first probe is due 30 seconds after the wait began
    When probes fail one after another
    Then the intervals are 60, 120, 240, 480, 600 and 600 seconds
    And it is still waiting with no failed attempt

  Scenario: B161.6 A waiting job can be cancelled or paused
    Given a job waiting for its models
    When it is cancelled
    Then it is cancelled
    Given another job waiting for its models
    When it is paused
    Then it is paused

  Scenario: B161.6 A request made while the attempt ran wins over the wait
    Given a running job whose cancel was requested
    When its attempt ends waiting for its models
    Then it is cancelled
    Given a running job whose pause was requested
    When its attempt ends waiting for its models
    Then it is paused

  Scenario: B161.7 A log without waits folds as before
    Given a scheduler log of a failure, an interruption and a success
    Then its jobs are queued after a backoff, queued again and succeeded, with no waits

  Scenario: B161.11 An attempt that ends waiting uses no attempt
    Given a running job
    When its attempt ends waiting for its models
    Then it is waiting with that reason, no failed attempt and no interruption
    And its first probe is due 30 seconds after the wait began

  Scenario: B161.12 A probe that answers queues the job first
    Given Ollama with one slot and a live town day waiting for its models
    And a score matrix on Ollama and a second job on the town day's run, both queued
    When a probe answers
    And the runnable jobs are chosen
    Then only the live town day is runnable
    And it has no failed attempt

  Scenario: B161.13 A wait after a short attempt waits longer
    Given a job that waited, was probed twice and started again
    When it waits again after an attempt of two minutes
    Then its next probe is due 120 seconds later
    When a probe answers and it waits again after an attempt of twenty minutes
    Then its next probe is due 30 seconds later

  Scenario: B161.14 A person's resume ends the wait at once
    Given a job waiting for its models
    When it is resumed
    Then it is queued and runnable

  Scenario: B161.15 The list's line says why a job waits
    Given a job waiting for its models that was probed once without an answer
    Then its line names the reason, since when, one probe, what it found and when the next is due
