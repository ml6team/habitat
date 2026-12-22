Feature: The index of interactions
  A graded episode's archive gives one row per message and per tool call, in order, each
  with the way to its full trace. Design note 159 §2a and §4.

  Scenario: B159.31 A message of the system is no interaction
    Given an archive whose transcript opens with a message of the system
    When the archive is indexed at its place
    Then no row holds the system's message

  Scenario: B159.31 A call's span id is left out when the trace does not hold as many spans of its tool
    Given an archive with two calls of one tool
    And a trace holding one span of that tool
    When the archive is indexed at its place
    Then no row has a span id

  Scenario: B159.31 One row per message and per tool call, in order
    Given an archive with a customer's message, the agent's message, a failed tool call and its answer
    And a trace holding one span of that tool
    When the archive is indexed at its place
    Then the rows are the customer's message, the agent's message, the tool call and the answer
    And every row has the episode's trace id and its place
    And the tool call's row has the tool, its arguments and result, the span id and is marked failed
    And the tool call is in the turn of the agent's message before it

  @docker
  Scenario: B159.31 Indexing an episode again adds nothing
    Given a record with an episode in the learning partition
    When its archive's rows are written to the index twice as the tracker
    Then the index holds each row once

  @docker
  Scenario: B159.31 The record's graded episodes are indexed from their archives, each once
    Given a record with an episode in the learning partition
    And the episode's archive is in the record
    When the record is indexed twice as the tracker
    Then the first pass adds the episode's three rows with its trace id and its tool call's span id
    And the second pass reads no episode and adds nothing
