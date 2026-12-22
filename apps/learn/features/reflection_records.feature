Feature: Reflection reads the whole conversation
  A train episode's reflective record holds the conversation as it happened: every customer
  and agent message, tool call and tool result, in order, each clipped to its limit. A very
  long conversation keeps its start and its end and says what it left out. Validation
  episodes never reach reflection. The episodes are built in the test. Design note 102.

  Scenario: B102.12 A validation episode gives no record
    Given a validation episode in which the customer speaks 3 times
    When its record for "resolve" is built
    Then there is no record

  Scenario: B102.12 Every turn reaches the record, in order
    Given a train episode in which the customer speaks 4 times, the agent 4 times, and the agent calls 3 tools
    When its record for "resolve" is built
    Then the record's output holds 4 customer turns, 4 agent turns, 3 tool calls and 3 tool results in the order they happened

  Scenario: B102.12 A customer's later turn is not dropped
    Given a train episode whose customer's third turn says "actually, exchange it instead"
    When its record for "resolve" is built
    Then the record's output holds "actually, exchange it instead"

  Scenario: B102.12 Each turn is clipped to its limit
    Given a train episode with a customer turn of 1,000 characters and a tool result of 1,000 characters
    When its record for "resolve" is built
    Then the customer turn shows its first 300 characters and a clip mark
    And the tool result shows its first 200 characters and a clip mark

  Scenario: B102.12 A long conversation keeps its start and its end
    Given a train episode of 120 turns
    When its record for "resolve" is built
    Then the record's output holds the first 10 and the last 70 turns
    And a line between them says 40 turns were left out

  Scenario: B102.12 Triage's record is unchanged
    Given a train episode whose summary names the intent "return"
    When its record for "triage" is built
    Then the record's output is "return"
    And its inputs are the department and the customer's opening
