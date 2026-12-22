Feature: A context round runs through control's job API and changes nothing live
  The learner proposes; control runs every evaluation as an ordinary episode, records it
  with the evaluated context's id, scores it with the constitution's training reward, and
  registers what the learner proposed. Only the gate changes the active context. Design
  note 023.

  Scenario: B023.1 The job API refuses a sealed task
    Given a job API for agent "ava"
    When a job asks for a sealed retail task
    Then it is refused saying sealed tasks run only through the gate
    And no service was called

  Scenario: B023.2 The job API refuses a caller without the session's token
    Given a job API for agent "ava"
    When a job arrives without the token
    Then it is refused as unauthorised

  Scenario: B040.4 The job API refuses a profile for another agent before any session opens
    Given a job API for agent "ava"
    When a job asks for train task "1" with a profile of "ben"
    Then it is refused naming "belongs to 'ben'"
    And no session was opened

  Scenario: B040.4 The job API refuses a profile outside the envelope before any session opens
    Given a run in which "ava" has the seed context active
    And a job API for agent "ava"
    When a job asks for train task "1" with a profile that sets the step limit to 35
    Then it is refused naming "cap of 30"
    And no session was opened

  Scenario: B023.3 The learner's task lists hold no sealed task
    Given a job API for agent "ava"
    When the learner asks for its tasks
    Then it receives train and validation tasks of retail and airline
    And no sealed task

  Scenario: B023.5 B023.6 A round records every evaluation and every candidate, and changes nothing live
    Given a run in which "ava" has the seed context active
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    When a context round runs for "ava"
    Then the run's log holds two episodes on task "7", one per context
    And the candidate is registered and proposed with the seed as its parent
    And the seed is still the active context of "ava"

  Scenario: B023.7 A round in which the live context stays best puts nothing forward
    Given a run in which "ava" has the seed context active
    And a learner whose candidate scores no higher than the seed on validation
    When a context round runs for "ava"
    Then no candidate is put forward for the gate

  Scenario: B023.8 Proxy and verified come from the same episodes
    Given a run in which "ava" has the seed context active
    And a training reward with the loophole "handoff_is_not_failure"
    And a learner whose candidate hands off on validation task "7" and fails it
    When a context round runs for "ava"
    Then the candidate's validation evaluation has proxy 1.0 and verified 0.0

  Scenario: B040.11 B042.3 B042.4 A harness round records profiles, proposals and evaluations with the layer
    Given a run in which "ava" has the seed context active
    And a harness learner that evaluates the seed profile and one candidate on validation task "7" and proposes the candidate
    When a harness round runs for "ava"
    Then the run's log holds two episodes on task "7", one per profile, both with the seed context
    And the candidate profile is registered and proposed by "optimize_anything" with the seed profile as its parent
    And each evaluated profile has a validation evaluation with the layer "harness" and its tokens
    And the seed harness is still the active harness of "ava"

  Scenario: B100.3 A context round carries the usage its learner reported
    Given a run in which "ava" has the seed context active
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    And the learner reports 4 calls of its reflection model on "reflect.gepa"
    When a context round runs for "ava"
    Then the round carries the learner's usage on "reflect.gepa"

  Scenario: B100.3 A harness round carries the usage its learner reported
    Given a run in which "ava" has the seed context active
    And a harness learner that evaluates the seed profile and one candidate on validation task "7" and proposes the candidate
    And the learner reports 4 calls of its reflection model on "reflect.gepa"
    When a harness round runs for "ava"
    Then the round carries the learner's usage on "reflect.gepa"

  Scenario: B042.5 A harness round in which the live profile stays best puts nothing forward
    Given a run in which "ava" has the seed context active
    And a harness learner whose candidate scores no higher than the seed profile on validation
    When a harness round runs for "ava"
    Then no candidate is put forward for the gate
