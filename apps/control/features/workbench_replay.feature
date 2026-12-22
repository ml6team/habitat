Feature: A replay serves an export from memory
  habitat replay takes an export (a directory of format 1), a single run's directory or a
  run's log as before, loads it into the in-memory stores and serves every read contract,
  with a named run for any run in the export. It needs no database, and it only reads.
  Design note 150 §8.

  Scenario: B150.10 A replay refuses an export whose log's chain is broken
    Given a copy of the recorded export in which one line of a run's log is changed
    When habitat replay checks it
    Then it is refused with the run's log named, and nothing is served

  Scenario: B150.32 A replay of an export with its spans serves every read contract, the trace included
    Given the recorded export of an experiment with four learning loops
    When habitat replay serves it
    Then every endpoint of the read contracts answers with its response model
    And a named run answers for each run in the export, and a name that is none is refused
    And the traced session is recorded, with its turns
    And each answer equals the one the same stores give a control

  Scenario: B150.32 A replay of an export without its spans says nothing was recorded
    Given a copy of the recorded export made without its spans
    When habitat replay serves it
    Then the traced session is not recorded and shows its conversation
    And its case's trace is not recorded
    And every other read contract answers as with the spans

  Scenario: B147.1 A replay only reads
    Given the recorded export of an experiment with four learning loops
    When habitat replay serves it
    Then a request that is not a read is refused on every read contract

  Scenario: A replay of an export checks and says what it holds
    Given the recorded export of an experiment with four learning loops
    When habitat replay checks it
    Then it says five runs and their events, with their recorded calls

  Scenario: A replay of a single run's directory serves that run, with no trace
    Given a run's directory as the data volume lays it out
    When habitat replay serves it
    Then the run and its cases are served, and a session says nothing was recorded

  Scenario: A replay with a workspace titles the tools from its policy
    Given the recorded export of an experiment with four learning loops
    When habitat replay serves it with the commerce demo as its workspace
    Then the tools have the policy's titles and a process its declared title
    And no agent asks anyone, since the workspace declares no control

  Scenario: B150.43 The recorded responses are written from the projections over the export
    Given the recorded export of an experiment with four learning loops
    When each endpoint's response is written from the projections, with the commerce demo as the workspace
    Then there is a file per endpoint under the recorded names, and each validates against its response model
    And each written back from its model is the file
    And the verification change is made from the maps of the baseline condition and the latest loop
