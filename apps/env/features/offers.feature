Feature: The runtime says what a department's sessions offer the agent
  Before any session opens, control asks what a department's sessions would offer the
  agent under a retrieval choice: the agent-side tool names, the length of the policy text,
  the variant applied and the variants the pack offers. The envelope checks a harness
  profile against it. Design note 065.

  Scenario: B065.8 A variant the department does not offer is refused
    When the shop's offer is asked under the retrieval variant "bm25"
    Then it is refused naming "plain, search"

  Scenario: B065.8 A department's own offer names its tools, its policy and its variants
    When the shop's offer is asked under no retrieval variant
    Then the offer names the tools "cancel" and "look"
    And the offer applies no variant
    And the offer's policy length is the shop's policy length
    And the offer lists the variants "plain" and "search"

  Scenario: B065.8 A variant's offer names the variant's tools
    When the shop's offer is asked under the retrieval variant "search"
    Then the offer names the tools "cancel", "look" and "search"
    And the offer applies the variant "search"

  Scenario: B065.8 A department without variants answers its own setup for any variant
    When the depot's offer is asked under the retrieval variant "search"
    Then the offer names the tools "cancel" and "look"
    And the offer applies no variant
    And the offer lists no variants

  Scenario: B065.8 An unknown department is not found
    When the offer of a department "warehouse" is asked
    Then it is not found
