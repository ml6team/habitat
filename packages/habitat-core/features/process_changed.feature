Feature: A change to a process's steps is recorded in the event log
  Design note 146 (B146.23). A process is declared beside the organisation; when a change adds,
  moves or removes a step, the log says so, so the map can show the process changing. The
  event names the process, its steps as the change makes them, and whether the change is on
  trial, adopted or withdrawn.

  Scenario: B146.23 A step that names nobody, or two doers, is refused
    When a process step names neither an agent nor a person
    Then the step is refused
    When a process step names both an agent and a person
    Then the step is refused

  Scenario: B146.23 A change on trial or adopted without steps is refused
    When a change to a process is recorded as "trial" with no steps
    Then the event is refused
    When a change to a process is recorded as "adopted" with no steps
    Then the event is refused

  Scenario: B146.23 A withdrawn change carries no steps
    When a change to a process is recorded as "withdrawn" with steps
    Then the event is refused
    When a change to a process is recorded as "withdrawn" with no steps
    Then the event is accepted

  Scenario: B146.23 A recorded change is read back from the log as it was written
    Given a valid log of a short town run
    When a change to the process "payment_release" is appended on trial, then adopted
    Then the log loads with both changes, in order, each with its steps and status
    And the fold of the log is the fold of the log without them
