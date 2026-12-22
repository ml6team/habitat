Feature: The derivation turns items into the contract's rows
  The derivation is Habitat's, pure and the same for every adapter: cases, steps, spans,
  hand-overs, outcomes, interactions and partitions from a load's items and its settings. An
  adapter says what the source says; the settings say what it means. Design note 163 §5.

  Scenario: B163.16 An evaluation of nothing in the load is not written and is counted
    Given a span of trace "t1" and an evaluation of trace "t9"
    When the items are derived
    Then no outcome is derived
    And the report counts one evaluation unmatched

  Scenario: B163.22 An execute_tool span is a tool call, not a model call
    Given an agent span with a model span and an execute_tool span under it
    When the items are derived
    Then the tool span's call is "tool" and the model span's is "model"
    And the agent span's call is "other"

  Scenario: B163.23 Spans with the older names are read as the current ones
    Given a model span carrying gen_ai.system, gen_ai.usage.reasoning_tokens and messages as JSON text
    When the items are derived
    Then its row reads the provider, the reasoning tokens and an interaction as from the current names
    And its attributes are stored as they were given

  Scenario: B163.24 An evaluation of a response id is an outcome on the span carrying it
    Given a model span with gen_ai.response.id "resp-7" and an evaluation whose subject is that response id
    When the items are derived
    Then the outcome is on that model span

  Scenario: B163.25 Two sources joined by a conversation key
    Given the spans of three traces sharing the conversation "conv-1" from one source
    And an evaluation "resolved" of the conversation "conv-1" from a second source
    When the items are derived with the setting "case: conversation" and the verdict "resolved"
    Then the evaluation is an outcome of the one case "conv-1"
    And that case has a verdict

  Scenario: B163.26 A row with a prompt, a response and scores is a case of one step
    Given three rows with a query, a response and two metric scores each, and no trace id
    And an adapter that makes each row a case with one model span and its evaluations
    When the items are derived
    Then there are three cases of one step each
    And each case has one model span and two outcomes

  Scenario: B163.29 Spans sharing a conversation are one case under the setting conversation
    Given the spans of three traces sharing the conversation "conv-1"
    When the items are derived with the setting "case: conversation"
    Then there is one case
    When the items are derived with the setting "case: trace"
    Then there are three cases

  Scenario: B163.29 A span without the chosen key falls back to its trace, and the report counts it
    Given the spans of two traces, one of them without a conversation id
    When the items are derived with the setting "case: conversation"
    Then there are two cases
    And the report counts one case keyed by its trace

  Scenario: B163.30 A stated hand-over is not marked inferred
    Given two agent spans in one trace, the first with habitat.handover.to naming the second agent
    When the items are derived
    Then the hand-over from the first agent to the second is not marked inferred

  Scenario: B163.30 A hand-over from nesting or timing is marked inferred
    Given two agent spans in one trace and no stated hand-over
    When the items are derived
    Then the hand-over from the first agent to the second is marked inferred

  Scenario: B163.31 A case without the named evaluation has no verdict
    Given two traces, one with the evaluation "resolved" and one with only "helpfulness"
    When the items are derived with the verdict "resolved"
    Then the first case has a verdict and the second has none

  Scenario: The derivation's ids are minted from the load's key and the source's keys
    Given a span of trace "t1" with key "s1"
    When the items are derived under the load key "k"
    Then the stored trace id is the first 32 hex of SHA-256 of "k/trace/t1"
    And the stored span id is the first 16 hex of SHA-256 of "k/span/t1/s1"
    And the span carries habitat.source.trace "t1" and habitat.source.span "s1"
