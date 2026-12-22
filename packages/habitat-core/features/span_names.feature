Feature: The derived columns read every name a conventions version has used
  The record stores attributes as received (note 150 §4). The derived columns read the
  OpenTelemetry GenAI conventions' current names and their older ones, and a tool or agent
  operation is never counted as a model call. Design note 163 §2.

  Scenario: B163.22 An execute_tool span is a tool call
    Given a span with gen_ai.operation.name "execute_tool"
    When its derived columns are computed
    Then its call is "tool"

  Scenario Outline: B163.22 Agent and workflow operations are other, not model calls
    Given a span with gen_ai.operation.name "<operation>"
    When its derived columns are computed
    Then its call is "other"

    Examples:
      | operation       |
      | invoke_agent    |
      | invoke_workflow |
      | create_agent    |
      | plan            |

  Scenario: B163.23 The older names are read as the current ones and nothing is renamed
    Given a span carrying gen_ai.system "acme", gen_ai.usage.reasoning_tokens 7 and gen_ai.usage.cache_creation.input_tokens 3
    When its derived columns are computed
    Then its provider is "acme", its reasoning tokens 7 and its cache writes 3
    And its attributes are the ones it was given, name for name

  Scenario: B163.23 The current names win over the older ones
    Given a span carrying gen_ai.provider.name "new" and gen_ai.system "old", gen_ai.usage.reasoning.output_tokens 9 and gen_ai.usage.reasoning_tokens 7
    When its derived columns are computed
    Then its provider is "new" and its reasoning tokens 9
