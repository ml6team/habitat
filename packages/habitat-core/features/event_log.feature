Feature: The event log is the only state
  Every run is a hash-chained log of immutable events. State is a fold over it,
  so replay, the dashboard and the audit trail agree, and an edited log is caught.
  Design note 001.

  Scenario: B001.1 An event edited after writing is refused
    Given a valid log of a short town run
    When the payload of event 3 is edited
    Then loading the log is refused
    And the problem names seq 3

  Scenario: B001.2 A gap in the sequence is refused
    Given a valid log of a short town run
    When event 2 is removed
    Then loading the log is refused
    And the problem names seq 2

  Scenario: B001.3 An unknown event type is refused, not skipped
    Given a valid log of a short town run
    When a line with event type "SomethingNew" is appended
    Then loading the log is refused
    And the problem names the line number of that line

  Scenario: B001.4 Only a human can change the constitution
    When a constitution change is recorded by an agent
    Then the event is refused

  Scenario: B001.5 Events about undeclared agents are reported
    Given a valid log of a short town run
    When an event moves an agent that the run did not declare
    Then checking the log reports that event's seq

  Scenario: B001.6 Agents do not jump between tiles
    Given a valid log of a short town run
    When an agent's path skips a tile
    Then checking the log reports that event's seq

  Scenario: B001.7 Badges are respected
    Given a valid log of a short town run
    When an agent without the bank badge walks into the bank
    Then checking the log reports that event's seq

  Scenario: B001.8 Artefact ids are content addresses
    Given an instruction artefact at level 0
    Then computing its id twice gives the same id
    And changing its kind, level or content gives a different id

  Scenario: B001.9 Folding is deterministic
    Given a valid log of a short town run
    When the log is folded twice
    Then both states are equal and serialise to identical bytes

  Scenario: B001.10 Export and import round-trip byte for byte
    Given a valid log of a short town run
    When it is exported to JSONL and imported again
    Then the events and the folded state are unchanged
    And a second export is byte-identical to the first

  Scenario: B001.11 Appending builds a valid chain
    When twenty events are appended one at a time
    Then checking the log reports no problems

  Scenario: B001.12 Department counts add up
    Given a valid log of a short town run
    When the log is folded
    Then each department's queue equals tasks queued minus episodes completed there
    And no department has more verified episodes than completed ones
