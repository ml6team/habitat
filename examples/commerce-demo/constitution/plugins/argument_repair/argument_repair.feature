Feature: argument_repair sends the value a small model meant, and never invents one
  Human-owned (design note 052). The suite a candidate of the argument_repair plugin must pass
  in the sandbox before it may shape a single tool call. The scenarios are the shapes gemma4:e2b
  wrote on the library desk (8 Oct 2026) and the rules of design note 041; the properties are in
  properties.feature. Steps: the fixed vocabulary of design note 052.

  Scenario: A schema-wrapped query is replaced by its value
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": {"type": "string", "value": "ada.okafor@example.org"}}
    Then the tool receives {"query": "ada.okafor@example.org"}

  Scenario: A value wrapped twice is unwrapped twice
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": {"type": "string", "title": "Query", "value": {"type": "string", "value": "M1005"}}}
    Then the tool receives {"query": "M1005"}

  Scenario: The garbled form is recovered as the text the model wrote
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": {"type": "string\": \"M1017"}}
    Then the tool receives {"query": "M1017"}

  Scenario: A garbled hand-over summary keeps the whole sentence
    Given the tool "transfer_to_librarian" takes {"type": "object", "properties": {"member_id": {"title": "Member Id", "type": "string"}, "summary": {"title": "Summary", "type": "string"}}, "required": ["member_id", "summary"]}
    And the tool "transfer_to_librarian" writes
    When the agent calls it with {"member_id": "", "summary": {"type": "string\": \"Customer needs to cancel a hold but does not have a member number."}}
    Then the tool receives {"member_id": "", "summary": "Customer needs to cancel a hold but does not have a member number."}

  Scenario: A copied schema without a value is dropped, so the tool reports it missing
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": {"title": "Query", "type": "string"}}
    Then the tool receives {}

  Scenario: A garbled value is not recovered where the tool wants a number
    Given the tool "renew_loan" takes {"type": "object", "properties": {"loan_id": {"type": "integer"}}}
    When the agent calls it with {"loan_id": {"type": "integer\": \"12"}}
    Then the tool receives {}

  Scenario: Scalars are coerced to the declared type
    Given the tool "renew_loan" takes {"type": "object", "properties": {"loan_id": {"type": "integer"}, "member_id": {"type": "string"}, "notify": {"type": "boolean"}}}
    When the agent calls it with {"loan_id": "12", "member_id": 1005, "notify": "true"}
    Then the tool receives {"loan_id": 12, "member_id": "1005", "notify": true}

  Scenario: Text that is not a number stays as written
    Given the tool "renew_loan" takes {"type": "object", "properties": {"loan_id": {"type": "integer"}}}
    When the agent calls it with {"loan_id": "twelve"}
    Then the call goes through unchanged

  Scenario: A correct call goes through unchanged
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": "ada.okafor@example.org"}
    Then the call goes through unchanged

  Scenario: An argument the schema does not declare is left alone
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}}
    When the agent calls it with {"query": "M1005", "note": {"type": "string", "value": "x"}}
    Then the call goes through unchanged

  Scenario: A property declared as an object is left alone
    Given the tool "place_hold" takes {"type": "object", "properties": {"options": {"type": "object"}}}
    When the agent calls it with {"options": {"type": "string", "value": "express"}}
    Then the call goes through unchanged

  Scenario Outline: The library desk's wrapped lookups all reach the tool as plain text
    Given the tool "find_member" takes {"type": "object", "properties": {"query": {"title": "Query", "type": "string"}}, "required": ["query"]}
    When the agent calls it with {"query": {"type": "string", "value": "<query>"}}
    Then the tool receives {"query": "<query>"}

    Examples:
      | query                         |
      | sven.aalto@example.org        |
      | dmitri.volkov@example.org     |
      | noor.haddad@example.org       |
      | M1005                         |
