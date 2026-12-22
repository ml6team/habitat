Feature: The orchestrator runs jobs from the scheduler log
  One process starts runnable jobs as subprocesses, reaps them by exit code, acts on pause,
  resume and cancel requests, records progress, and recovers what a previous orchestrator left
  running. Design notes 037 and 038.

  Scenario: B037.5 Exit codes decide what happens next
    Given an orchestrator with a launcher whose jobs exit with chosen codes
    When a job exits 0, another 75 and a third 1
    Then the first succeeded, the second is queued again with its attempts and the third is queued after a backoff

  Scenario: B037.6 Jobs left running by a dead orchestrator resume
    Given a scheduler log in which a job is running under a process that no longer exists
    When an orchestrator starts
    Then the job is recorded interrupted and started again

  Scenario: B037.10 A reused pid is not mistaken for the job
    Given a scheduler log in which a job is running under a pid that now belongs to another program
    When an orchestrator starts
    Then that program receives no signal
    And the job is recorded interrupted and started again

  Scenario: B037.11 A job that outlived its orchestrator is stopped and resumed
    Given a scheduler log in which a job is running and its process still runs it
    When an orchestrator starts
    Then it sends that process SIGTERM and the job stays running
    When the grace period passes and the process still runs
    Then it sends that process SIGKILL
    When the process is gone
    Then the job is recorded interrupted and started again

  Scenario: B037.13 A job that cannot reach the apps is interrupted, not failed
    Given HABITAT_SERVICES naming apps that do not answer
    When a town day runs as a job would run it
    Then it exits with 75 and says the services are not running

  Scenario: B037.7 A paused job stops and resumes
    Given an orchestrator running a job
    When the job is paused and its process exits with 75
    Then the job is paused and not started again
    When it is resumed
    Then it is started again

  Scenario: B038.3 Control finds the apps from the environment
    Given HABITAT_SERVICES naming the env runtime, the rollout worker and the grader
    When control looks for its services
    Then it uses those addresses without a services file

  Scenario: B038.5 Work the container cannot do is refused at submission
    Given an orchestrator in a container
    When a layer experiment with a prompt layer is submitted to a stack without a learn service
    Then it is refused with the reason and nothing is queued
