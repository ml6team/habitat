Feature: The three reading servers
  `interactions`, `traces` and `metrics`, each a process on one database address, read-only,
  with a time limit and a row limit. Design note 159 §4.

  @docker
  Scenario: B159.25 A statement past the time limit is cancelled and says so
    Given the loaded export and a traces server with a time limit of 200 ms
    When "traces.query" is asked for a statement that sleeps 2 seconds
    Then the answer is an error saying the statement passed the time limit

  @docker
  Scenario: B159.25 Rows past the row limit are cut and the answer says how many were kept
    Given the loaded export and a traces server with a row limit of 7
    When "traces.query" is asked for every span
    Then the answer holds 7 rows and says it was cut at 7

  @docker
  Scenario: B159.25 A query cannot write or leave its schema
    Given the loaded export and a traces server with a row limit of 7
    When "traces.query" is asked to select from "record.episodes"
    Then the answer is an error saying permission was denied
    When "traces.query" is asked for "DELETE FROM cases"
    Then the answer is an error saying one SELECT

  @docker
  Scenario: B159.32 Search by meaning is not built
    Given the loaded export and its interactions server
    When "interactions.search" is asked for "refund" by "meaning"
    Then the answer is an error saying search by meaning is not built

  @docker
  Scenario: B159.32 Search by words returns each match with its trace id, place, kind and passage
    Given the loaded export and its interactions server
    When "interactions.search" is asked for "refund" by "words"
    Then every match has a trace id, a case, a place, a kind and a passage holding the word
    And a tool call's match has its span id and names its tool
    When "interactions.search" is asked for "refund" by "words" in the department "billing"
    Then every match is in the department "billing"
    When "interactions.get" is asked for a matched case
    Then the case's interactions come in order, each with its trace id

  @docker
  Scenario: B159.33 Traces are listed with their size and outcome, and read in full
    Given the loaded export and a traces server with a row limit of 500
    When "traces.list" is asked for the agent "billing-agent"
    Then every trace listed is of that agent, with its count of spans, its tokens and its outcome
    When "traces.get" is asked for a listed trace
    Then its model calls and tool calls come in order with their content
    When "traces.get" is asked for a listed trace's tool calls only
    Then only tool calls come
    When "traces.schema" is asked
    Then it names the contract's seven tables with their columns
    When "traces.query" is asked for the count of cases by process
    Then rows come with the columns asked for

  @docker
  Scenario: B159.26 A measure leaves out a group of fewer than five cases, and returns no held-out case
    Given the loaded export and its metrics server
    When "metrics.measure" is asked for "completion_rate" by "process" on the "learning" partition
    Then every group has at least five cases, and the answer says how many groups were left out
    When "metrics.measure" is asked for "completion_rate" by "agent" on the "held_out" partition
    Then the answer holds figures per agent and names no case, task or episode

  @docker
  Scenario: B159.34 Measures by name and grouping, and the budget
    Given the loaded export and its metrics server
    When "metrics.measure" is asked for "completion_rate" by "agent" on the "learning" partition
    Then each group has its rate, its count of cases and how many had no verdict
    When "metrics.measure" is asked for "wall_time" by "process" on the "learning" partition
    Then each group has its mean seconds
    When "metrics.measure" is asked for "tokens" by "agent" on the "learning" partition
    Then each group has its input and output tokens
    When "metrics.measure" is asked for "handovers" by "process" on the "learning" partition
    Then each group has its share handed to a person
    When "metrics.budget" is asked
    Then it gives the uses of held-out cases as counts, and says the deadline, the tokens and the ceilings are not set
