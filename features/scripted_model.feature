Feature: The scripted model answers from rules, deterministically
  The test profile's backend in the stack picks a reply by rules over the request's text,
  fills DSPy's output fields when the request declares them, and reports usage. Design
  note 075.

  Scenario: B075.2 A request no rule matches gets the default reply
    Given rules with a default reply "I cannot help with that."
    When a request matches no rule
    Then the reply is "I cannot help with that."

  Scenario: B075.3 A DSPy request gets every declared output field
    Given rules with a rule for "Your output fields are" giving "reply" the value "Hello."
    When a DSPy request declares the output fields "reply" (str), "tool_calls" (ToolCalls) and "approve" (bool)
    Then the reply holds the fields "reply", "tool_calls" and "approve" in DSPy's format, ending with completed
    And "reply" is "Hello."
    And "approve" is a boolean and "tool_calls" holds no call

  Scenario: B075.4 The same request gets the same reply, with usage
    Given rules with a default reply "ok"
    When the same request is answered twice
    Then both replies are equal
    And each reports prompt and completion tokens

  Scenario: B075.5 A rule captures a value from the request
    Given rules with a rule for "Episode" capturing "episode (ep-[0-9a-f]+)" into a reply "Cites {1}."
    When a request mentions "episode ep-4f2a"
    Then the reply is "Cites ep-4f2a."
