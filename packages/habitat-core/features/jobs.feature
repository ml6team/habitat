Feature: The scheduler chooses what runs next
  Jobs are typed values in an event-sourced queue. A pure function picks the runnable ones:
  dependencies met, not paused, backoff elapsed, one job per run, model claims within each
  backend's capacity. Design note 037.

  Scenario: B037.1 A busy backend holds back jobs that need it, not model-free jobs
    Given Ollama with one slot and a running live town day on it
    And a queued score matrix on Ollama and a queued synthetic town day
    When the runnable jobs are chosen
    Then only the synthetic town day is runnable

  Scenario: B037.2 A job waits for what it needs, and is blocked when that fails
    Given a queued experiment arm that needs a queued matrix
    When the runnable jobs are chosen
    Then the arm is not runnable
    When the matrix fails for the last time
    Then the arm is blocked

  Scenario: B037.3 One job per run at a time
    Given two queued town days on the same run
    When the runnable jobs are chosen
    Then exactly one of them is runnable

  Scenario: B037.4 Paused and cancelled jobs do not start
    Given a paused job and a cancelled job
    When the runnable jobs are chosen
    Then neither is runnable
    When the paused job is resumed
    Then it is runnable

  Scenario: B037.5 Failures back off and run out; interruptions do not count
    Given a job with three attempts
    When it fails once
    Then it is queued again and not runnable before its backoff has passed
    When it is interrupted
    Then it is queued again with the same attempts left
    When it fails twice more
    Then it has failed for good

  Scenario: B037.12 An interrupted job keeps its slot while it restarts
    Given Ollama with one slot and a running live town day on it
    And a score matrix on Ollama queued after it
    When the live town day is interrupted
    And the runnable jobs are chosen
    Then nothing is runnable
    When its wait is over and the runnable jobs are chosen
    Then only the live town day is runnable

  Scenario: B037.8 An allocation experiment expands into a matrix and its arms
    Given the reference allocation experiment with three arms and three seeds
    When it is expanded into jobs
    Then there is one matrix job and nine arm jobs, each arm needing the matrix
