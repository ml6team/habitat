Feature: The trace's voices and an agent's chain (design note 151 §1 and §1a)
  Every line of a session is drawn in one voice: the customer on the left, the agent's words
  on the right, its reasoning muted under them, its chain of thoughts and tool calls before an
  answer as one numbered block on its side, a hand-over and the end as rules. The page draws
  control's lines and parses no message.

  Scenario: B151.1 a call with no reasoning tokens shows no count; a count has nothing to open
    Given an agent's line with no reasoning tokens and one with 412
    When the session is drawn
    Then the first shows no reasoning, and the second says "Thought for 412 tokens" with no text to open

  Scenario: B151.2 the end is said in words, and the stop mark is nowhere on the page
    Given a session that the customer ended
    When it is drawn
    Then its last block says the customer ended the conversation
    And the page holds no stop mark

  Scenario: B151.4 a failed tool call says so in words and is open
    Given a chain with a tool call whose result is an error
    When the session is drawn
    Then the tool's line says it failed, with the error, and opens to its arguments and result

  Scenario: B151.5 the voices differ in position, label and colour
    Given the fixture's recorded session
    When its trace is opened
    Then the customer's blocks are on the left and labelled the customer
    And the agent's blocks are on the right, labelled with its name, in the agent's colour
    And an agent's chain is on its side with its tool calls numbered

  Scenario: B151.10 a chain is one block, its notes not said, then the answer
    Given an agent's two thoughts and two tool calls before its answer
    When the session is drawn
    Then they are one block that says the agent worked before answering, with 2 tool calls
    And each note is quoted and marked as not said to the customer
    And the answer follows as the agent's words

  Scenario: B151.11 answers with no readable reply are one line with their count
    Given a chain holding one line that stands for 34 unread answers
    When the session is drawn
    Then it reads "34 answers in a row with no readable reply"

  Scenario: B151.12 a sorting is a reasoning line, never the agent's words
    Given a sorted line with no label
    When the session is drawn
    Then it says the agent sorted the request and chose no process

  Scenario: B151.13 the customer's note after the end is said as its note
    Given a customer's note after the end
    When the session is drawn
    Then it is labelled as the customer's note for its next visit
