Feature: Town runs resume, retry transient errors and stop gracefully
  The control plane resumes a town run from its log, retries what the network breaks, and
  stops at a step boundary when asked. Design note 036.

  Scenario: B036.5 A run that holds its days runs again without appending
    Given a synthetic town run that finished its day
    When it runs again for one day
    Then nothing is appended to its log

  Scenario: B036.2 A run stopped mid-day resumes to the same day
    Given a synthetic town run stopped after a few steps
    When it runs again for one day
    Then its events equal those of a run never stopped

  Scenario: B036.6 Transient errors are retried and never graded
    Given fake services whose rollout fails twice with a connection error and then answers
    When a live town day runs for an hour
    Then every case completes and none ended by a harness error

  Scenario: B036.6 Persistent errors interrupt the run, not the case
    Given fake services whose rollout keeps failing with a connection error
    When a live town day runs
    Then the run stops as interrupted with the failing case started and no outcome recorded

  Scenario: B036.7 A stop request ends the run at a step boundary
    Given a synthetic town run that is asked to stop after a few steps
    When it runs
    Then it stops as interrupted and its log checks clean

  Scenario: B036.8 A live floor started again continues its day
    Given a live floor stopped mid-day with fake services
    When it is started again on the same run
    Then no second day opens and the clock continues from where it stopped
