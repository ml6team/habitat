Feature: A case's trace is served from the trace record
  A session's turns are read from the gateway's spans in the trace record: an answered model
  call opens a turn, failed attempts fold under it, tool calls follow. A session with no
  recorded call says so and shows its conversation from the episode's archive; a record that
  cannot be reached says it is unavailable. Design note 150 §5 and §6.

  Scenario: B150.5 A sealed episode's trace is unknown, and no store is asked
    Given a record in which a run holds an episode on the sealed split
    When the sealed episode's trace and one of its calls are asked of its run
    Then every answer is 404
    And no archive and no call was read

  Scenario: B150.11 An episode that is not in the named run, and a run that is none, are refused
    Given the recorded experiment with one traced session
    When the traced episode's trace is asked of another run and of a name that is no run
    Then every answer is 404
    When a call that is not in the session is asked
    Then every answer is 404

  Scenario: B150.40 A session's turns are in order and its totals equal its calls' sums
    Given the recorded experiment with one traced session
    When the traced session's trace is asked
    Then it is recorded, and its turns are numbered from 1 in the order their calls started
    And the customer's turns are marked, and an agent's turn names the agent and its part
    And a failed attempt is folded under the answered call of the same role
    And a tool call follows its agent's model call, with its title and whether it can be undone
    And the totals per role equal the sums of that role's model calls
    And it is complete: the record holds the answered model calls the archive counted

  Scenario: B150.40 Payloads are present or absent as asked
    Given the recorded experiment with one traced session
    When the traced session's trace is asked
    Then no call holds what it was sent or what it answered
    When the traced session's trace is asked with its payloads
    Then every answered model call holds what it was sent and what it answered
    When one call of the session is asked
    Then it is that call, with its payload

  Scenario: B150.40 Asked again from a time, the answer holds the calls that arrived since
    Given the recorded experiment with one traced session
    When the traced session's trace is asked after the start of its tenth call
    Then it holds the calls that started later, under the turn numbers of the whole session
    And together with the first ten they are the session's calls
    And asked from its last call's start, it holds no call and names the same time

  Scenario: B151.5 A session's lines are served whole, in voices, whatever was asked
    Given the recorded experiment with one traced session
    When the traced session's trace is asked after the start of its tenth call
    Then its lines are in voices, read from its recorded calls, each naming the calls it comes from
    And its lines are the same asked with payloads, without them and from a time
    And a tool line carries its title from the workspace's policy

  Scenario: B151.7 An unrecorded session's lines come from its archive
    Given the recorded experiment served without its spans
    When the traced session's trace is asked
    Then its lines are the archive's in voices, naming no recorded call

  Scenario: B150.40 A session short of the archive's count is not complete
    Given the recorded experiment with one traced session
    When the session's calls are read without the agent's last answered calls
    Then the trace says it is not complete

  Scenario: B147.5 A session with no recorded call says so and shows its conversation
    Given the recorded experiment served without its spans
    When the traced session's trace is asked
    Then it is not recorded, and it holds no turn and no total
    And its conversation is the archive's messages and actions in order
    And the trace record was not asked

  Scenario: B150.25 A trace record that cannot be reached says it is unavailable
    Given the recorded experiment with a trace record that cannot be reached
    When the traced session's trace, one of its calls and its case's trace are asked
    Then every answer is 503 and says the record is unavailable
    And the case itself is still served, with no step marked recorded

  Scenario: A case's trace lists its sessions with their counts of calls
    Given the recorded experiment with one traced session
    When the traced case's trace is asked
    Then it has a session per step in order, each with its episode, who played it and its times
    And the traced session counts its model and tool calls, and the other counts none
    And the case is recorded
