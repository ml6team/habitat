Feature: A session's lines, each in one voice
  Every line of a trace has exactly one voice: the customer, the agent, its reasoning, a tool,
  a hand-over or the end. An agent's model and tool calls between two lines of another voice
  are one chain; only the reply of an answer that calls no tool is said. The lines are read
  once, from the recorded calls with their payloads or from the archive's transcript, so no
  page parses a message. Design note 151 §1 and §1a.

  Scenario: B151.1 A call that used no reasoning tokens carries no count
    Given a recorded session whose agent answered with no reasoning tokens
    When its lines are read
    Then the agent's line carries no reasoning count

  Scenario: B151.2 The customer's stop mark is the end, and its token is in no line
    Given a recorded session whose customer says thanks and the stop mark
    When its lines are read
    Then the customer's words are a line without the stop mark
    And the next line is the end
    And no line holds the stop mark

  Scenario: B151.4 A tool whose result says error has failed
    Given a recorded session with a tool call that answered with an error result
    When its lines are read
    Then the tool's line has failed and holds the error's text

  Scenario: B151.5 Every line has exactly one voice, in the order the calls started
    Given the example session as recorded
    When its lines are read
    Then every line's voice is one of customer, agent, reasoning, tool, handover or end
    And the first line is the customer's and the agent's first reply follows the sorting
    And the hand-over names the agent it went to and the note it gave

  Scenario: B151.6 A count of reasoning tokens is on the answer and on each hop
    Given a recorded session whose agent thought before a tool call and before its reply
    When its lines are read
    Then the hop and the reply each carry their own count of reasoning tokens

  Scenario: B151.7 An unrecorded session reads in the same voices from its archive
    Given an archive with a tool call that failed and the customer's stop mark
    When its lines are read from the archive
    Then the tool's line holds its result and has failed
    And the agent's words, the customer's words and the end are lines
    And no line names a recorded call

  Scenario: B151.10 An agent's calls between two customer messages are one chain
    Given a recorded session whose agent searched twice before replying
    When its lines are read
    Then the two tool calls and the thoughts before them share one chain
    And the reply written beside each tool call is a note in the chain
    And only the last answer's reply is said, outside the chain

  Scenario: B151.10 A reply is said only when it is the last before the customer speaks
    Given a session whose agent replied twice before the customer spoke, then once unanswered
    When its lines are read
    Then only the second reply before the customer is said
    And the first is a note in a chain
    And the reply after the customer's last words is a note, since nobody answered it

  Scenario: B151.11 Answers the harness could not read fold into one line
    Given a recorded session whose agent gave three answers with no reply in a row
    When its lines are read
    Then they are one reasoning line, unread, standing for three calls
    And it names the three calls

  Scenario: B151.12 Triage is a reasoning line with the label it chose, or none
    Given a session whose triage chose a label, and one whose triage was cut off
    When their lines are read
    Then the first is a sorted line naming the label
    And the second is a sorted line naming none
    And neither is said

  Scenario: B151.13 The customer's call after the end is its note for its next visit
    Given a recorded session whose customer wrote a summary after the stop mark
    When its lines are read
    Then the last line is the customer's note

  Scenario: B151.13 A visit that ran out of steps: the customer's call past the archive's messages is its note
    Given a session out of steps, its archive holding two of the customer's three answers
    When its lines are read with the archive's count
    Then the last line is the customer's note
    And the agent's last reply is a note, since nobody answered it
