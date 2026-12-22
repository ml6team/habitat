Feature: The record's ports hold whatever store is behind them
  One contract for the event log, the runs, archives, artefacts, the trace record, leases and
  reports. It runs on the in-memory adapters, on the file adapters where the file store has
  one, and on the Postgres adapters. Design note 150 §7.

  Scenario: B150.8 An append whose prev is not the head is refused and nothing is written
    Given a run with 3 events
    When envelopes chained to an older head are added to it
    Then the store refuses them
    And the run still has 3 events and the same head

  Scenario: B150.9 A log whose row was changed outside control is found by verify
    Given a run with 3 events
    When its second event is changed outside the store
    Then verifying the run names the break

  Scenario: B150.3 A sealed span is refused, counted and not written
    Given a trace record
    When a batch of 2 open spans and 1 sealed span of one episode is written
    Then 2 are written and 1 is refused, the sealed one
    And the episode's calls hold nothing of the sealed span

  Scenario: B150.11 A name that is no run has no log
    Given a run with 3 events
    Then asking for the log of a name that is no run gives none

  Scenario: B150.8 Appends are chained, each to the one before
    Given an empty run
    When 3 events are appended one after the other
    Then the log holds 3 envelopes with seq 0 to 2, each chained to the one before
    And the head is the last envelope's seq and hash
    And verifying the run finds nothing

  Scenario: B150.8 Two appends at once are both kept, in one order
    Given a run with 1 events
    When 2 writers each append 20 events at once
    Then the log holds 41 envelopes with seq 0 to 40, each chained to the one before
    And verifying the run finds nothing

  Scenario: B150.8 An append of what a fold says is due reads the log under the store's lock
    Given a run with 3 events
    When 2 writers at once append an event only if the log has 3 events
    Then the run has 4 events

  Scenario: B150.29 Events after a sequence number are the only ones read
    Given a run with 5 events
    When the events after seq 2 are read
    Then the envelopes have seq 3 and 4

  Scenario: B150.17 Two runs holding the same episode id are read apart
    Given two runs that each started an episode with the same id
    When each run's log is read
    Then each holds only its own envelopes
    And the runs are listed, the one that changed last first

  Scenario: B150.37 The followed run and the experiments come from the logs
    Given the recorded logs of a baseline condition and a learning loop in the store
    Then the followed run is the learning loop's
    And the experiment's runs are the baseline condition and loop 1

  Scenario: B150.28 An archive is read by its digest, and the digest is its content's
    Given an archive written to the store
    When it is read by its digest
    Then the archive read equals the one written and its digest recomputed equals the key
    And a digest the store does not hold reads as none

  Scenario: B150.28 An artefact is read by its id, and put twice is one artefact
    Given an artefact put twice
    Then both puts give the same id, which is the content's
    And the artefact read by that id has the kind, level and content given

  Scenario: B150.22 A span written twice is one row, and calls come in order of start
    Given a trace record
    When the recorded spans of one episode are written twice, the second time in reverse
    Then the episode's calls are the recorded model and tool calls, each once, in order of start
    And payloads are present only when asked for
    And the counts for the episode are its model calls and its tool calls
    And calls after the first call's start leave the first out
    And one call asked by its span has its payload
    And the spans exported for the run and read again are the spans written

  Scenario: B150.17 Calls are asked by run and episode together
    Given a trace record
    When the same episode id is written for two runs
    Then each run's calls for that episode are its own

  Scenario: B150.33 A lease is held by one holder until it lapses or is released
    Given leases
    When "a" takes the lease "run:r1" for 30 seconds
    Then "b" cannot take it and it is held
    When 31 seconds pass
    Then it is not held and "b" can take it
    And "a" cannot renew it
    When "b" releases it
    Then it is not held

  Scenario: Note 150 §7 A report is written once and read by its scope, kind and format
    Given a lab report in JSON and a verification map put for a run
    Then each is read back as written
    And a report the store does not hold reads as none
