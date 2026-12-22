Feature: The trace: what exactly was called (design note 147 §4)
  One level into a case: its sessions, one per step an agent did, and in each every turn
  unabridged, from Habitat's own trace record. Not a general trace viewer.

  Scenario: B147.5 a run with no trace record says so and shows the conversation
    Given a run with no trace record
    When a case's trace is opened
    Then the page says that no calls were recorded for it
    And it shows each session's conversation from its turns, with no model calls
    And no workbench page sends a request to another origin

  Scenario: B147.4 nothing of a sealed case is on a trace
    Given an episode on the sealed split
    When its trace is asked of control
    Then control answers that there is none
    And the page shows no message and no action of it

  Scenario: B147.15 the case's steps are tabs; the picked step lists every recorded call
    Given a case
    When its trace is opened
    Then the page shows the case's steps as tabs with their counts of calls
    And a person's step cannot be picked: "a person, no trace"
    And the picked step lists every recorded call of its session in the order they started
    And a model call opens to what it was sent and what it answered
    And a tool call opens to its arguments, its result and whether it failed
    And the first tab, "Whole case", lists every session of the case in the process's order

  Scenario: B147.16 roles, tokens and time; the customer's calls marked and folded
    Given a session in the trace record
    When its trace is shown
    Then each model call carries its role, tokens and time
    And the header's totals per role equal the calls' sums
    And the customer's model calls are marked as the customer's and folded

  Scenario: B147.27 a session still playing gains its calls as they arrive
    Given a session still playing
    When its trace is open
    Then calls that arrive are added in order
    And the page is not reloaded
