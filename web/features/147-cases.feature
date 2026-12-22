Feature: Cases: what happened in this case (design note 147 §3)
  Left, every finished case and every case handed to a person, newest first, with four filters.
  Right, the picked case: its path through the process, what the agent did at the step that
  decided the outcome, why it is wrong, and the other way when the case was played both ways.

  Scenario: B147.7 a case that was not verified is never shown as right
    Given a case whose outcome was not verified
    When it is shown in a list, a path or a row of marks
    Then it shows the ring and the words "not verified"
    And no count of right includes it

  Scenario: B147.8 a tool the workspace's policy does not name reads as its own name
    Given a tool the workspace's policy does not name, or a workspace with no policy
    When a call of it is shown
    Then the line is the tool's own name and its arguments
    And it does not say whether the call can be undone

  Scenario: B147.12 the list holds every finished case, newest first, with four filters
    Given a run
    When Cases is shown
    Then the list holds every finished case and every case handed to a person, newest first
    And the filters all, wrong, not verified and to a person carry the log's counts
    And a filter shows only its outcome

  Scenario: The newest wrong case is shown when none is picked
    Given no case in the address
    Then the newest wrong case is shown
    And with none wrong, the newest

  Scenario: B147.13 a picked case shows its path
    Given a picked case
    When it is shown
    Then its path lists the process's steps in order, with who did each and each step's outcome
    And the step that decided a wrong outcome is marked

  Scenario: B147.14 a case played both ways shows the other way
    Given a picked case played both ways
    When it is shown
    Then the other way's actions at the same step and its outcome are shown
    Given any other case
    Then no other way is shown

  Scenario: B147.24 a call of a tool the policy names reads as its title and main arguments
    Given a call of a tool the workspace's policy names
    When it is shown on a case or a trace
    Then the line is the tool's title and its main arguments
    And it says "cannot be undone" exactly when the tool's kind is an irreversible write
