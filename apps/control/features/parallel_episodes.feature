Feature: A gate runs its episodes in parallel, in slots, and resumes what it finished
  The gate's validation pairs run in a pool sized by the slots of the backends the agent's
  and its customers' roles use; evidence is kept by each run's place in the plan, so it is
  the same whatever order episodes finish in; a gate run again runs only what is missing.
  Design note 069.

  Scenario: B069.2 Without pacing, validation runs one episode at a time
    Given a run in which "ava" has a harness candidate on a profile without pacing
    When the gate is asked about it
    Then at most 1 episode was in flight at once

  Scenario: B069.14 With 32 slots, validation fills them
    Given a run in which "ava" has a harness candidate on a profile with 32 slots starting at 32
    And 40 validation tasks for "ava"
    When the gate is asked about it
    Then 32 episodes were in flight at once

  Scenario: B069.9 Evidence does not depend on the order episodes finish in
    Given a run in which "ava" has a harness candidate on a profile with 8 slots starting at 8
    And the candidate passes every validation task and the incumbent none
    When the gate is asked about it twice, with episodes finishing in opposite orders
    Then both decisions carry byte-identical validation evidence

  Scenario: B069.10 A gate run again runs only the missing validation episodes
    Given a run in which "ava" has a harness candidate on a profile with 4 slots starting at 4
    And the gate stopped after its first 2 validation episodes
    When the gate is asked about it again
    Then only the missing validation episodes ran
    And its validation evidence equals an uninterrupted gate's

  Scenario: B069.12 Concurrent first episodes register the agent's seeds once
    Given a fresh run with the job API open for "ava"
    When 6 train episodes are submitted to the job API at once
    Then the seed context and the seed harness are each registered and promoted once
    And the log checks clean

  Scenario: B069.8 A transient summary is retried, never graded
    Given a rollout whose summary says its model call stayed throttled
    When an episode runs through control
    Then it fails as a transient error
    And no grade was recorded

  Scenario: B069.7 Control hands each endpoint its backend's backoff and turns the libraries' retries off
    Given the stub profile's pacing
    When the endpoint of "agent.ava.resolve" is resolved directly
    Then it carries the backend's backoff
    And its parameters set num_retries to 0

  Scenario: B069.16 A complete line that is not an event is refused
    Given a run's log whose last line is complete but not an event
    When the log is read
    Then the read is refused naming line 3

  Scenario: B069.16 A read while a line is being appended returns the complete lines only
    Given a run's log whose last line is half written
    When the log is read
    Then it holds the events before that line
    When the rest of that line is written
    And the log is read
    Then it holds every event

  # Design note 156, defects of 7 Dec 2026 (D11): the rollout service restarted under a run.

  Scenario: D11 A rollout that drops the connection fails the episode as a transient error
    Given a rollout that drops the connection
    When an episode runs through control
    Then it fails as a transient error
    And no grade was recorded

  # Design note 161: a transient failure that is a model route's keeps its name.

  Scenario: B161.8 A rollout that could not reach its models is a models-away failure
    Given a rollout whose summary says its model call stayed throttled
    When an episode runs through control
    Then it fails as a models-away failure, which is a transient one
    And no grade was recorded

  Scenario: B161.8 A customer whose model stayed unavailable is a models-away failure
    Given a session that ended because the customer's model stayed unavailable
    When an episode runs through control
    Then it fails as a models-away failure, which is a transient one
    And no grade was recorded

  Scenario: B161.8 A service that drops the connection is not a models-away failure
    Given a rollout that drops the connection
    When an episode runs through control
    Then it fails as a transient error
    And it is not a models-away failure
