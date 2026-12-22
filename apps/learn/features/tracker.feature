Feature: The tracker agent remembers what a loop showed
  After a loop's result control asks the tracker agent once. It is a recursive language model
  with the reading servers' tools and the `memory` server at its writing address. It reads the
  banks, writes at most four entries (the agent's bank and the precedents), and may edit an
  entry it finds superseded. Its answer holds the entries the `memory` server acknowledged,
  never what the model says it wrote, and it computes no figure. A tracker that fails does not
  fail the loop: its answer holds the error. The models are scripted and the server is
  in-process. Design note 159, "How step 3 is built".

  Scenario: B159.57 A tracker that fails answers an error and no entry
    Given a track ask for a loop that was refused at its trial
    And a tracker whose model cannot be reached
    When the tracker agent is asked
    Then the track answer's error names the failure
    And the track answer holds no entry

  Scenario: B159.57 An entry the memory server refuses is an error in the agent's code and is not collected
    Given a track ask for a loop that was refused at its trial
    And a memory server that refuses the bank "lab_agent"
    And a tracker scripted to write to the bank "lab_agent", then to "agent", and submit
    When the tracker agent is asked
    Then the agent's code was given the server's refusal
    And the track answer's entries are "agent/ava: refunds without a lookup, loop 2" at version 1

  Scenario: B159.70 More than four entries are refused before the memory server is reached
    Given a track ask for a loop that was refused at its trial
    And a memory server
    And a tracker scripted to write five entries and submit
    When the tracker agent is asked
    Then the memory server was asked to write 4 entries
    And the track answer holds 4 entries
    And the agent's code was told "at most 4 entries"

  Scenario: B159.70 The tracker reads the banks, writes to the agent's bank and the precedents, and edits a superseded entry
    Given a track ask for a loop that was refused at its trial
    And a memory server that holds the entry "ava: earlier" in the bank "agent"
    And a tracker scripted to read the banks, remember two entries, edit the earlier one and submit
    When the tracker agent is asked
    Then the memory server was read before it was written
    And the track answer's entries are, in order, "agent/ava: refunds without a lookup, loop 2" at version 1, "precedents/refunds issued without a lookup" at version 1 and "agent/ava: earlier" at version 2
    And each entry holds the content and what it is about as the server was given them
    And the track answer's summary is the agent's own
    And the track answer has no error

  Scenario: B159.70 An entry the model claims but never wrote is not in the answer
    Given a track ask for a loop that was refused at its trial
    And a memory server
    And a tracker scripted to submit an entry it never wrote
    When the tracker agent is asked
    Then the track answer holds no entry
    And the track answer has no error

  Scenario: B159.70 The tracker is given the loop as text and control's figures, and is told to compute none
    Given a track ask for a loop that was refused at its trial
    And a memory server
    And a tracker scripted to submit an entry it never wrote
    When the tracker agent is asked
    Then the agent was given the diagnosis, the plan, the change's lines, the result and control's figures
    And its instructions say to read the banks first, to write at most 4 entries and to compute no figure of its own
    And the agent's tools include the five tools of "memory"

  Scenario: B159.56 Nothing the tracker is sent is built from anything but the ask
    Given a track ask for a loop that was refused at its trial
    Then the tracker's inputs are built from the ask alone

  Scenario: B159.70 The service answers a track ask as control posts it
    Given a track ask for a loop that was refused at its trial
    When control's body with the two models and the caps is posted to "/track"
    Then the answer is 200 and is what the tracker's run returned
