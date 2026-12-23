Feature: Plugin protocol v2: kinds from a closed grammar, each with a manifest
  A version 2 plugin carries a kind and a typed manifest; the kind decides the hooks it may
  define, the tools it may call and offer, and whether it may write. Version 1 plugins keep
  their ids and their path. Pure. Design note 108 §1, §9; ADR plugins.

  Scenario: B108.1 A hook outside the kind's is refused
    Given a version 2 plugin of the kind "prerequisite_guard" that defines "on_call" and "on_reply"
    When it is checked
    Then it is refused naming "on_reply"

  Scenario: B108.1 Provided tools must match the manifest
    Given a version 2 composite tool whose tools() offers "find_order" and whose manifest provides "lookup_order"
    When it is checked
    Then it is refused naming "provides"

  Scenario: B108.1 A provided tool may not shadow a department's tool
    Given a version 2 composite tool that provides "get_order_details", which the department offers
    When it is checked against the department's tools
    Then it is refused naming "get_order_details"

  Scenario: B108.1 Only a composite tool may write, and at most once
    Given a version 2 plugin of the kind "result_shaping" whose manifest declares 1 write
    And a version 2 composite tool whose manifest declares 2 writes
    When they are checked
    Then both are refused naming "writes"

  Scenario: B108.1 A state cap over 16 KiB is refused
    Given a version 2 plugin whose manifest caps its state at 20000 bytes
    When it is checked
    Then it is refused naming "state_bytes"

  Scenario: B108.1 The sub_agent kind is refused in this version
    Given a version 2 plugin of the kind "sub_agent"
    When it is checked
    Then it is refused naming "sub_agent"

  Scenario: B108.12 A version 1 plugin keeps its id
    Given the seed plugin "argument_repair" as recorded before version 2
    When its id is computed now
    Then it equals the recorded id
    And its content holds no "kind" or "manifest" key
